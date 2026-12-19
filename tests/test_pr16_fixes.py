"""Regression tests for PR #16 retry, init, and weather setup handling."""

from __future__ import annotations

import asyncio
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._stubs import install_stubs  # noqa: E402

install_stubs()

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
