"""Regression tests for PR #16 retry, init, and weather setup handling."""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
import unittest
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TypedDict
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_module(name: str) -> types.ModuleType:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        sys.modules[name] = module
    return module


def _install_stubs() -> None:
    """Install minimal stubs when aiohttp or homeassistant is unavailable."""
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

                def __init__(self, total: float | None = None, connect: float | None = None) -> None:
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

            typing_mod = _ensure_module("homeassistant.helpers.typing")
            typing_mod.ConfigType = dict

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


_install_stubs()

import aiohttp  # noqa: E402
from homeassistant.const import Platform  # noqa: E402
from homeassistant.exceptions import ConfigEntryAuthFailed  # noqa: E402

from custom_components.tianqi import api as tianqi_api  # noqa: E402
from custom_components.tianqi.client import TianqiClient  # noqa: E402
from custom_components.tianqi.weather import WeatherEntity  # noqa: E402


class _FakeCoordinator:
    def __init__(self, name: str, last_update_success: bool = True) -> None:
        self.name = name
        self.last_update_success = last_update_success
        self.listeners = []
        self.refresh_requests = 0

    def async_add_listener(self, cb):
        self.listeners.append(cb)
        return lambda: self.listeners.remove(cb)

    async def async_config_entry_first_refresh(self):
        return None

    async def async_refresh(self):
        return None

    async def async_request_refresh(self):
        self.refresh_requests += 1


class _FakeClient:
    def __init__(
        self,
        data=None,
        coordinators=(),
        caiyun=False,
        *,
        has_entry: bool = False,
    ) -> None:
        self.tasks: list[asyncio.Task] = []
        self.hass_bg_calls = 0
        self.entry_bg_calls = 0

        def _create_bg_task(coro, name=None):
            self.hass_bg_calls += 1
            task = asyncio.create_task(coro, name=name)
            self.tasks.append(task)
            return task

        def _create_entry_bg_task(hass, coro, name=None):
            assert hass is self.hass
            self.entry_bg_calls += 1
            task = asyncio.create_task(coro, name=name)
            self.tasks.append(task)
            return task

        self.hass = types.SimpleNamespace(
            config=types.SimpleNamespace(location_name="demo"),
            async_create_background_task=_create_bg_task,
        )
        self.entry = (
            types.SimpleNamespace(async_create_background_task=_create_entry_bg_task)
            if has_entry
            else None
        )
        self.station_code = "demo"
        self.station_name = "Demo"
        self.entry_id = "entry1"
        self.device_info = {}
        self.area_id = "101010100"
        self.config = {"caiyun": caiyun}
        self.data = {} if data is None else dict(data)
        self.entities = {}
        self.coordinators = list(coordinators)
        self.async_update_dailies = AsyncMock()
        self.async_update_hourlies = AsyncMock()

    async def run_tasks(self) -> None:
        """Run tasks created through hass, including follow-up refresh tasks."""
        seen = 0
        while True:
            pending = [task for task in self.tasks if not task.done()]
            if not pending:
                # Let done callbacks create their follow-up tasks.
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                if len(self.tasks) == seen and all(
                    task.done() for task in self.tasks
                ):
                    return
                seen = len(self.tasks)
                continue
            await asyncio.gather(*pending)
            seen = len(self.tasks)


def _make_response_error(status: int) -> aiohttp.ClientResponseError:
    try:
        return aiohttp.ClientResponseError(status)
    except TypeError:
        return aiohttp.ClientResponseError(
            request_info=None, history=(), status=status, message=""
        )


def _make_retry_due(entity: WeatherEntity, name: str) -> None:
    """Move the retry timestamp into the past so the next update schedules it."""
    entity._forecast_retry_at[name] -= entity._forecast_retry_interval(name) + 1


class TestAiohttpRetry(unittest.IsolatedAsyncioTestCase):
    async def test_connection_error_retries_then_succeeds(self) -> None:
        calls = 0

        @tianqi_api.aiohttp_retry()
        async def flaky() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise aiohttp.ClientConnectionError("temporary reset")
            return "ok"

        with patch.object(tianqi_api.asyncio, "sleep", new_callable=AsyncMock) as sleep_mock:
            result = await flaky()

        self.assertEqual(result, "ok")
        self.assertEqual(calls, 3)
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [0.5, 1.0])

    async def test_timeout_error_stops_after_three_attempts(self) -> None:
        calls = 0

        @tianqi_api.aiohttp_retry()
        async def always_timeout() -> str:
            nonlocal calls
            calls += 1
            raise TimeoutError("timed out")

        with patch.object(tianqi_api.asyncio, "sleep", new_callable=AsyncMock) as sleep_mock:
            with self.assertRaises(TimeoutError):
                await always_timeout()

        self.assertEqual(calls, 3)
        self.assertEqual([call.args[0] for call in sleep_mock.call_args_list], [0.5, 1.0])

    async def test_http_404_is_not_retried(self) -> None:
        calls = 0

        @tianqi_api.aiohttp_retry()
        async def not_found() -> str:
            nonlocal calls
            calls += 1
            raise _make_response_error(404)

        with patch.object(tianqi_api.asyncio, "sleep", new_callable=AsyncMock) as sleep_mock:
            with self.assertRaises(aiohttp.ClientResponseError):
                await not_found()

        self.assertEqual(calls, 1)
        sleep_mock.assert_not_called()

    async def test_http_503_is_retried(self) -> None:
        calls = 0

        @tianqi_api.aiohttp_retry()
        async def unavailable() -> str:
            nonlocal calls
            calls += 1
            if calls < 2:
                raise _make_response_error(503)
            return "recovered"

        with patch.object(tianqi_api.asyncio, "sleep", new_callable=AsyncMock) as sleep_mock:
            result = await unavailable()

        self.assertEqual(result, "recovered")
        self.assertEqual(calls, 2)
        sleep_mock.assert_awaited_once_with(0.5)


class TestClientAsyncInit(unittest.IsolatedAsyncioTestCase):
    def _make_bare_client(self, coordinators):
        client = object.__new__(TianqiClient)
        client.station = types.SimpleNamespace(area_id="101010100")
        client.entry = object()
        client.coordinators = coordinators
        client._remove_listeners = []
        return client

    async def test_init_tolerates_single_failure_and_runs_concurrently(self) -> None:
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        done: list[str] = []

        c1 = _FakeCoordinator("alarms")
        c2 = _FakeCoordinator("summary")

        async def fail_first():
            first_started.set()
            await second_started.wait()
            raise RuntimeError("boom")

        async def succeed_second():
            second_started.set()
            await first_started.wait()
            done.append("summary")

        c1.async_config_entry_first_refresh = fail_first
        c2.async_config_entry_first_refresh = succeed_second

        client = self._make_bare_client([c1, c2])
        await asyncio.wait_for(client.async_init(), timeout=1.0)

        self.assertEqual(done, ["summary"])
        self.assertEqual(len(client._remove_listeners), 2)

    async def test_init_propagates_cancelled_error(self) -> None:
        c1 = _FakeCoordinator("alarms")

        async def cancel_first():
            raise asyncio.CancelledError()

        c1.async_config_entry_first_refresh = cancel_first

        client = self._make_bare_client([c1])
        with self.assertRaises(asyncio.CancelledError):
            await client.async_init()

    async def test_init_propagates_authentication_failure(self) -> None:
        c1 = _FakeCoordinator("alarms")

        async def fail_auth():
            raise ConfigEntryAuthFailed("reauth required")

        c1.async_config_entry_first_refresh = fail_auth

        client = self._make_bare_client([c1])
        with self.assertRaises(ConfigEntryAuthFailed):
            await client.async_init()


class TestWeatherEntitySetupResilience(unittest.IsolatedAsyncioTestCase):
    async def test_failed_coordinator_is_nudged_in_background(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        hourlies = _FakeCoordinator("hourlies", last_update_success=False)
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies, hourlies],
            caiyun=True,
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()

        self.assertTrue(entity.added)
        self.assertIs(client.entities[Platform.WEATHER], entity)
        self.assertEqual(dailies.refresh_requests, 0)
        self.assertEqual(hourlies.refresh_requests, 0)
        self.assertEqual(entity._forecast_refresh_tasks, {})
        self.assertIn("dailies", entity._forecast_retry_at)
        self.assertIn("hourlies", entity._forecast_retry_at)

        _make_retry_due(entity, "dailies")
        _make_retry_due(entity, "hourlies")
        await entity.async_update_from_client()
        await client.run_tasks()

        client.async_update_dailies.assert_not_awaited()
        client.async_update_hourlies.assert_not_awaited()
        self.assertEqual(dailies.refresh_requests, 1)
        self.assertEqual(hourlies.refresh_requests, 1)
        self.assertEqual(entity._attr_extra_state_attributes["forecast"], [])
        self.assertEqual(entity._attr_extra_state_attributes["hourly_temperature"], [])
        self.assertEqual(entity.async_write_ha_state.call_count, 2)

    async def test_background_retry_is_throttled(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        await entity.async_update_from_client()
        await client.run_tasks()
        self.assertEqual(dailies.refresh_requests, 0)

        for attempt, expected_interval in ((1, 120), (2, 240), (3, 480)):
            _make_retry_due(entity, "dailies")
            await entity.async_update_from_client()
            await client.run_tasks()
            self.assertEqual(dailies.refresh_requests, attempt)
            self.assertEqual(entity._forecast_retry_attempts["dailies"], attempt)
            self.assertEqual(
                entity._forecast_retry_interval("dailies"), expected_interval
            )

        _make_retry_due(entity, "dailies")
        await entity.async_update_from_client()
        await client.run_tasks()
        self.assertEqual(dailies.refresh_requests, 3)
        self.assertEqual(entity._forecast_retry_attempts["dailies"], 3)

    async def test_config_entry_uses_entry_background_task(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)

        async def refresh() -> None:
            dailies.refresh_requests += 1
            dailies.last_update_success = True
            client.data["dailies"] = [
                {"fa": "00", "fi": "12/24", "fc": "22", "fd": "10"}
            ]

        dailies.async_request_refresh = refresh
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
            has_entry=True,
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        _make_retry_due(entity, "dailies")
        await entity.async_update_from_client()
        await client.run_tasks()

        self.assertEqual(client.entry_bg_calls, 2)
        self.assertEqual(client.hass_bg_calls, 0)

    async def test_missing_data_with_successful_coordinators_uses_background(
        self,
    ) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=True)
        hourlies = _FakeCoordinator("hourlies", last_update_success=True)
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies, hourlies],
            caiyun=True,
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        await client.run_tasks()
        self.assertEqual(dailies.refresh_requests, 0)
        self.assertEqual(hourlies.refresh_requests, 0)

        _make_retry_due(entity, "dailies")
        _make_retry_due(entity, "hourlies")
        await entity.async_update_from_client()
        await client.run_tasks()

        client.async_update_dailies.assert_not_awaited()
        client.async_update_hourlies.assert_not_awaited()
        self.assertEqual(dailies.refresh_requests, 1)
        self.assertEqual(hourlies.refresh_requests, 1)
        self.assertEqual(entity._attr_extra_state_attributes["forecast"], [])

    async def test_background_retry_success_refreshes_entity(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
            caiyun=True,
        )

        async def refresh() -> None:
            dailies.refresh_requests += 1
            dailies.last_update_success = True
            client.data["dailies"] = [
                {
                    "fa": "00",
                    "fi": "12/24",
                    "fc": "22",
                    "fd": "10",
                    "fn": "50",
                    "fe": "东风",
                }
            ]

        dailies.async_request_refresh = refresh
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        self.assertEqual(entity._attr_extra_state_attributes["forecast"], [])
        _make_retry_due(entity, "dailies")
        await entity.async_update_from_client()

        await client.run_tasks()

        self.assertEqual(dailies.refresh_requests, 1)
        self.assertNotIn("dailies", entity._forecast_refresh_tasks)
        self.assertEqual(entity._forecast_update_tasks, set())
        self.assertEqual(len(entity._attr_extra_state_attributes["forecast"]), 1)
        self.assertGreaterEqual(entity.async_write_ha_state.call_count, 2)

    async def test_removal_cancels_background_retry_tasks(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        gate = asyncio.Event()

        async def refresh() -> None:
            dailies.refresh_requests += 1
            await gate.wait()

        dailies.async_request_refresh = refresh
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        _make_retry_due(entity, "dailies")
        await entity.async_update_from_client()
        tasks = list(entity._forecast_refresh_tasks.values())
        self.assertEqual(len(tasks), 1)

        await entity.async_will_remove_from_hass()

        self.assertFalse(entity.added)
        self.assertEqual(entity._forecast_refresh_tasks, {})
        await asyncio.gather(*tasks, return_exceptions=True)
        self.assertTrue(all(task.cancelled() for task in tasks))

    async def test_removal_cancels_post_refresh_task(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        gate = asyncio.Event()

        async def refresh() -> None:
            dailies.refresh_requests += 1
            dailies.last_update_success = True
            client.data["dailies"] = [
                {"fa": "00", "fi": "12/24", "fc": "22", "fd": "10"}
            ]

        async def slow_update() -> None:
            await gate.wait()

        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
        )
        dailies.async_request_refresh = refresh
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()
        entity._async_update_after_forecast_refresh = slow_update

        await entity.async_added_to_hass()
        _make_retry_due(entity, "dailies")
        await entity.async_update_from_client()
        refresh_tasks = list(entity._forecast_refresh_tasks.values())
        await asyncio.gather(*refresh_tasks)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        update_tasks = list(entity._forecast_update_tasks)
        self.assertEqual(len(update_tasks), 1)

        await entity.async_will_remove_from_hass()
        await asyncio.gather(*update_tasks, return_exceptions=True)
        self.assertTrue(all(task.cancelled() for task in update_tasks))

    async def test_fallback_forecast_fetch_error_does_not_fail_entity_add(self) -> None:
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[],
            caiyun=True,
        )
        client.async_update_dailies.side_effect = TimeoutError("dailies down")
        client.async_update_hourlies.side_effect = aiohttp.ClientConnectionError("hourlies down")
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()

        self.assertTrue(entity.added)
        self.assertIs(client.entities[Platform.WEATHER], entity)
        client.async_update_dailies.assert_awaited_once()
        client.async_update_hourlies.assert_awaited_once()
        self.assertEqual(entity._attr_extra_state_attributes["forecast"], [])
        entity.async_write_ha_state.assert_called_once()

    async def test_later_forecast_data_is_picked_up_even_if_coordinator_not_yet_ok(self) -> None:
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[_FakeCoordinator("dailies", last_update_success=False)],
            caiyun=True,
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()

        await entity.async_added_to_hass()
        self.assertEqual(entity._attr_extra_state_attributes["forecast"], [])
        await client.run_tasks()

        client.data["dailies"] = [
            {"fa": "00", "fi": "12/24", "fc": "22", "fd": "10", "fn": "50", "fe": "东风"}
        ]
        await entity.async_update_from_client()
        self.assertEqual(len(entity._attr_extra_state_attributes["forecast"]), 1)
        client.async_update_dailies.assert_not_awaited()

    async def test_added_and_registry_not_set_when_update_raises(self) -> None:
        client = _FakeClient(data={"dataSK": {"weathercode": "d00"}})
        entity = WeatherEntity(client)
        entity.async_update_from_client = AsyncMock(side_effect=RuntimeError("unexpected"))

        with self.assertRaises(RuntimeError):
            await entity.async_added_to_hass()

        self.assertFalse(entity.added)
        self.assertNotIn(Platform.WEATHER, client.entities)

    async def test_rollback_cancels_scheduled_retry_tasks(self) -> None:
        dailies = _FakeCoordinator("dailies", last_update_success=False)
        gate = asyncio.Event()

        async def refresh() -> None:
            dailies.refresh_requests += 1
            await gate.wait()

        dailies.async_request_refresh = refresh
        client = _FakeClient(
            data={"dataSK": {"weathercode": "d00", "temp": "20"}},
            coordinators=[dailies],
        )
        entity = WeatherEntity(client)
        entity.async_write_ha_state = unittest.mock.MagicMock()
        entity._forecast_retry_at["dailies"] = -1e9
        entity.async_forecast_hourly = AsyncMock(side_effect=RuntimeError("boom"))

        with self.assertRaises(RuntimeError):
            await entity.async_added_to_hass()

        self.assertFalse(entity.added)
        self.assertNotIn(Platform.WEATHER, client.entities)
        self.assertEqual(entity._forecast_refresh_tasks, {})
        self.assertEqual(entity._forecast_update_tasks, set())
        await asyncio.gather(*client.tasks, return_exceptions=True)
        self.assertTrue(all(task.cancelled() for task in client.tasks))


if __name__ == "__main__":
    unittest.main()
