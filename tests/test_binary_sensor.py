"""Тесты бинарного сенсора соединения: деградация видна в атрибутах."""
from __future__ import annotations

from custom_components.dnevnik_ru.binary_sensor import ConnectionBinarySensor

from tests.conftest import FakeHass, make_coordinator


def make_sensor():
    coord = make_coordinator(FakeHass())
    return coord, ConnectionBinarySensor(coord)


class TestConnectionSensor:
    def test_healthy(self):
        coord, sensor = make_sensor()
        coord.last_update_success = True
        coord.data = {"last_sync": "2026-12-02T09:00:00+08:00"}
        assert sensor.is_on is True
        attrs = sensor.extra_state_attributes
        assert attrs["degraded"] is False
        assert attrs["stale_sections"] == []
        assert attrs["last_sync"] == "2026-12-02T09:00:00+08:00"
        assert sensor.icon == "mdi:cloud-check"

    def test_degraded_shown(self):
        coord, sensor = make_sensor()
        coord.last_update_success = True
        coord.data = {
            "last_sync": "2026-12-02T09:00:00+08:00",
            "degraded": True,
            "stale_sections": ["homework_week", "schedule_week"],
        }
        assert sensor.is_on is True  # частичная деградация — связь есть
        attrs = sensor.extra_state_attributes
        assert attrs["degraded"] is True
        assert attrs["stale_sections"] == ["homework_week", "schedule_week"]
        assert sensor.icon == "mdi:cloud-alert"

    def test_full_failure_off(self):
        coord, sensor = make_sensor()
        coord.last_update_success = False
        coord.last_exception = RuntimeError("500 Internal Server Error")
        coord.data = None
        assert sensor.is_on is False
        attrs = sensor.extra_state_attributes
        assert attrs["last_error"] == "500 Internal Server Error"
        assert attrs["last_sync"] is None
        assert attrs["degraded"] is False
