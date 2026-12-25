"""Shared minimal stubs for running unit tests without Home Assistant."""

from __future__ import annotations

import importlib
import sys
import types
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TypedDict
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]


def ensure_repo_on_path() -> None:
    """Ensure the repository root is importable."""
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _ensure_module(name: str) -> types.ModuleType:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        sys.modules[name] = module
    return module


def install_stubs() -> None:
    """Install minimal stubs when aiohttp, homeassistant, or voluptuous is absent."""
    ensure_repo_on_path()

    if "aiohttp" not in sys.modules:
        try:
            importlib.import_module("aiohttp")
        except ImportError:
            aiohttp = _ensure_module("aiohttp")

            class ClientError(Exception):
                """Stub base client error."""

            class ClientConnectionError(ClientError):
                """Stub connection error."""

            class ClientResponseError(ClientError):
                """Stub response error with HTTP status."""

                def __init__(self, status: int, message: str = "") -> None:
                    super().__init__(f"{status} {message}")
                    self.status = status

            class ClientTimeout:
                """Stub timeout config."""

                def __init__(
                    self, total: float | None = None, connect: float | None = None
                ) -> None:
                    self.total = total
                    self.connect = connect

            aiohttp.ClientError = ClientError
            aiohttp.ClientConnectionError = ClientConnectionError
            aiohttp.ClientResponseError = ClientResponseError
            aiohttp.ClientTimeout = ClientTimeout

    if "homeassistant" not in sys.modules:
        try:
            importlib.import_module("homeassistant")
        except ImportError:
            ha = _ensure_module("homeassistant")
            ha.__path__ = []

            config_entries = _ensure_module("homeassistant.config_entries")
            config_entries.ConfigEntry = type("ConfigEntry", (), {})

            const = _ensure_module("homeassistant.const")

            class Platform(str, Enum):
                BINARY_SENSOR = "binary_sensor"
                SENSOR = "sensor"
                WEATHER = "weather"

            const.CONF_DOMAIN = "domain"
            const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"
            const.PERCENTAGE = "%"
            const.Platform = Platform
            const.STATE_UNAVAILABLE = "unavailable"
            const.STATE_UNKNOWN = "unknown"
            const.UnitOfLength = types.SimpleNamespace(KILOMETERS="km", MILLIMETERS="mm")
            const.UnitOfPressure = types.SimpleNamespace(HPA="hPa")
            const.UnitOfSpeed = types.SimpleNamespace(KILOMETERS_PER_HOUR="km/h")
            const.UnitOfTemperature = types.SimpleNamespace(CELSIUS="°C")

            core = _ensure_module("homeassistant.core")
            core.HomeAssistant = type("HomeAssistant", (), {})
            core.ServiceCall = type("ServiceCall", (), {})
            core.SupportsResponse = types.SimpleNamespace(OPTIONAL="optional")
            core.callback = lambda func: func

            exceptions = _ensure_module("homeassistant.exceptions")

            class IntegrationError(Exception):
                """Stub integration error."""

            class ConfigEntryAuthFailed(Exception):
                """Stub authentication failure."""

            class ConfigEntryError(Exception):
                """Stub configuration error."""

            class ConfigEntryNotReady(Exception):
                """Stub setup retry error."""

            exceptions.IntegrationError = IntegrationError
            exceptions.ConfigEntryAuthFailed = ConfigEntryAuthFailed
            exceptions.ConfigEntryError = ConfigEntryError
            exceptions.ConfigEntryNotReady = ConfigEntryNotReady

            helpers = _ensure_module("homeassistant.helpers")
            helpers.__path__ = []

            aiohttp_client = _ensure_module("homeassistant.helpers.aiohttp_client")
            aiohttp_client.async_get_clientsession = lambda hass, verify_ssl=False: None

            device_registry = _ensure_module("homeassistant.helpers.device_registry")
            device_registry.DeviceEntryType = types.SimpleNamespace(SERVICE="service")
            device_registry.DeviceInfo = dict

            discovery = _ensure_module("homeassistant.helpers.discovery")
            discovery.async_load_platform = AsyncMock()

            entity_platform = _ensure_module("homeassistant.helpers.entity_platform")
            entity_platform.AddEntitiesCallback = object

            restore_state = _ensure_module("homeassistant.helpers.restore_state")

            class RestoreEntity:
                """Stub restore entity."""

            restore_state.RestoreEntity = RestoreEntity

            typing_mod = _ensure_module("homeassistant.helpers.typing")
            typing_mod.ConfigType = dict
            typing_mod.StateType = object

            update_coordinator = _ensure_module("homeassistant.helpers.update_coordinator")

            class DataUpdateCoordinator:
                def __init__(
                    self,
                    hass,
                    logger,
                    *,
                    config_entry=None,
                    name="",
                    update_method=None,
                    update_interval=None,
                ) -> None:
                    self.hass = hass
                    self.logger = logger
                    self.config_entry = config_entry
                    self.name = name
                    self.update_method = update_method
                    self.update_interval = update_interval
                    self.last_update_success = True
                    self.last_exception = None
                    self._listeners = []

                def async_add_listener(self, update_callback):
                    self._listeners.append(update_callback)

                    def _remove():
                        self._listeners.remove(update_callback)

                    return _remove

                async def async_config_entry_first_refresh(self):
                    return None

                async def async_refresh(self):
                    return None

            update_coordinator.DataUpdateCoordinator = DataUpdateCoordinator

            components = _ensure_module("homeassistant.components")
            components.__path__ = []

            binary_sensor = _ensure_module("homeassistant.components.binary_sensor")
            binary_sensor.BinarySensorDeviceClass = types.SimpleNamespace(PROBLEM="problem")

            sensor = _ensure_module("homeassistant.components.sensor")
            sensor.SensorDeviceClass = types.SimpleNamespace(
                ATMOSPHERIC_PRESSURE="atmospheric_pressure",
                DISTANCE="distance",
                HUMIDITY="humidity",
                PM25="pm25",
                PRECIPITATION="precipitation",
                TEMPERATURE="temperature",
                WIND_SPEED="wind_speed",
            )
            sensor.SensorStateClass = types.SimpleNamespace(MEASUREMENT="measurement")

            class SensorEntity:
                """Stub sensor entity."""

            sensor.SensorEntity = SensorEntity

            weather = _ensure_module("homeassistant.components.weather")
            weather.ATTR_CONDITION_CLOUDY = "cloudy"
            weather.ATTR_CONDITION_EXCEPTIONAL = "exceptional"
            weather.ATTR_CONDITION_FOG = "fog"
            weather.ATTR_CONDITION_HAIL = "hail"
            weather.ATTR_CONDITION_LIGHTNING_RAINY = "lightning-rainy"
            weather.ATTR_CONDITION_PARTLYCLOUDY = "partlycloudy"
            weather.ATTR_CONDITION_POURING = "pouring"
            weather.ATTR_CONDITION_RAINY = "rainy"
            weather.ATTR_CONDITION_SNOWY = "snowy"
            weather.ATTR_CONDITION_SNOWY_RAINY = "snowy-rainy"
            weather.ATTR_CONDITION_SUNNY = "sunny"
            weather.ATTR_CONDITION_WINDY = "windy"

            class Forecast(TypedDict, total=False):
                """Stub forecast TypedDict."""

            weather.Forecast = Forecast
            weather.WeatherEntityFeature = types.SimpleNamespace(
                FORECAST_DAILY=1,
                FORECAST_HOURLY=2,
            )

            class WeatherEntity:
                async def async_added_to_hass(self) -> None:
                    return None

                async def async_will_remove_from_hass(self) -> None:
                    return None

                @property
                def extra_state_attributes(self):
                    return self._attr_extra_state_attributes

                def async_write_ha_state(self) -> None:
                    return None

            weather.WeatherEntity = WeatherEntity

            util = _ensure_module("homeassistant.util")
            util.__path__ = []
            dt_util = _ensure_module("homeassistant.util.dt")
            dt_util.now = lambda: datetime(2026, 12, 24, 9, 0, 0)
            util.dt = dt_util
            util.slugify = lambda text: str(text).lower().replace(" ", "_")

    if "voluptuous" not in sys.modules:
        try:
            importlib.import_module("voluptuous")
        except ImportError:
            vol = _ensure_module("voluptuous")
            vol.ALLOW_EXTRA = "allow_extra"
            vol.Schema = lambda schema, extra=None: schema
