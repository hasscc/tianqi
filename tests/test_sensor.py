"""Regression tests for sensor state restoration."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests._stubs import install_stubs  # noqa: E402

install_stubs()

from custom_components.tianqi.sensor import SensorEntity  # noqa: E402


class RestoreStateTest(unittest.TestCase):
    def _sensor(self) -> SensorEntity:
        sensor = object.__new__(SensorEntity)
        sensor._name = "temperature"
        sensor._attr_extra_state_attributes = {}
        return sensor

    def test_unavailable_and_unknown_are_restored_as_none(self) -> None:
        for state in ("unavailable", "unknown"):
            sensor = self._sensor()
            sensor.async_restore_last_state(state, {})
            self.assertIsNone(sensor._attr_native_value, state)

    def test_unavailable_attribute_is_restored_as_none(self) -> None:
        sensor = self._sensor()
        sensor.async_restore_last_state(
            "unavailable", {"temperature": "unavailable"}
        )
        self.assertIsNone(sensor._attr_native_value)

    def test_valid_numeric_state_is_restored(self) -> None:
        sensor = self._sensor()
        sensor.async_restore_last_state("12.5", {})
        self.assertEqual(sensor._attr_native_value, "12.5")


if __name__ == "__main__":
    unittest.main()
