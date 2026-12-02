"""Тесты сборки снимка: окна дат, разбивка по неделям, фильтры ДЗ, итоговые."""
from __future__ import annotations

from datetime import datetime

import pytest
from zoneinfo import ZoneInfo

from tests.conftest import FakeHass, make_coordinator

TZ = ZoneInfo("Asia/Irkutsk")


def build(coord, now_local, *, marks_range=None, marks_today=None, marks_yesterday=None,
          hw=None, periods=None, finals=None, edu_group="3А"):
    return coord._build_snapshot(
        now_local, marks_range or [], marks_today or [], marks_yesterday or [],
        hw or {}, periods or [], finals, edu_group, TZ,
    )


@pytest.fixture
def coord():
    return make_coordinator(FakeHass())


class TestDates:
    def test_wednesday_window(self, coord, now_local):
        snap = build(coord, now_local)
        d = snap["dates"]
        assert d["today"] == "2026-12-02"
        assert d["yesterday"] == "2026-12-01"
        assert d["tomorrow"] == "2026-12-03"
        assert d["week_start"] == "2026-11-30"   # понедельник
        assert d["week_end"] == "2026-12-06"     # воскресенье
        assert d["prev_monday"] == "2026-11-23"

    def test_friday_next_school_day_is_monday(self, coord):
        friday = datetime(2026, 12, 4, 12, 0, tzinfo=TZ)
        snap = build(coord, friday)
        assert snap["dates"]["next_school_day"] == "2026-12-07"

    def test_saturday_next_school_day_is_monday(self, coord):
        saturday = datetime(2026, 12, 5, 12, 0, tzinfo=TZ)
        snap = build(coord, saturday)
        assert snap["dates"]["next_school_day"] == "2026-12-07"

    def test_wednesday_next_school_day_is_tomorrow(self, coord, now_local):
        snap = build(coord, now_local)
        assert snap["dates"]["next_school_day"] == "2026-12-03"


class TestMarksSplit:
    def _mark(self, id_str, date_utc, value="5"):
        return {"id_str": id_str, "id": id_str, "value": value, "mood": "Good",
                "lesson": 101, "date": date_utc}

    def test_current_and_prev_week_split(self, coord, now_local):
        marks_range = [
            self._mark("m1", "2026-12-02T04:00:00"),    # среда текущей недели
            self._mark("m2", "2026-11-26T04:00:00"),    # четверг прошлой
            self._mark("m3", "2026-11-15T04:00:00"),    # раньше окна — выпадает
        ]
        snap = build(coord, now_local, marks_range=marks_range)
        assert [m["id"] for m in snap["marks_week"]["marks"]] == ["m1"]
        assert [m["id"] for m in snap["marks_prev_week"]["marks"]] == ["m2"]

    def test_boundary_monday_belongs_to_current_week(self, coord, now_local):
        # 2026-11-30 — понедельник текущей недели
        snap = build(coord, now_local, marks_range=[self._mark("m1", "2026-11-30T04:00:00")])
        assert len(snap["marks_week"]["marks"]) == 1
        assert snap["marks_prev_week"]["marks"] == []


class TestHomework:
    def _hw(self, works, lessons=None):
        return {
            "subjects": [{"id": 7, "name": "Математика"}],
            "teachers": [{"id": 3, "shortName": "Иванова И.И."}],
            "lessons": lessons if lessons is not None else [
                {"id": 101, "date": "2026-12-03T08:00:00", "number": 1,
                 "subjectId": 7, "title": "Умножение", "teachers": [3]},
            ],
            "works": works,
        }

    def test_works_grouped_by_due_date(self, coord, now_local):
        hw = self._hw([
            {"text": "Стр. 42, №5", "lesson": 101},
            {"text": "Стр. 43, №7", "lesson": 101, "endDate": "2026-12-05"},
        ])
        snap = build(coord, now_local, hw=hw)
        assert snap["homework_week"]["2026-12-03"][0]["subject"] == "Математика"
        assert "2026-12-05" in snap["homework_week"]

    def test_stub_texts_filtered(self, coord, now_local):
        hw = self._hw([
            {"text": "-", "lesson": 101},
            {"text": "_", "lesson": 101},
            {"text": "   ", "lesson": 101},
            {"text": "параграф 5, упр. 12", "lesson": 101},
        ])
        snap = build(coord, now_local, hw=hw)
        assert len(snap["homework_week"]["2026-12-03"]) == 1
        assert snap["homework_week"]["2026-12-03"][0]["text"] == "параграф 5, упр. 12"

    def test_files_from_dict_and_string(self, coord, now_local):
        hw = self._hw([
            {"text": "задача", "lesson": 101,
             "files": [{"name": "lis.pdf", "id": 9}, "картинка.jpg", 132414846]},
        ])
        snap = build(coord, now_local, hw=hw)
        task = snap["homework_week"]["2026-12-03"][0]
        assert task["has_files"] is True
        assert task["files"] == [
            {"name": "lis.pdf", "file_id": 9},
            {"name": "картинка.jpg", "file_id": None},
            {"name": "вложение 132414846", "file_id": 132414846},
        ]

    def test_homework_next_uses_next_school_day(self, coord):
        # Пятница: homework_next должен указывать на понедельник
        hw = self._hw([
            {"text": "на понедельник", "lesson": 101,
             "endDate": "2026-12-07"},  # при датировке урока 03.12 due = endDate
            {"text": "на пятницу", "lesson": 101, "endDate": "2026-12-04"},
        ])
        friday = datetime(2026, 12, 4, 12, 0, tzinfo=TZ)
        snap = build(coord, friday, hw=hw)
        assert [t["text"] for t in snap["homework_next"]] == ["на понедельник"]

    def test_past_days_excluded_from_week(self, coord, now_local):
        hw = self._hw([], lessons=[
            {"id": 100, "date": "2026-11-24T08:00:00", "number": 1, "subjectId": 7},
            {"id": 101, "date": "2026-12-03T08:00:00", "number": 1, "subjectId": 7},
        ])
        snap = build(coord, now_local, hw=hw)
        assert "2026-11-24" not in snap["schedule_week"]
        assert "2026-12-03" in snap["schedule_week"]

    def test_lessons_sorted_by_number(self, coord, now_local):
        hw = self._hw([], lessons=[
            {"id": 3, "date": "2026-12-03T08:00:00", "number": 3, "subjectId": 7},
            {"id": 1, "date": "2026-12-03T08:00:00", "number": 1, "subjectId": 7},
        ])
        snap = build(coord, now_local, hw=hw)
        numbers = [l["number"] for l in snap["lessons_by_day"]["2026-12-03"]]
        assert numbers == [1, 3]


class TestFinalMarks:
    def test_by_period_and_year(self, coord, now_local):
        periods = [
            {"name": "2 четверть", "number": 1, "periodType": "quarter", "start": "2026-11-10", "finish": "2026-12-28"},
            {"name": "1 четверть", "number": 0, "periodType": "quarter", "start": "2026-09-01", "finish": "2026-10-30"},
        ]
        finals = {
            "subjects": [{"id": 7, "name": "Математика"}],
            "works": [
                {"id": 1, "subjectId": 7, "periodType": "quarter", "periodNumber": 0},
                {"id": 2, "subjectId": 7, "periodType": "year", "periodNumber": 0},
            ],
            "marks": [
                {"work": 1, "textValue": "4"},
                {"work": 2, "textValue": "5"},
            ],
        }
        snap = build(coord, now_local, periods=periods, finals=finals)
        fm = snap["final_marks"]
        assert fm["edu_group"] == "3А"
        assert fm["current_period"] == "2 четверть"
        assert fm["by_period"]["1 четверть"]["Математика"] == "4"
        assert fm["by_period"]["Год"]["Математика"] == "5"  # «Год» в конце

    def test_work_without_match_skipped(self, coord, now_local):
        finals = {"works": [], "marks": [{"work": 999, "textValue": "5"}]}
        snap = build(coord, now_local, finals=finals)
        assert snap["final_marks"]["by_period"] == {}

    def test_unknown_period_number(self, coord, now_local):
        finals = {
            "works": [{"id": 1, "subjectId": 7, "periodType": "quarter", "periodNumber": 5}],
            "marks": [{"work": 1, "textValue": "3"}],
        }
        snap = build(coord, now_local, finals=finals)
        assert snap["final_marks"]["by_period"]["Четверть 6"]["?"] == "3"
