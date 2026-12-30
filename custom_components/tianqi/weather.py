"""Weather platform for the tianqi integration."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from enum import Enum
from functools import partial
from typing import Any

from homeassistant.components.weather import (
    ATTR_CONDITION_CLOUDY,
    ATTR_CONDITION_EXCEPTIONAL,
    ATTR_CONDITION_FOG,
    ATTR_CONDITION_HAIL,
    ATTR_CONDITION_LIGHTNING_RAINY,
    ATTR_CONDITION_PARTLYCLOUDY,
    ATTR_CONDITION_POURING,
    ATTR_CONDITION_RAINY,
    ATTR_CONDITION_SNOWY,
    ATTR_CONDITION_SNOWY_RAINY,
    ATTR_CONDITION_SUNNY,
    ATTR_CONDITION_WINDY,
    Forecast,
    WeatherEntityFeature,
)
from homeassistant.components.weather import (
    WeatherEntity as BaseEntity,
)
from homeassistant.const import (
    Platform,
    UnitOfLength,
    UnitOfPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import async_add_setuper
from .client import TianqiClient
from .const import HTTP_REFERER

_LOGGER = logging.getLogger(__name__)

# Background retries wait for a short delay, then back off up to
# _FORECAST_RETRY_ATTEMPTS tries per outage.
_FORECAST_RETRY_INTERVAL = 60.0
_FORECAST_RETRY_ATTEMPTS = 3

_CAIYUN_HOURLY_ATTRIBUTES = (
    "hourly_temperature",
    "hourly_skycon",
    "hourly_cloudrate",
    "hourly_precipitation",
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: Any,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the weather platform from a config entry."""
    await async_add_setuper(
        hass, config_entry, Platform.WEATHER, _setuper(async_add_entities)
    )


async def async_setup_platform(
    hass: HomeAssistant,
    config: dict[str, Any],
    async_add_entities: AddEntitiesCallback,
    discovery_info: dict[str, Any] | None = None,
) -> None:
    """Set up the weather platform from YAML."""
    await async_add_setuper(
        hass,
        config or discovery_info or {},
        Platform.WEATHER,
        _setuper(async_add_entities),
    )


def _setuper(add_entities: AddEntitiesCallback) -> Any:
    """Return the setuper of this platform."""

    def setup(client: TianqiClient) -> None:
        entity = client.entities.get(Platform.WEATHER) or WeatherEntity(client)
        if not entity.added:
            add_entities([entity])

    return setup


def _as_float(value: Any, unit: str = "") -> float | None:
    """Return a float from a raw value which may carry a unit suffix."""
    try:
        return float(f"{value}".strip().replace(unit, ""))
    except (TypeError, ValueError):
        return None


def _forecast_datetime(
    now: datetime, month: int, day: int, hour: int = 0
) -> datetime:
    """Return the forecast datetime in the year closest to now.

    Daily forecasts only carry the month and day, so dates around New Year
    would otherwise be resolved into the past.
    """
    moment = now.replace(
        month=month,
        day=day,
        hour=hour,
        minute=0,
        second=0,
        microsecond=0,
    )
    if moment - now > timedelta(days=183):
        moment = moment.replace(year=moment.year - 1)
    elif now - moment > timedelta(days=183):
        moment = moment.replace(year=moment.year + 1)
    return moment


class TianqiForecast(Forecast, total=False):
    """Forecast with the extra attribute used by the caiyun card."""

    skycon: str


class WeatherEntity(BaseEntity):
    """Weather entity of a tianqi station."""

    _attr_should_poll = False
    # Keep forecasts and indexes live without exceeding the recorder size limit.
    _unrecorded_attributes = frozenset(
        {"forecast", "indexes", "indexes_short", *_CAIYUN_HOURLY_ATTRIBUTES}
    )

    added = False

    def __init__(self, client: TianqiClient) -> None:
        """Initialize the weather entity."""
        self.client = client
        self.hass = client.hass
        self.entity_id = f"{Platform.WEATHER}.{slugify(client.station_code)}"
        self._attr_name = client.station_name
        self._attr_unique_id = f"{client.entry_id}-{Platform.WEATHER}"
        self._attr_device_info = client.device_info
        self._attr_extra_state_attributes: dict[str, Any] = {}
        self._attr_supported_features = (
            WeatherEntityFeature.FORECAST_DAILY | WeatherEntityFeature.FORECAST_HOURLY
        )
        self._attr_native_temperature_unit = UnitOfTemperature.CELSIUS
        self._attr_native_pressure_unit = UnitOfPressure.HPA
        self._attr_native_wind_speed_unit = UnitOfSpeed.KILOMETERS_PER_HOUR
        self._attr_native_visibility_unit = UnitOfLength.KILOMETERS
        self._attr_native_precipitation_unit = UnitOfLength.MILLIMETERS
        self.support_caiyun = client.config.get("caiyun")
        self._forecast_refresh_tasks: dict[str, asyncio.Task[Any]] = {}
        self._forecast_update_tasks: set[asyncio.Task[Any]] = set()
        self._forecast_retry_at: dict[str, float] = {}
        self._forecast_retry_attempts: dict[str, int] = {}

    async def async_added_to_hass(self) -> None:
        """Run when the entity has been added to Home Assistant."""
        await super().async_added_to_hass()
        try:
            await self.async_update_from_client()
        except BaseException:
            self._cancel_forecast_tasks()
            raise
        self.added = True
        self.client.entities[Platform.WEATHER] = self

    def _create_background_task(self, coro: Any, name: str) -> asyncio.Task[Any]:
        """Create a background task tied to the config entry when available."""
        entry = getattr(self.client, "entry", None)
        if entry is not None:
            return entry.async_create_background_task(self.hass, coro, name=name)
        return self.hass.async_create_background_task(coro, name=name)

    def _cancel_forecast_tasks(self) -> None:
        """Cancel pending forecast retries and post-refresh tasks."""
        tasks = list(self._forecast_refresh_tasks.values())
        self._forecast_refresh_tasks.clear()
        tasks.extend(self._forecast_update_tasks)
        self._forecast_update_tasks.clear()
        self._forecast_retry_at.clear()
        self._forecast_retry_attempts.clear()
        for task in tasks:
            if not task.done():
                task.cancel()

    def _forecast_retry_interval(self, name: str) -> float:
        """Return the current backoff delay for a forecast coordinator."""
        attempts = self._forecast_retry_attempts.get(name, 0)
        return _FORECAST_RETRY_INTERVAL * (2**attempts)

    def _schedule_forecast_refresh(self, name: str, coordinator: Any) -> None:
        """Nudge a failed forecast coordinator without blocking state updates."""
        task = self._forecast_refresh_tasks.get(name)
        if task is not None and not task.done():
            return
        if self._forecast_retry_attempts.get(name, 0) >= _FORECAST_RETRY_ATTEMPTS:
            return
        now = time.monotonic()
        last = self._forecast_retry_at.get(name)
        if last is None:
            self._forecast_retry_at[name] = now
            return
        if now - last < self._forecast_retry_interval(name):
            return
        refresh = getattr(coordinator, "async_request_refresh", None)
        if refresh is None:
            return
        self._forecast_retry_at[name] = now
        self._forecast_retry_attempts[name] = (
            self._forecast_retry_attempts.get(name, 0) + 1
        )
        task = self._create_background_task(
            refresh(), name=f"{self.entity_id} retry {name} forecast"
        )
        self._forecast_refresh_tasks[name] = task
        task.add_done_callback(
            partial(self._forecast_refresh_done, name, coordinator)
        )

    def _forecast_refresh_done(
        self, name: str, coordinator: Any, task: asyncio.Task[Any]
    ) -> None:
        """Log failures and refresh the entity when forecast data recovers."""
        if self._forecast_refresh_tasks.get(name) is task:
            self._forecast_refresh_tasks.pop(name, None)
        if task.cancelled():
            return
        if (exc := task.exception()) is not None:
            _LOGGER.warning("Retrying %s forecast failed: %s", name, exc)
            return
        if not self.added:
            return
        if not coordinator.last_update_success or name not in self.client.data:
            return
        self._forecast_retry_attempts.pop(name, None)
        self._forecast_retry_at.pop(name, None)
        update_task = self._create_background_task(
            self._async_update_after_forecast_refresh(),
            name=f"{self.entity_id} refresh after {name} forecast",
        )
        self._forecast_update_tasks.add(update_task)
        update_task.add_done_callback(self._forecast_update_tasks.discard)

    async def _async_update_after_forecast_refresh(self) -> None:
        """Refresh weather state after a background forecast retry succeeds."""
        if self.added:
            await self.async_update_from_client()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel pending background forecast retries."""
        self.added = False
        self._cancel_forecast_tasks()
        await super().async_will_remove_from_hass()

    async def _async_ensure_forecast_data(self, name: str, updater: Any) -> bool:
        """Ensure a forecast dataset is available without failing entity setup.

        When a matching coordinator exists, nudge it in the background even if
        its last refresh reported success: the endpoint can return a page
        without the expected forecast JSON. Never fetch synchronously here, so
        entity setup and the summary refresh cannot be stalled by the endpoint.
        """
        if name in self.client.data:
            self._forecast_retry_attempts.pop(name, None)
            self._forecast_retry_at.pop(name, None)
            return True
        for coordinator in getattr(self.client, "coordinators", ()):
            if coordinator.name == name:
                self._schedule_forecast_refresh(name, coordinator)
                return False
        try:
            await updater()
        except Exception:  # noqa: BLE001 - tolerate unavailable forecast endpoint
            _LOGGER.warning(
                "Unable to fetch %s forecast; continuing without it",
                name,
                exc_info=True,
            )
            return False
        return name in self.client.data

    async def async_update_from_client(self) -> None:
        """Refresh the entity from the data of the client."""
        data = self.client.data
        data_zs = data.get("dataZS") or {}
        data_sk = data.get("dataSK") or {}
        code = data_sk.get("weathercode", "")
        if code not in ConditionCodes.__members__:
            return

        condition = ConditionCodes[code].value
        self._attr_condition = condition[0]
        self._attr_humidity = _as_float(data_sk.get("sd"), "%")
        self._attr_native_pressure = _as_float(data_sk.get("qy"))
        self._attr_native_temperature = _as_float(data_sk.get("temp"))
        self._attr_native_wind_speed = _as_float(data_sk.get("wse"), "km/h")
        self._attr_native_visibility = _as_float(data_sk.get("njd"), "km")
        self._attr_wind_bearing = data_sk.get("WD") or data_sk.get("wde")
        self._attr_extra_state_attributes = {
            "condition_desc": data_sk.get("weather"),
            "skycon": condition[1],
            "aqi": data_sk.get("aqi"),
            "limit_number": data_sk.get("limitnumber"),
            "area_id": self.client.area_id,
            "forecast_minutely": (data.get("minutely") or {}).get("msg"),
            "forecast_hourly": data_zs.get("ct_des_s"),
            "forecast_keypoint": data_zs.get("ys_des_s"),
            "forecast_alert": {"status": "", "content": []},
            "updated_time": data_sk.get("time"),
        }

        if alarms := data.get("alarms") or []:
            self._attr_extra_state_attributes["forecast_alert"] = {
                "status": "ok",
                "content": [
                    {
                        "province": alarm.get("w1"),
                        "city": alarm.get("w2"),
                        "code": f"{alarm.get('w4')}{alarm.get('w6')}",
                        "title": alarm.get("w13", ""),
                        "description": alarm.get("w9", ""),
                        "alertld": alarm.get("w16"),
                        "link": (
                            f"{HTTP_REFERER}warning/publish_area.shtml"
                            f"?code={self.client.area_id}"
                        ),
                    }
                    for alarm in alarms
                ],
            }

        indexes: dict[str, Any] = {}
        indexes_short: dict[str, Any] = {}
        for key, name in data_zs.items():
            if "_name" not in key:
                continue
            short_key = f"{key}".replace("_name", "")
            if not (description := data_zs.get(f"{short_key}_des_s")):
                continue
            indexes[name] = description
            if hint := data_zs.get(f"{short_key}_hint"):
                indexes_short[f"{name}".removesuffix("指数")] = hint
        if indexes:
            self._attr_extra_state_attributes["indexes"] = indexes
        if indexes_short:
            self._attr_extra_state_attributes["indexes_short"] = indexes_short

        forecasts = await self.async_forecast_daily()
        if self.support_caiyun:
            self._attr_extra_state_attributes["forecast"] = forecasts

        await self.async_forecast_hourly()
        self.async_write_ha_state()

    async def async_forecast_daily(self) -> list[Forecast] | None:
        """Return the daily forecast in native units."""
        now = dt_util.now()
        forecasts: list[Forecast] = []
        if not await self._async_ensure_forecast_data(
            "dailies", self.client.async_update_dailies
        ):
            return forecasts
        for item in self.client.data.get("dailies") or []:
            code = f"d{item.get('fa')}"
            if code not in ConditionCodes.__members__:
                continue
            condition = ConditionCodes[code].value
            row: TianqiForecast = {
                "condition": condition[0],
                "skycon": condition[1],
                "native_precipitation": condition[2],
            }
            day_of_month = item.get("fi", "")
            today = now.strftime("%m/%d").replace("/0", "/").lstrip("0")
            is_today = day_of_month == today
            try:
                # A leap year avoids the deprecated year-less month/day parse.
                day = datetime.strptime(f"2000/{day_of_month}", "%Y/%m/%d")
                moment = _forecast_datetime(now, day.month, day.day)
                row["datetime"] = moment
            except (TypeError, ValueError):
                continue

            rain = _as_float((self.client.data.get("dataSK") or {}).get("rain"))
            if rain and moment.date() == now.date():
                row["native_precipitation"] = rain
            if (humidity := _as_float(item.get("fn"))) is not None:
                row["humidity"] = humidity
            if (high := _as_float(item.get("fc"))) is not None:
                row["native_temperature"] = high
                if is_today:
                    self._attr_extra_state_attributes["temphigh"] = high
            if (low := _as_float(item.get("fd"))) is not None:
                row["native_templow"] = low
                if is_today:
                    self._attr_extra_state_attributes["templow"] = low
            row["wind_bearing"] = item.get("fe")
            forecasts.append(row)
        return forecasts

    def _reset_hourly_attributes(self) -> None:
        """Clear the caiyun hourly series before repopulating them."""
        if not self.support_caiyun:
            return
        for key in _CAIYUN_HOURLY_ATTRIBUTES:
            self._attr_extra_state_attributes[key] = []

    async def async_forecast_hourly(self) -> list[Forecast] | None:
        """Return the hourly forecast in native units."""
        forecasts: list[Forecast] = []
        now = dt_util.now()
        if not await self._async_ensure_forecast_data(
            "hourlies", self.client.async_update_hourlies
        ):
            self._reset_hourly_attributes()
            return forecasts
        self._reset_hourly_attributes()
        for item in self.client.data.get("hourlies") or []:
            if len(forecasts) > 48:
                break
            code = f"d{item.get('ja')}"
            if code not in ConditionCodes.__members__:
                continue
            condition = ConditionCodes[code].value
            row: TianqiForecast = {
                "condition": condition[0],
                "skycon": condition[1],
                "native_precipitation": condition[2],
            }
            stamp = str(item.get("jf") or "")[:12]
            observed = (self.client.data.get("observe") or {}).get(stamp) or {}
            if observed:
                row["native_precipitation"] = observed.get("rain")
            try:
                day = datetime.strptime(stamp, "%Y%m%d%H%M")
                moment = now.replace(
                    year=day.year,
                    month=day.month,
                    day=day.day,
                    hour=day.hour,
                    minute=0,
                    second=0,
                    microsecond=0,
                )
                row["datetime"] = moment
            except (TypeError, ValueError):
                continue
            if now - moment > timedelta(hours=1.5):
                continue
            if (humidity := _as_float(item.get("je"))) is not None:
                row["humidity"] = humidity
            if (temperature := _as_float(item.get("jb"))) is not None:
                row["native_temperature"] = temperature
            if (pressure := _as_float(item.get("jj"))) is not None:
                row["native_pressure"] = pressure
            if (wind_speed := _as_float(item.get("jg"))) is not None:
                row["native_wind_speed"] = wind_speed
            row["wind_bearing"] = observed.get("wind")
            forecasts.append(row)

            if self.support_caiyun:
                self._attr_extra_state_attributes["hourly_temperature"].append(
                    {"datetime": moment, "value": row.get("native_temperature")}
                )
                self._attr_extra_state_attributes["hourly_precipitation"].append(
                    {"datetime": moment, "value": row.get("native_precipitation")}
                )
                self._attr_extra_state_attributes["hourly_skycon"].append(
                    {"datetime": moment, "value": condition[1]}
                )
                self._attr_extra_state_attributes["hourly_cloudrate"].append(
                    {"datetime": moment, "value": condition[3] / 100}
                )
        return forecasts


class ConditionCodes(Enum):
    """Weather condition codes of the upstream data source.

    Value layout: (state, skycon, precipitation in mm/h, cloud coverage, name).
    """

    d00 = (ATTR_CONDITION_SUNNY, "CLEAR_DAY", 0, 10, "晴")
    d01 = (ATTR_CONDITION_PARTLYCLOUDY, "PARTLY_CLOUDY_DAY", 0, 50, "多云")
    d02 = (ATTR_CONDITION_CLOUDY, "CLOUDY", 0, 80, "阴")
    d03 = (ATTR_CONDITION_RAINY, "MODERATE_RAIN", 0.1, 70, "阵雨")
    d04 = (ATTR_CONDITION_LIGHTNING_RAINY, "LIGHT_RAIN", 0.1, 80, "雷阵雨")
    d05 = (ATTR_CONDITION_HAIL, "LIGHT_RAIN", 0.2, 80, "雷阵雨伴有冰雹")
    d06 = (ATTR_CONDITION_SNOWY_RAINY, "LIGHT_SNOW", 0.5, 90, "雨夹雪")
    d07 = (ATTR_CONDITION_RAINY, "LIGHT_RAIN", 0.5, 90, "小雨")
    d08 = (ATTR_CONDITION_RAINY, "MODERATE_RAIN", 1.0, 100, "中雨")
    d09 = (ATTR_CONDITION_RAINY, "HEAVY_RAIN", 2.0, 100, "大雨")
    d10 = (ATTR_CONDITION_POURING, "STORM_RAIN", 4.0, 100, "暴雨")
    d11 = (ATTR_CONDITION_POURING, "STORM_RAIN", 10.0, 100, "大暴雨")
    d12 = (ATTR_CONDITION_POURING, "STORM_RAIN", 20.0, 100, "特大暴雨")
    d13 = (ATTR_CONDITION_SNOWY, "LIGHT_SNOW", 0.1, 90, "阵雪")
    d14 = (ATTR_CONDITION_SNOWY, "LIGHT_SNOW", 0.25, 90, "小雪")
    d15 = (ATTR_CONDITION_SNOWY, "MODERATE_SNOW", 0.5, 100, "中雪")
    d16 = (ATTR_CONDITION_SNOWY, "HEAVY_SNOW", 1.0, 100, "大雪")
    d17 = (ATTR_CONDITION_SNOWY, "STORM_SNOW", 2.0, 100, "暴雪")
    d18 = (ATTR_CONDITION_FOG, "LIGHT_HAZE", 0, 80, "雾")
    d19 = (ATTR_CONDITION_HAIL, "LIGHT_RAIN", 0.5, 100, "冻雨")
    d20 = (ATTR_CONDITION_EXCEPTIONAL, "SAND", 0, 70, "沙尘暴")
    d21 = (ATTR_CONDITION_RAINY, "MODERATE_RAIN", 0.8, 90, "小到中雨")
    d22 = (ATTR_CONDITION_RAINY, "HEAVY_RAIN", 1.5, 100, "中到大雨")
    d23 = (ATTR_CONDITION_POURING, "STORM_RAIN", 3.0, 100, "大到暴雨")
    d24 = (ATTR_CONDITION_POURING, "STORM_RAIN", 7.0, 100, "暴雨到大暴雨")
    d25 = (ATTR_CONDITION_POURING, "STORM_RAIN", 15.0, 100, "大暴雨到特大暴雨")
    d26 = (ATTR_CONDITION_SNOWY, "MODERATE_SNOW", 0.35, 90, "小到中雪")
    d27 = (ATTR_CONDITION_SNOWY, "HEAVY_SNOW", 0.75, 100, "中到大雪")
    d28 = (ATTR_CONDITION_SNOWY, "STORM_SNOW", 1.5, 100, "大到暴雪")
    d29 = (ATTR_CONDITION_WINDY, "DUST", 0, 60, "浮尘")
    d30 = (ATTR_CONDITION_WINDY, "DUST", 0, 60, "扬沙")
    d31 = (ATTR_CONDITION_EXCEPTIONAL, "SAND", 0, 80, "强沙尘暴")
    d32 = (ATTR_CONDITION_FOG, "FOG", 0, 90, "浓雾")
    d49 = (ATTR_CONDITION_FOG, "FOG", 0, 100, "强浓雾")
    d53 = (ATTR_CONDITION_FOG, "LIGHT_HAZE", 0, 90, "霾")
    d54 = (ATTR_CONDITION_FOG, "MODERATE_HAZE", 90, 0, "中度霾")
    d55 = (ATTR_CONDITION_FOG, "HEAVY_HAZE", 0, 100, "重度霾")
    d56 = (ATTR_CONDITION_FOG, "HEAVY_HAZE", 0, 100, "严重霾")
    d57 = (ATTR_CONDITION_FOG, "FOG", 0, 100, "大雾")
    d58 = (ATTR_CONDITION_FOG, "FOG", 0, 100, "特强浓雾")
    d301 = (ATTR_CONDITION_RAINY, "MODERATE_RAIN", 1.0, 100, "雨")
    d302 = (ATTR_CONDITION_SNOWY, "MODERATE_SNOW", 0.5, 100, "雪")
