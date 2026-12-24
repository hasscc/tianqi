"""Regression tests for hourly forecasts and recorder attributes."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._stubs import install_stubs  # noqa: E402

install_stubs()

from homeassistant.util import dt as dt_util  # noqa: E402

from custom_components.tianqi.weather import WeatherEntity  # noqa: E402

HOURLY = {
    "hourly_temperature",
    "hourly_skycon",
    "hourly_cloudrate",
    "hourly_precipitation",
}


class WeatherTest(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.client = SimpleNamespace(
            hass=None,
            station_code="test",
            station_name="Test",
            entry_id="test",
            device_info=None,
            config={"caiyun": True},
            data={
                "hourlies": [{"ja": "00", "jf": dt_util.now().strftime("%Y%m%d%H00")}]
            },
            async_update_hourlies=AsyncMock(),
        )
        self.entity = WeatherEntity(self.client)

    async def test_hourly_forecast_replaces_previous_samples(self) -> None:
        """Repeated forecast requests must not extend the card's time series."""
        for _ in range(2):
            forecast = await self.entity.async_forecast_hourly()
            self.assertEqual(len(forecast), 1)
            for key in HOURLY:
                self.assertEqual(len(self.entity.extra_state_attributes[key]), 1, key)

        self.client.data["hourlies"] = []
        await self.entity.async_forecast_hourly()
        for key in HOURLY:
            self.assertEqual(self.entity.extra_state_attributes[key], [])

    async def test_without_caiyun(self) -> None:
        """Standard forecasts do not need card attributes."""
        self.client.config["caiyun"] = False
        entity = WeatherEntity(self.client)
        self.assertEqual(len(await entity.async_forecast_hourly()), 1)
        self.assertTrue(HOURLY.isdisjoint(entity.extra_state_attributes))

    async def test_live_attributes_are_kept_out_of_history(self) -> None:
        """Only bulky attributes should be excluded from recorder storage."""
        await self.entity.async_forecast_hourly()
        self.assertTrue(HOURLY.issubset(self.entity.extra_state_attributes))
        self.assertEqual(
            self.entity._unrecorded_attributes,
            HOURLY | {"forecast", "indexes", "indexes_short"},
        )
