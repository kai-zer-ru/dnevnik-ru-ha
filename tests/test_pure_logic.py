"""Юнит-тесты чистых функций координатора: парсинг дат, среднее, вид оценки."""
from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.dnevnik_ru.coordinator import (
    _as_list,
    _avg,
    _decode_json_or_text,
    _mark_value_int,
    _mark_view,
    _parse_utc,
    _plain_avg_text,
    _week_stats,
)

TZ = ZoneInfo("Asia/Irkutsk")


class TestAsList:
    def test_list_of_dicts(self):
        assert _as_list([{"a": 1}, {"b": 2}]) == [{"a": 1}, {"b": 2}]

    def test_drops_non_dicts(self):
        assert _as_list([{"a": 1}, "строка", 5, None]) == [{"a": 1}]

    def test_dict_becomes_empty(self):
        assert _as_list({"a": 1}) == []

    def test_none_and_junk_become_empty(self):
        assert _as_list(None) == []
        assert _as_list("строка") == []
        assert _as_list(42) == []
        assert _as_list([]) == []


class TestParseUtc:
    def test_naive_treated_as_utc_and_converted(self):
        dt = _parse_utc("2026-12-02T06:57:48.031153", TZ)
        assert dt is not None
        # 06:57 UTC — это 14:57 по Иркутску
        assert dt.hour == 14 and dt.minute == 57
        assert dt.date() == datetime(2026, 12, 2).date()

    def test_aware_kept_as_is(self):
        dt = _parse_utc("2026-12-02T10:00:00+03:00", TZ)
        assert dt is not None
        assert dt.hour == 15  # 10:00 +03:00 = 15:00 по Иркутску

    def test_none_and_empty(self):
        assert _parse_utc(None, TZ) is None
        assert _parse_utc("", TZ) is None

    def test_garbage_is_none(self):
        assert _parse_utc("не дата", TZ) is None

    def test_timezone_produces_iso_date(self):
        # 2026-12-01T16:30 UTC = 2026-12-02 00:30 по Иркутску
        dt = _parse_utc("2026-12-01T16:30:00", TZ)
        assert dt is not None
        assert dt.date().isoformat() == "2026-12-02"


class TestAvg:
    def test_plain(self):
        assert _avg([5, 4, 3]) == 4.0

    def test_rounding(self):
        assert _avg([5, 5, 3]) == 4.33

    def test_ignores_junk(self):
        assert _avg([5, "н/д", None, 4]) == 4.5

    def test_empty_or_junk_is_none(self):
        assert _avg([]) is None
        assert _avg(["н/д"]) is None


class TestMarkValueInt:
    def test_string_and_int(self):
        assert _mark_value_int({"value": "5"}) == 5
        assert _mark_value_int({"value": 4}) == 4

    def test_whitespace(self):
        assert _mark_value_int({"value": " 4 "}) == 4

    def test_non_numeric_is_none(self):
        assert _mark_value_int({"value": "н/д"}) is None

    def test_missing_is_none(self):
        assert _mark_value_int({}) is None


class TestMarkView:
    def test_full_lesson_join(self):
        lessons = {101: {"subjectId": 7, "date": "2026-12-02T00:00:00", "number": 2, "title": "Умножение"}}
        subjects = {7: "Математика"}
        mark = {"value": "5", "mood": "Good", "lesson": 101, "date": "2026-12-02T06:57:48", "id_str": "m1"}
        view = _mark_view(mark, lessons, subjects, TZ)
        assert view["subject"] == "Математика"
        assert view["value"] == "5"
        assert view["mood"] == "хорошо"  # MOOD_MAP переводит на русский
        assert view["lesson_date"] == "2026-12-02"
        assert view["lesson_number"] == 2
        assert view["theme"] == "Умножение"
        assert view["set_at_local"] == "02.12 14:57"
        assert view["id"] == "m1"

    def test_without_lesson(self):
        mark = {"value": "3", "mood": "Average", "lesson": 999, "date": "2026-12-02T06:00:00"}
        view = _mark_view(mark, {}, {}, TZ)
        assert view["subject"] == "?"
        assert view["lesson_date"] is None
        assert view["theme"] is None

    def test_unknown_mood_kept_raw(self):
        mark = {"value": "4", "mood": "Mystery", "lesson": 1, "date": "2026-12-02T06:00:00"}
        view = _mark_view(mark, {1: {"subjectId": 1}}, {1: "Физика"}, TZ)
        assert view["mood"] == "Mystery"

    def test_bad_date_gives_none_local_time(self):
        mark = {"value": "4", "mood": "Good", "lesson": 1, "date": "мусор"}
        view = _mark_view(mark, {1: {"subjectId": 1}}, {1: "Физика"}, TZ)
        assert view["set_at_local"] is None

    def test_id_fallback_to_int_id(self):
        mark = {"value": "4", "mood": "Good", "lesson": 1, "date": "2026-12-02T06:00:00", "id": 777}
        view = _mark_view(mark, {1: {"subjectId": 1}}, {1: "Физика"}, TZ)
        assert view["id"] == 777


class TestWeekStats:
    def _lesson(self, number=1):
        return {"subjectId": 7, "date": "2026-12-02T00:00:00", "number": number, "title": "Тема"}

    def test_stats_and_sorting(self):
        marks = [
            {"value": "5", "mood": "Good", "lesson": 101, "date": "2026-12-02T04:00:00", "id_str": "a"},
            {"value": "3", "mood": "Average", "lesson": 102, "date": "2026-12-02T06:00:00", "id_str": "b"},
        ]
        stats = _week_stats(marks, {101: self._lesson(), 102: {**self._lesson(), "subjectId": 8}}, {7: "Математика", 8: "Русский"}, TZ)
        assert stats["count"] == 2
        assert stats["avg"] == 4.0
        assert stats["by_day"] == {"2026-12-02": 4.0}
        assert stats["by_subject"] == {
            "Математика": {"count": 1, "avg": 5.0},
            "Русский": {"count": 1, "avg": 3.0},
        }
        # отсортированы по времени выставления
        assert [m["id"] for m in stats["marks"]] == ["a", "b"]

    def test_unparseable_date_skipped_but_counted(self):
        marks = [{"value": "5", "date": "мусор", "lesson": 101, "id_str": "x"}]
        stats = _week_stats(marks, {101: self._lesson()}, {7: "Математика"}, TZ)
        assert stats["count"] == 1  # count считается по сырому списку
        assert stats["by_day"] == {}
        assert stats["marks"] == []

    def test_non_numeric_mark_counts_as_zero_in_avg(self):
        marks = [{"value": "н/д", "date": "2026-12-02T04:00:00", "lesson": 101, "id_str": "x"}]
        stats = _week_stats(marks, {101: self._lesson()}, {7: "Математика"}, TZ)
        assert stats["by_day"] == {"2026-12-02": 0.0}

    def test_empty(self):
        stats = _week_stats([], {}, {}, TZ)
        assert stats == {
            "count": 0,
            "avg": None,
            "by_day": {},
            "by_subject": {},
            "marks": [],
            "note": "по дате выставления",
        }


class TestPlainAvg:
    def test_comma_text_survives_json_decoder(self):
        assert _decode_json_or_text("4,67".encode()) == "4,67"
        assert _plain_avg_text("4,67") == "4,67"
        assert _plain_avg_text(" 5 ") == "5"
        assert _plain_avg_text(4.5) == "4.5"

    def test_rejects_blank_and_words(self):
        assert _plain_avg_text("") is None
        assert _plain_avg_text("нет") is None
        assert _plain_avg_text(None) is None
