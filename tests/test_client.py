"""Regression tests for weather summary parsing and sk_2d fallback."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._stubs import install_stubs  # noqa: E402

install_stubs()

from custom_components.tianqi.client import (  # noqa: E402
    RE_DATA_SK,
    RE_DATA_ZS,
    TianqiClient,
)

AREA_ID = "101221703"
SUMMARY_PATH = f"weather_index/{AREA_ID}.html"
FALLBACK_PATH = f"sk_2d/{AREA_ID}.html"


def _make_client(responses):
    client = object.__new__(TianqiClient)
    client.station = SimpleNamespace(area_id=AREA_ID)
    client.data = {}
    client.decode = lambda data: data
    client.push_state = MagicMock()
    client.async_fetch = AsyncMock(side_effect=lambda path, *args, **kwargs: responses[path])
    return client


class SummaryTest(IsolatedAsyncioTestCase):
    def test_regex_matches_sk_without_semicolon_at_end(self) -> None:
        payload = {"temp": "6.8", "aqi": "141", "nested": {"a": 1}}
        match = RE_DATA_SK.search(f"var dataSK = {json.dumps(payload)}")
        self.assertIsNotNone(match)
        self.assertEqual(json.loads(match.group(1)), payload)

    def test_regex_matches_datazs_with_semicolon(self) -> None:
        payload = {"zs": {"lk_name": "路况指数"}, "cn": "x"}
        text = f"var dataSK = {{\"temp\": \"6.8\"}};var dataZS = {json.dumps(payload)};"
        match = RE_DATA_ZS.search(text)
        self.assertIsNotNone(match)
        self.assertEqual(json.loads(match.group(1)), payload)

    async def test_forbidden_summary_falls_back_to_sk_2d(self) -> None:
        sk_payload = {"temp": "6.8", "weather": "霾"}
        client = _make_client(
            {
                SUMMARY_PATH: (403, "<html>Forbidden</html>"),
                FALLBACK_PATH: (200, f"var dataSK = {json.dumps(sk_payload)}"),
            }
        )

        data = await client.async_update_summary()

        self.assertEqual(data["dataSK"], sk_payload)
        self.assertNotIn("summary_text", data)
        client.push_state.assert_called_once_with(sk_payload)
        self.assertEqual(
            [call.args[0] for call in client.async_fetch.await_args_list],
            [SUMMARY_PATH, FALLBACK_PATH],
        )

    async def test_fallback_keeps_datazs_from_summary_response(self) -> None:
        sk_payload = {"temp": "6.8"}
        zs_payload = {"zs": {"lk_name": "路况指数"}}
        summary = (
            "var dataSK = ;"
            f"var dataZS = {json.dumps(zs_payload)};"
        )
        client = _make_client(
            {
                SUMMARY_PATH: (200, summary),
                FALLBACK_PATH: (200, f"var dataSK = {json.dumps(sk_payload)}"),
            }
        )

        data = await client.async_update_summary()

        self.assertEqual(data["dataSK"], sk_payload)
        self.assertEqual(data["dataZS"], zs_payload["zs"])

    async def test_failed_fallback_keeps_previous_data(self) -> None:
        client = _make_client(
            {
                SUMMARY_PATH: (403, "<html>Forbidden</html>"),
                FALLBACK_PATH: (500, "error"),
            }
        )

        data = await client.async_update_summary()

        self.assertNotIn("dataSK", data)
        self.assertEqual(data["summary_text"], "<html>Forbidden</html>")
        client.push_state.assert_not_called()

    async def test_invalid_datazs_does_not_raise(self) -> None:
        client = _make_client(
            {
                SUMMARY_PATH: (
                    200,
                    'var dataSK = {"temp": "6.8"};var dataZS = {invalid};',
                ),
                FALLBACK_PATH: (200, ""),
            }
        )

        data = await client.async_update_summary()

        self.assertEqual(data["dataSK"], {"temp": "6.8"})
        self.assertNotIn("dataZS", data)


if __name__ == "__main__":
    import unittest

    unittest.main()
