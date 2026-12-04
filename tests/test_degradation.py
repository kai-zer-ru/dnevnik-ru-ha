"""Поведение координатора: деградация при сбоях API, кэш, тихие часы, детекция."""
from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.dnevnik_ru.coordinator import DnevnikApiError, DnevnikAuthError

from tests.conftest import (
    FakeClient,
    FakeHass,
    freeze_now,
    make_coordinator,
    no_sleep,
)


def range_mark(id_str: str, date_utc: str, value: str = "5") -> dict:
    return {"id_str": id_str, "id": id_str, "value": value, "mood": "Good",
            "lesson": 101, "date": date_utc}


GOOD_ANSWERS = {
    "marks_range": [range_mark("m1", "2026-12-02T04:00:00")],
    "marks_by_lesson_date": [range_mark("t1", "2026-12-02T06:57:48")],
    "homeworks": {"works": [], "lessons": [], "subjects": [], "teachers": []},
    "schedules": {"days": []},
    "person_edu_groups": [{"type": "Group", "id": 2524, "name": "3А", "schoolID": "53376",
                           "parentIds": None, "studyyear": 2026}],
    "reporting_periods": [{"name": "2 четверть", "number": 1, "periodType": "quarter",
                           "start": "2026-11-10", "finish": "2026-12-28"}],
    "all_final_marks": {"marks": [], "works": [], "subjects": [], "workTypes": []},
}


def full_client() -> FakeClient:
    return FakeClient(dict(GOOD_ANSWERS))


class TestDegradation:
    async def test_all_fail_no_cache_raises(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        err = DnevnikApiError("500 Internal Server Error")
        client = FakeClient({name: err for name in GOOD_ANSWERS})
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        with pytest.raises(UpdateFailed):
            await coord._async_update_data()

    async def test_all_fail_with_cache_keeps_entities(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        err = DnevnikApiError("500")
        client = FakeClient({name: err for name in GOOD_ANSWERS})
        coord = make_coordinator(FakeHass(), client)
        prev = {"last_sync": "2026-12-02T09:00:00+08:00", "marks_week": {"avg": 4.0}}
        coord.data = prev
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["degraded"] is True
        assert data["last_sync"] == prev["last_sync"]  # время полной синхронизации не двигается
        assert data["marks_week"] == prev["marks_week"]

    async def test_partial_fail_marks_stale_sections(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = DnevnikApiError("500")
        coord = make_coordinator(FakeHass(), FakeClient(answers))
        prev = {
            "last_sync": "2026-12-02T09:00:00+08:00",
            "homework_week": {"2026-12-03": [{"subject": "Математика", "text": "старое"}]},
            "marks_today": [],
            "marks_yesterday": [],
            "marks_week": {"avg": None},
            "marks_prev_week": {"avg": None},
            "lessons_by_day": {},
            "homework_next": [],
            "schedule_week": {},
        }
        coord.data = prev
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["degraded"] is True
        assert data["stale_sections"] == [
            "lessons_by_day", "homework_week", "homework_next",
        ]
        # ДЗ взято из прошлого снимка
        assert data["homework_week"] == prev["homework_week"]
        # оценки при этом свежие
        assert [m["id"] for m in data["marks_week"]["marks"]] == ["m1"]
        # last_sync не двигается — только для полных синхронизаций
        assert data["last_sync"] == prev["last_sync"]
        # но новый снимок сохранён в кэш
        assert len(coord._store.saved) == 1

    async def test_no_failures_not_degraded(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        coord = make_coordinator(FakeHass(), full_client())
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["degraded"] is False
        assert "stale_sections" not in data

    async def test_auth_error_raises_reauth(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        client = FakeClient({"marks_range": DnevnikAuthError("Токен недействителен (401)")})
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        with pytest.raises(ConfigEntryAuthFailed):
            await coord._async_update_data()

    async def test_retry_on_first_failure(self, monkeypatch, now_local):
        """Первый сбой ретраится: второй вызов той же ручки должен вернуть данные."""
        no_sleep(monkeypatch)
        calls = {"n": 0}

        class FlakyClient(FakeClient):
            async def homeworks(self, *a, **kw):
                self.calls.append("homeworks")
                calls["n"] += 1
                if calls["n"] == 1:
                    raise DnevnikApiError("500 сбой")
                return GOOD_ANSWERS["homeworks"]

        coord = make_coordinator(FakeHass(), FlakyClient(dict(GOOD_ANSWERS)))
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert calls["n"] == 2
        assert data["degraded"] is False
        assert data["schedule_week"] == {}


class TestScheduleFetch:
    async def test_uses_class_not_subgroup_and_keeps_hours(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        answers = dict(GOOD_ANSWERS)
        answers["person_edu_groups"] = [
            {"type": "Subgroup", "id": 99, "name": "анг ГМВ", "schoolID": "53376",
             "parentIds": [2524931615910596416], "studyyear": 2026},
            {"type": "Group", "id": 1, "name": "2А", "schoolID": "53376",
             "parentIds": None, "studyyear": 2025},
            {"type": "Group", "id": 2524931615910596416, "name": "3А", "schoolID": "53376",
             "parentIds": None, "studyyear": 2026},
        ]
        answers["schedules"] = {
            "days": [{
                "date": "2026-12-02T00:00:00",
                "subjects": [{"id": 7, "name": "Математика"}],
                "teachers": [{"person": {"id": 3, "shortName": "Алла Ч"}, "role": ""}],
                "lessons": [
                    {"number": 2, "title": "Площадь", "subjectId": 7,
                     "teachers": [3], "hours": "14:00 - 14:40"},
                    {"number": 1, "title": "Устный счёт", "subjectId": 7,
                     "teachers": [3], "hours": "13:05 - 13:45"},
                ],
            }]
        }
        client = FakeClient(answers)
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert client.schedule_call[1] == 2524931615910596416
        assert client.schedule_call[2] == "2026-12-02"
        lessons = data["schedule_week"]["2026-12-02"]
        assert [lesson["number"] for lesson in lessons] == [1, 2]
        assert lessons[0]["hours"] == "13:05 - 13:45"
        assert lessons[0]["time_start"] == "13:05"
        assert lessons[0]["subject"] == "Математика"
        assert lessons[0]["theme"] == "Устный счёт"
        assert "schedules" in client.calls
        assert client.calls.index("homeworks") < client.calls.index("schedules")

    async def test_schedule_failure_does_not_stale_homework(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        answers = dict(GOOD_ANSWERS)
        answers["schedules"] = DnevnikApiError("500")
        coord = make_coordinator(FakeHass(), FakeClient(answers))
        prev = {
            "last_sync": "2026-12-02T09:00:00+08:00",
            "schedule_week": {"2026-12-02": [{"number": 1, "subject": "Математика"}]},
            "homework_week": {},
        }
        coord.data = prev
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["stale_sections"] == ["schedule_week"]
        assert data["schedule_week"] == prev["schedule_week"]
        assert data["homework_week"] == {}


class TestCacheOnRestart:
    async def test_fresh_cache_skips_api(self, monkeypatch, now_local):
        coord = make_coordinator(FakeHass(), full_client())
        cached = {"last_sync": (now_local - timedelta(minutes=2)).isoformat(), "marks_week": {}}
        coord._store.data = cached
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data is cached  # отдали кэш без запросов
        assert client_calls(coord) == []

    async def test_stale_cache_ignored(self, monkeypatch, now_local):
        coord = make_coordinator(FakeHass(), full_client())
        old = {"last_sync": (now_local - timedelta(hours=2)).isoformat()}
        coord._store.data = old
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data is not old
        assert data["degraded"] is False


def client_calls(coord):
    return coord.client.calls


class TestQuietHours:
    async def test_skip_within_window_with_data(self, monkeypatch):
        # 03:00 — внутри тихих часов (00–06)
        from datetime import datetime
        from zoneinfo import ZoneInfo

        night_now = datetime(2026, 12, 2, 3, 0, tzinfo=ZoneInfo("Asia/Irkutsk"))

        coord = make_coordinator(FakeHass(), full_client(), quiet_hours=True)
        coord.data = {"last_sync": "старые данные"}
        freeze_now(monkeypatch, night_now)
        data = await coord._async_update_data()
        assert data == {"last_sync": "старые данные"}
        assert client_calls(coord) == []

    async def test_manual_refresh_ignores_quiet_hours(self, monkeypatch):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        night_now = datetime(2026, 12, 2, 3, 0, tzinfo=ZoneInfo("Asia/Irkutsk"))
        coord = make_coordinator(FakeHass(), full_client(), quiet_hours=True)
        coord.data = {"last_sync": "старые данные"}
        coord._bypass_quiet_hours = True
        freeze_now(monkeypatch, night_now)
        data = await coord._async_update_data()
        assert client_calls(coord)
        assert data["degraded"] is False
        assert data["last_sync"] != "старые данные"

    async def test_no_skip_outside_window(self, monkeypatch, now_local):
        coord = make_coordinator(FakeHass(), full_client(), quiet_hours=True)
        freeze_now(monkeypatch, now_local)  # 12:00 — не тихие часы
        data = await coord._async_update_data()
        assert data["degraded"] is False


class TestNewMarksDetection:
    async def test_first_run_silent(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["new_marks"] == []
        assert hass.bus.events == []  # first run объявляет молча
        # но идентификаторы сохранены
        assert coord._seen_store.saved  # first_run сохраняет

    async def test_new_mark_fires_event(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        assert hass.bus.events == []  # first run — молча

        # вторая оценка появилась в окне
        answers = dict(GOOD_ANSWERS)
        answers["marks_range"] = [
            range_mark("m1", "2026-12-02T04:00:00"),
            range_mark("m2", "2026-12-02T05:00:00"),
        ]
        coord.client = FakeClient(answers)
        later = now_local + timedelta(minutes=15)
        freeze_now(monkeypatch, later)
        data = await coord._async_update_data()
        assert [m["id"] for m in data["new_marks"]] == ["m2"]
        assert len(hass.bus.events) == 1
        event_type, payload = hass.bus.events[0]
        assert event_type == "dnevnik_ru_new_marks"
        assert payload["child"] == "Тестов Тест"
        assert payload["marks"][0]["id"] == "m2"

    async def test_no_duplicates_after_seen(self, monkeypatch, now_local):
        coord = make_coordinator(FakeHass(), full_client())
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["new_marks"] == []  # те же оценки повторно не объявляются
