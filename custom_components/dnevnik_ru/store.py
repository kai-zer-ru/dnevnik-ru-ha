"""Персистентные данные интеграции Dnevnik.ru (переживают перезапуск HA)."""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1
# Хватает с запасом на окно оценок в две недели и на неделю домашних заданий.
_SEEN_LIMIT = 500


class DnevnikSnapshotStore:
    """Обёртка над Store: сохранение и загрузка последнего удачного снимка."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}.snapshot")

    async def async_load(self) -> dict[str, Any] | None:
        data = await self._store.async_load()
        return data if isinstance(data, dict) else None

    async def async_save(self, data: dict[str, Any]) -> None:
        await self._store.async_save(data)


def empty_seen() -> dict[str, Any]:
    """Пустое состояние: ни оценок, ни домашних заданий ещё не запоминали."""
    return {
        "marks": {},
        "homework": set(),
        "marks_ready": False,
        "homework_ready": False,
    }


def parse_seen(data: Any) -> dict[str, Any]:
    """Читает файл виденных.

    Старый формат — только список id оценок в ключе ``seen``, без значений.
    Такие id считаются уже виденными, но значение неизвестно: событие
    «оценка изменилась» по ним не шлём, пока не запишем текущее значение.
    """
    state = empty_seen()
    if not isinstance(data, dict):
        return state

    if "marks" in data or "marks_ready" in data:
        state["marks_ready"] = bool(data.get("marks_ready"))
        raw_marks = data.get("marks")
        if isinstance(raw_marks, dict):
            state["marks"] = {
                str(key): None if value is None else str(value)
                for key, value in raw_marks.items()
            }
    elif isinstance(data.get("seen"), list):
        state["marks_ready"] = True
        state["marks"] = {str(item): None for item in data["seen"]}

    if "homework" in data or "homework_ready" in data:
        state["homework_ready"] = bool(data.get("homework_ready"))
        raw_homework = data.get("homework")
        if isinstance(raw_homework, list):
            state["homework"] = {str(item) for item in raw_homework}
    return state


def dump_seen(state: dict[str, Any]) -> dict[str, Any]:
    """Готовит состояние к записи: не больше ``_SEEN_LIMIT`` последних id."""
    marks = dict(sorted(state["marks"].items())[-_SEEN_LIMIT:])
    homework = sorted(state["homework"])[-_SEEN_LIMIT:]
    return {
        "marks": marks,
        "homework": homework,
        "marks_ready": bool(state["marks_ready"]),
        "homework_ready": bool(state["homework_ready"]),
    }


class DnevnikSeenStore:
    """Виденные оценки (id → значение) и id домашних заданий.

    После рестарта старые оценки и задания не объявляются снова.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}.seen")

    async def async_load(self) -> dict[str, Any]:
        return parse_seen(await self._store.async_load())

    async def async_save(self, state: dict[str, Any]) -> None:
        await self._store.async_save(dump_seen(state))
