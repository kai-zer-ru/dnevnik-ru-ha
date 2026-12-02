"""Персистентные данные интеграции Dnevnik.ru (переживают перезапуск HA)."""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

STORAGE_VERSION = 1


class DnevnikSnapshotStore:
    """Обёртка над Store: сохранение и загрузка последнего удачного снимка."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}.snapshot")

    async def async_load(self) -> dict[str, Any] | None:
        data = await self._store.async_load()
        return data if isinstance(data, dict) else None

    async def async_save(self, data: dict[str, Any]) -> None:
        await self._store.async_save(data)


class DnevnikSeenStore:
    """ID уже известных оценок: чтобы после рестарта не переобъявлять старые."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORAGE_VERSION, f"{DOMAIN}_{entry_id}.seen")

    async def async_load(self) -> set[str]:
        data = await self._store.async_load()
        if isinstance(data, dict) and isinstance(data.get("seen"), list):
            return {str(x) for x in data["seen"]}
        return set()

    async def async_save(self, ids: set[str]) -> None:
        # держим не больше 500 последних — этого с запасом хватает на окно в 2 недели
        await self._store.async_save({"seen": sorted(ids)[-500:]})
