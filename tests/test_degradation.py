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
    FakeSeenStore,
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


def homework_answer(works: list[dict]) -> dict:
    return {
        "subjects": [{"id": 7, "name": "Математика"}],
        "teachers": [],
        "lessons": [
            {"id": 101, "date": "2026-12-03T08:00:00", "number": 1,
             "subjectId": 7, "title": "Умножение"},
        ],
        "works": works,
    }


def work(work_id: str, text: str, end_date: str | None = None) -> dict:
    item = {"id": work_id, "text": text, "lesson": 101}
    if end_date is not None:
        item["endDate"] = end_date
    return item


class TestNewMarksDetection:
    async def test_first_run_silent(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["new_marks"] == []
        assert data["changed_marks"] == []
        assert data["new_homework"] == []
        assert hass.bus.events == []  # first run объявляет молча
        saved = coord._seen_store.saved[-1]
        assert saved["marks_ready"] is True
        assert saved["homework_ready"] is True
        assert saved["marks"]["m1"] == "5"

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
        assert data["changed_marks"] == []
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
        assert data["changed_marks"] == []

    async def test_changed_value_is_separate_event(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()

        answers = dict(GOOD_ANSWERS)
        answers["marks_range"] = [range_mark("m1", "2026-12-02T04:00:00", value="4")]
        coord.client = FakeClient(answers)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()

        assert data["new_marks"] == []
        assert len(hass.bus.events) == 1
        event_type, payload = hass.bus.events[0]
        assert event_type == "dnevnik_ru_changed_marks"
        mark = payload["marks"][0]
        assert mark["id"] == "m1"
        assert mark["value"] == "4"
        assert mark["previous_value"] == "5"
        assert payload["child"] == "Тестов Тест"
        assert coord._seen_store.data["marks"]["m1"] == "4"

    async def test_same_value_stays_quiet(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["changed_marks"] == []
        assert hass.bus.events == []

    async def test_legacy_seen_does_not_fire_changes(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        coord._seen_store = FakeSeenStore({"seen": ["m1"]})
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["new_marks"] == []
        assert data["changed_marks"] == []
        assert hass.bus.events == []
        assert coord._seen_store.data["marks"]["m1"] == "5"

        answers = dict(GOOD_ANSWERS)
        answers["marks_range"] = [range_mark("m1", "2026-12-02T04:00:00", value="3")]
        coord.client = FakeClient(answers)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["new_marks"] == []
        assert data["changed_marks"][0]["previous_value"] == "5"
        assert hass.bus.events[-1][0] == "dnevnik_ru_changed_marks"

    async def test_new_and_changed_in_one_cycle(self, monkeypatch, now_local):
        hass = FakeHass()
        coord = make_coordinator(hass, full_client())
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()

        answers = dict(GOOD_ANSWERS)
        answers["marks_range"] = [
            range_mark("m1", "2026-12-02T04:00:00", value="2"),
            range_mark("m2", "2026-12-02T05:00:00", value="5"),
        ]
        coord.client = FakeClient(answers)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert [m["id"] for m in data["new_marks"]] == ["m2"]
        assert [m["id"] for m in data["changed_marks"]] == ["m1"]
        assert [event[0] for event in hass.bus.events] == [
            "dnevnik_ru_new_marks",
            "dnevnik_ru_changed_marks",
        ]

    async def test_empty_first_poll_still_arms_after_restart(self, monkeypatch, now_local):
        hass = FakeHass()
        answers = dict(GOOD_ANSWERS)
        answers["marks_range"] = []
        coord = make_coordinator(hass, FakeClient(answers))
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        assert hass.bus.events == []
        stored = coord._seen_store.data

        hass2 = FakeHass()
        coord2 = make_coordinator(hass2, full_client())
        coord2._seen_store = FakeSeenStore(stored)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord2._async_update_data()
        assert [m["id"] for m in data["new_marks"]] == ["m1"]
        assert hass2.bus.events[0][0] == "dnevnik_ru_new_marks"


class TestNewHomeworkDetection:
    async def test_first_run_silent_then_new_work(self, monkeypatch, now_local):
        hass = FakeHass()
        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = homework_answer([work("w1", "параграф 5")])
        coord = make_coordinator(hass, FakeClient(answers))
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["new_homework"] == []
        assert hass.bus.events == []
        assert "w1" in coord._seen_store.data["homework"]

        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = homework_answer([
            work("w1", "параграф 5"),
            work("w2", "упр. 12", end_date="2026-12-04"),
        ])
        coord.client = FakeClient(answers)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["new_homework"] == [{
            "id": "w2",
            "subject": "Математика",
            "text": "упр. 12",
            "lesson_date": "2026-12-03",
        }]
        assert len(hass.bus.events) == 1
        event_type, payload = hass.bus.events[0]
        assert event_type == "dnevnik_ru_new_homework"
        assert payload["child"] == "Тестов Тест"
        assert payload["homeworks"] == data["new_homework"]

    async def test_same_work_stays_quiet(self, monkeypatch, now_local):
        hass = FakeHass()
        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = homework_answer([work("w1", "параграф 5")])
        coord = make_coordinator(hass, FakeClient(answers))
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["new_homework"] == []
        assert hass.bus.events == []

    async def test_work_without_id_is_ignored(self, monkeypatch, now_local):
        hass = FakeHass()
        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = homework_answer([{"text": "без id", "lesson": 101}])
        coord = make_coordinator(hass, FakeClient(answers))
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        answers["homeworks"] = homework_answer([
            {"text": "без id", "lesson": 101},
            work("w9", "с id"),
        ])
        coord.client = FakeClient(dict(answers))
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert [item["id"] for item in data["new_homework"]] == ["w9"]

    async def test_failed_homework_does_not_arm(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        hass = FakeHass()
        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = DnevnikApiError("500")
        coord = make_coordinator(hass, FakeClient(answers))
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()
        assert coord._seen_store.data["homework_ready"] is False
        assert hass.bus.events == []

        answers = dict(GOOD_ANSWERS)
        answers["homeworks"] = homework_answer([work("w1", "параграф 5")])
        coord.client = FakeClient(answers)
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["new_homework"] == []
        assert hass.bus.events == []
        assert coord._seen_store.data["homework_ready"] is True


PERIOD = {
    "id": 88001,
    "id_str": "88001",
    "name": "2 четверть",
    "number": 1,
    "start": "2026-11-10T00:00:00",
    "finish": "2026-12-28T00:00:00",
}
CLASS_SUBJECTS = [
    {"id": 7, "id_str": "7", "name": "Математика"},
    {"id": 8, "id_str": "8", "name": "Русский язык"},
]
SUBJECT_AVGS = {"7": "4,67", "8": "5"}


def avg_answers(avg=None) -> dict:
    answers = dict(GOOD_ANSWERS)
    answers["reporting_periods"] = [PERIOD]
    answers["group_subjects"] = CLASS_SUBJECTS
    answers["subject_avg_mark"] = SUBJECT_AVGS if avg is None else avg
    return answers


def avg_calls(client, name: str) -> int:
    return client.calls.count(name)


class TestPeriodAverage:
    async def test_fetches_each_subject_then_waits(self, monkeypatch, now_local):
        client = FakeClient(avg_answers())
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["period_avg"]["by_subject"] == {
            "Математика": "4,67",
            "Русский язык": "5",
        }
        assert data["period_avg"]["period"] == "2 четверть"
        assert avg_calls(client, "group_subjects") == 1
        assert avg_calls(client, "subject_avg_mark") == 2
        assert client.calls.index("all_final_marks") < client.calls.index("group_subjects")
        assert client.calls.index("group_subjects") < client.calls.index("subject_avg_mark")
        assert "period_avg_marks" not in client.calls

        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        await coord._async_update_data()
        assert avg_calls(client, "subject_avg_mark") == 2

        freeze_now(monkeypatch, now_local + timedelta(hours=6))
        await coord._async_update_data()
        assert avg_calls(client, "subject_avg_mark") == 4

    async def test_manual_refresh_and_new_period_fetch_immediately(self, monkeypatch, now_local):
        client = FakeClient(avg_answers())
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()

        coord._bypass_quiet_hours = True
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        await coord._async_update_data()
        assert avg_calls(client, "subject_avg_mark") == 4

        later = dict(PERIOD)
        later["id"] = 88002
        later["id_str"] = "88002"
        later["name"] = "3 четверть"
        client.answers["reporting_periods"] = [later]
        coord._periods = None
        coord._bypass_quiet_hours = False
        freeze_now(monkeypatch, now_local + timedelta(minutes=30))
        data = await coord._async_update_data()
        assert avg_calls(client, "subject_avg_mark") == 6
        assert data["period_avg"]["period"] == "3 четверть"

    async def test_one_subject_failure_keeps_the_rest(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        client = FakeClient(avg_answers({
            "7": "4,67",
            "8": DnevnikApiError("404"),
        }))
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["period_avg"]["by_subject"] == {"Математика": "4,67"}
        assert data["degraded"] is False

    async def test_all_subjects_fail_keeps_previous(self, monkeypatch, now_local):
        no_sleep(monkeypatch)
        client = FakeClient(avg_answers())
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        await coord._async_update_data()

        client.answers["subject_avg_mark"] = DnevnikApiError("500")
        coord._period_avg_at = None
        freeze_now(monkeypatch, now_local + timedelta(minutes=15))
        data = await coord._async_update_data()
        assert data["period_avg"]["by_subject"]["Математика"] == "4,67"
        assert data["degraded"] is False

    async def test_blank_subject_is_omitted(self, monkeypatch, now_local):
        client = FakeClient(avg_answers({"7": "4,67", "8": ""}))
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        assert data["period_avg"]["by_subject"] == {"Математика": "4,67"}

    async def test_auth_failure_stops_the_cycle(self, monkeypatch, now_local):
        client = FakeClient(avg_answers(DnevnikAuthError("401")))
        coord = make_coordinator(FakeHass(), client)
        freeze_now(monkeypatch, now_local)
        with pytest.raises(ConfigEntryAuthFailed):
            await coord._async_update_data()

    async def test_period_without_id_skips_request(self, monkeypatch, now_local):
        coord = make_coordinator(FakeHass(), full_client())
        freeze_now(monkeypatch, now_local)
        data = await coord._async_update_data()
        calls = client_calls(coord)
        assert "group_subjects" not in calls
        assert "subject_avg_mark" not in calls
        assert data["period_avg"]["by_subject"] == {}
