"""Тесты чистых парсеров config_flow: дети, имена, школы."""
from __future__ import annotations

from custom_components.dnevnik_ru.config_flow import (
    _extract_persons,
    _person_id,
    _person_label,
    _schools_from_groups,
)


class TestExtractPersons:
    def test_student_token_self_person(self):
        me = {"personId": 1000024776071, "firstName": "Тест", "lastName": "Тестов"}
        persons = _extract_persons(me)
        assert len(persons) == 1
        assert _person_id(persons[0]) == "1000024776071"

    def test_parent_children_list(self):
        me = {"personId": 111, "context": {
            "children": [
                {"personId": 200, "shortName": "Иванов Иван"},
                {"personId": 201, "shortName": "Иванова Анна"},
            ]
        }}
        persons = _extract_persons(me)
        assert [p["personId"] for p in persons] == [200, 201]

    def test_parent_children_dict(self):
        me = {"context": {"children": {"a": {"personId": 200}}}}
        assert _person_id(_extract_persons(me)[0]) == "200"

    def test_context_persons_key(self):
        me = {"personId": 111, "contextPersons": [{"personId": 300, "shortName": "Ребёнок"}]}
        assert _person_id(_extract_persons(me)[0]) == "300"

    def test_dedup_by_id(self):
        me = {"context": {
            "children": [{"personId": 200, "shortName": "Иван"}],
            "contextPersons": [{"personId": "200", "shortName": "Иван дубль"}],
        }}
        persons = _extract_persons(me)
        assert len(persons) == 1
        assert persons[0]["shortName"] == "Иван"

    def test_person_without_id_skipped(self):
        me = {"context": {"children": [{"shortName": "без id"}]}}
        # нет ни детей с id, ни собственной персоны
        assert _extract_persons(me) == []

    def test_junk_input(self):
        assert _extract_persons(None) == []
        assert _extract_persons("строка") == []
        assert _extract_persons({}) == []


class TestPersonLabel:
    def test_short_name_first(self):
        assert _person_label({"shortName": "Иванов И.", "firstName": "Иван"}) == "Иванов И."

    def test_first_last_fallback(self):
        assert _person_label({"firstName": "Иван", "lastName": "Иванов"}) == "Иван Иванов"

    def test_nickname_then_id(self):
        assert _person_label({"nickName": "вован"}) == "вован"
        assert _person_label({"personId": 42}) == "42"

    def test_id_fallback(self):
        assert _person_label({"id": 7}) == "7"


class TestSchoolsFromGroups:
    def test_groups_to_schools(self):
        groups = [
            {"type": "Group", "schoolID": "53376", "studyyear": 2026, "name": "3А"},
            {"type": "Group", "schoolID": "53376", "studyyear": 2025, "name": "2А"},
            {"type": "Group", "schoolID": "99999", "studyyear": 2025, "name": "Другая школа"},
        ]
        schools = _schools_from_groups(groups)
        assert schools[0] == ("53376", "3А")  # свежий год выше
        assert schools[1] == ("99999", "Другая школа")

    def test_subgroup_skipped(self):
        groups = [{"type": "Subgroup", "schoolID": "53376", "studyyear": 2026, "name": "Кружок"}]
        assert _schools_from_groups(groups) == []

    def test_fields_variants(self):
        groups = [
            {"schoolId_str": "111", "studyyear": 2026},
            {"schoolID": "222", "fullName": "Лицей", "studyyear": 2024},
            {"school_id": 333},
        ]
        schools = dict(_schools_from_groups(groups))
        assert set(schools) == {"111", "222", "333"}
        assert schools["222"] == "Лицей"
        assert schools["333"] == "333"  # без имени — id вместо названия

    def test_junk(self):
        assert _schools_from_groups(None) == []
        assert _schools_from_groups([None, "строка"]) == []
        assert _schools_from_groups([{"type": "Group", "studyyear": 2026}]) == []  # нет schoolID
