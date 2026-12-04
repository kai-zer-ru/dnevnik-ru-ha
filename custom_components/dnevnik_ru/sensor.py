"""Сенсоры интеграции Dnevnik.ru."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities,
) -> None:
    """Создаёт все сенсоры записи."""
    coordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        [
            MarksTodaySensor(coordinator),
            MarksYesterdaySensor(coordinator),
            MarksWeekSensor(coordinator),
            MarksPrevWeekSensor(coordinator),
            HomeworkNextSensor(coordinator),
            HomeworkWeekSensor(coordinator),
            ScheduleWeekSensor(coordinator),
            FinalMarksSensor(coordinator),
            PeriodAvgSensor(coordinator),
            NewMarksSensor(coordinator),
            LastUpdateSensor(coordinator),
        ],
        update_before_add=False,
    )


class DnevnikSensor(CoordinatorEntity, SensorEntity):
    """База: общий доступ к снимку координатора и устройство-родитель."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, key: str, name: str, icon: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_unique_id = f"{coordinator.entry_id}_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = coordinator.device_info

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self.coordinator.data is not None


# ---------- оценки ----------


class MarksTodaySensor(DnevnikSensor):
    """Оценки, выставленные сегодня."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "marks_today", "Оценки за сегодня", "mdi:star-outline")

    @property
    def native_value(self) -> str:
        marks = self.coordinator.data.get("marks_today", [])
        if not marks:
            return "Нет оценок"
        return "; ".join(f"{m['subject']}: {m['value']}" for m in marks)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"marks": self.coordinator.data.get("marks_today", [])}


class MarksYesterdaySensor(DnevnikSensor):
    """Оценки, выставленные вчера."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "marks_yesterday", "Оценки за вчера", "mdi:star-half")

    @property
    def native_value(self) -> str:
        marks = self.coordinator.data.get("marks_yesterday", [])
        if not marks:
            return "Нет оценок"
        return "; ".join(f"{m['subject']}: {m['value']}" for m in marks)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"marks": self.coordinator.data.get("marks_yesterday", [])}


class _MarksWeekBase(DnevnikSensor):
    """Общее для недельных сенсоров: средний балл + статистика в атрибутах."""

    _attr_state_class = "measurement"
    _attr_native_unit_of_measurement = "балл"

    def _stats(self) -> dict[str, Any]:
        return self.coordinator.data.get(self._key, {})

    @property
    def native_value(self) -> float:
        return self._stats().get("avg") or 0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        s = self._stats()
        return {
            "count": s.get("count", 0),
            "avg": s.get("avg"),
            "by_day": s.get("by_day", {}),
            "by_subject": s.get("by_subject", {}),
            "marks": s.get("marks", []),
        }


class MarksWeekSensor(_MarksWeekBase):
    """Средний балл за текущую неделю."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "marks_week", "Оценки за неделю", "mdi:chart-line")


class MarksPrevWeekSensor(_MarksWeekBase):
    """Средний балл за прошлую неделю."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "marks_prev_week", "Оценки за прошлую неделю", "mdi:chart-bar")


# ---------- домашнее задание ----------


class HomeworkNextSensor(DnevnikSensor):
    """Домашка на следующий учебный день (в пятницу и в выходные — понедельник)."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "homework_next", "Домашка на завтра", "mdi:book-open-outline")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.get("homework_next", []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tasks = self.coordinator.data.get("homework_next", [])
        return {
            "date": self.coordinator.data.get("dates", {}).get("next_school_day"),
            "tasks": tasks,
            "has_files": any(t.get("files") for t in tasks),
        }


class HomeworkWeekSensor(DnevnikSensor):
    """Домашка на неделю вперёд (от сегодня)."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "homework_week", "Домашка на неделю", "mdi:clipboard-text-outline")

    @property
    def native_value(self) -> int:
        by_day = self.coordinator.data.get("homework_week", {})
        return sum(len(v) for v in by_day.values())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        by_day = self.coordinator.data.get("homework_week", {})
        return {
            "by_day": by_day,
            "has_files": any(t.get("files") for tasks in by_day.values() for t in tasks),
        }


# ---------- расписание ----------


class ScheduleWeekSensor(DnevnikSensor):
    """Уроки по дням на неделю вперёд из расписания класса, со временем."""

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "schedule_week", "Расписание на неделю", "mdi:calendar-clock")

    @property
    def native_value(self) -> int:
        today = self.coordinator.data.get("dates", {}).get("today")
        return len(self.coordinator.data.get("schedule_week", {}).get(today, []))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "by_day": self.coordinator.data.get("schedule_week", {}),
            "next_school_day": self.coordinator.data.get("dates", {}).get("next_school_day"),
        }


# ---------- итоговые оценки ----------


class FinalMarksSensor(DnevnikSensor):
    """Итоговые оценки по четвертям."""

    _attr_state_class = None

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "final_marks", "Итоговые оценки", "mdi:medal-outline")

    @property
    def native_value(self) -> str:
        fm = self.coordinator.data.get("final_marks", {})
        return fm.get("current_period") or "Нет данных"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        fm = self.coordinator.data.get("final_marks", {})
        return {
            "edu_group": fm.get("edu_group", ""),
            "current_period": fm.get("current_period"),
            "by_period": fm.get("by_period", {}),
        }


# ---------- средний балл четверти ----------


class PeriodAvgSensor(DnevnikSensor):
    """Средний балл текущей четверти из дневника, не пересчёт двух недель."""

    _attr_state_class = None

    def __init__(self, coordinator) -> None:
        super().__init__(
            coordinator, "period_avg", "Средний балл четверти", "mdi:chart-box-outline",
        )

    @property
    def native_value(self) -> str:
        avg = self.coordinator.data.get("period_avg") or {}
        return avg.get("period") or "Нет данных"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        avg = self.coordinator.data.get("period_avg") or {}
        return {
            "period": avg.get("period"),
            "by_subject": avg.get("by_subject") or {},
            "fetched_at": avg.get("fetched_at"),
        }


# ---------- новые оценки ----------


class NewMarksSensor(DnevnikSensor):
    """Счётчик новых оценок последнего цикла (сам обнуляется)."""

    _attr_state_class = None

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "new_marks", "Новые оценки", "mdi:bell-ring")

    @property
    def native_value(self) -> int:
        return len(self.coordinator.latest_new_marks)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        marks = self.coordinator.latest_new_marks
        return {"count": len(marks), "marks": marks}


# ---------- служебный ----------


class LastUpdateSensor(DnevnikSensor):
    """Время последнего удачного цикла (учитывая кэш после перезапуска)."""

    _attr_device_class = "timestamp"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "last_update", "Последнее обновление", "mdi:clock-outline")

    @property
    def native_value(self) -> datetime | None:
        raw = (self.coordinator.data or {}).get("last_sync")
        if not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
