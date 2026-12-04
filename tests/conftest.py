"""Общая обвязка тестов интеграции Dnevnik.ru.

Подходит без pytest-homeassistant-custom-component: тесты работают
против установленного homeassistant, подменяя только внешние края
(клиент API, хранилища, время).
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import custom_components.dnevnik_ru.coordinator as coord_mod  # noqa: E402
from custom_components.dnevnik_ru.coordinator import DnevnikApiError, DnevnikCoordinator  # noqa: E402

TZ = ZoneInfo("Asia/Irkutsk")


@pytest.fixture(autouse=True)
def _no_frame_report(monkeypatch):
    """HA 2026.6 требует frame helper даже при создании координатора в тестах.

    Глушим report_usage — на прод это не влияет, только на тестовое окружение.
    """
    from homeassistant.helpers import frame

    monkeypatch.setattr(frame, "report_usage", lambda *a, **kw: None)


class _FakeConfig:
    """Кусок hass.config: пояс для оценок и path для Store с HA 2026.11."""

    def __init__(self, time_zone: str) -> None:
        self.time_zone = time_zone
        self.config_dir = "/tmp/hass-dnevnik-test"

    def path(self, *parts: str) -> str:
        """Путь внутри каталога конфигурации, как Config.path."""
        return str(Path(self.config_dir, *parts))


class FakeHass:
    """Минимум hass, которого касается координатор."""

    def __init__(self, time_zone: str = "Asia/Irkutsk") -> None:
        self.config = _FakeConfig(time_zone)
        self.data = {}  # служебное хранилище DataUpdateCoordinator

        class _Bus:
            def __init__(self) -> None:
                self.events: list[tuple[str, dict[str, Any]]] = []

            def async_fire(self, event_type: str, data: dict[str, Any]) -> None:
                self.events.append((event_type, data))

        self.bus = _Bus()



class FakeSnapshotStore:
    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.data = initial
        self.saved: list[dict[str, Any]] = []

    async def async_load(self) -> dict[str, Any] | None:
        return self.data

    async def async_save(self, data: dict[str, Any]) -> None:
        self.data = dict(data)
        self.saved.append(dict(data))


class FakeSeenStore:
    """Подмена хранилища виденных. initial — сырой словарь с диска или None."""

    def __init__(self, initial: dict[str, Any] | None = None) -> None:
        self.data = initial
        self.saved: list[dict[str, Any]] = []

    async def async_load(self) -> dict[str, Any]:
        from custom_components.dnevnik_ru.store import parse_seen

        return parse_seen(self.data)

    async def async_save(self, state: dict[str, Any]) -> None:
        from custom_components.dnevnik_ru.store import dump_seen

        self.data = dump_seen(state)
        self.saved.append(self.data)


class FakeClient:
    """Клиент с настраиваемыми ответами и протоколом вызовов.

    answers — метод -> ответ или исключение. Пример:
        {"marks_range": [марки], "homeworks": DnevnikApiError("500")}
    """

    def __init__(self, answers: dict[str, Any] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[str] = []

    def _answer(self, name: str) -> Any:
        self.calls.append(name)
        val = self.answers.get(name, [])
        if isinstance(val, Exception):
            raise val
        return val

    async def marks_range(self, *a, **kw): return self._answer("marks_range")
    async def marks_by_lesson_date(self, *a, **kw): return self._answer("marks_by_lesson_date")
    async def homeworks(self, *a, **kw): return self._answer("homeworks")

    async def schedules(self, person_id, group_id, date_from, date_to):
        self.schedule_call = (person_id, group_id, date_from, date_to)
        return self._answer("schedules")

    async def person_edu_groups(self, *a, **kw): return self._answer("person_edu_groups")
    async def reporting_periods(self, *a, **kw): return self._answer("reporting_periods")
    async def group_subjects(self, *a, **kw): return self._answer("group_subjects")

    async def subject_avg_mark(self, person_id, period_id, subject_id):
        self.calls.append("subject_avg_mark")
        val = self.answers.get("subject_avg_mark", {})
        if isinstance(val, Exception):
            raise val
        if isinstance(val, dict):
            got = val.get(subject_id, val.get(str(subject_id), ""))
            if isinstance(got, Exception):
                raise got
            return got
        return val

    async def all_final_marks(self, *a, **kw): return self._answer("all_final_marks")
    async def users_me(self): return self._answer("users_me")
    async def schools(self): return self._answer("schools")


def make_coordinator(
    hass: FakeHass,
    client: FakeClient | None = None,
    *,
    quiet_hours: bool = False,
    update_interval_min: int = 15,
) -> DnevnikCoordinator:
    """Координатор с подменёнными хранилищами (настоящий Store не трогаем)."""
    coord = DnevnikCoordinator(
        hass,
        client if client is not None else FakeClient(),
        entry_id="test_entry",
        person_id="1000024776071",
        person_name="Тестов Тест",
        school_id="53376",
        school_name="Школа №1",
        update_interval_min=update_interval_min,
        quiet_hours=quiet_hours,
    )
    coord._store = FakeSnapshotStore()
    coord._seen_store = FakeSeenStore()
    return coord


def freeze_now(monkeypatch, now_local: datetime) -> None:
    """Фиксирует время внутри модуля координатора (datetime.now)."""

    class FrozenDatetime(coord_mod.datetime):
        @classmethod
        def now(cls, tz=None):
            return now_local

    monkeypatch.setattr(coord_mod, "datetime", FrozenDatetime)


def no_sleep(monkeypatch) -> None:
    """Убирает 3-секундную паузу ретрая внутри _fetch."""
    import asyncio

    async def instant(_seconds: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", instant)


def iso(dt: datetime) -> str:
    return dt.isoformat()


@pytest.fixture
def now_local() -> datetime:
    """Среда 2026-12-02, 12:00 по Иркутску (как в реальном логе пользователя)."""
    return datetime(2026, 12, 2, 12, 0, 0, tzinfo=TZ)
