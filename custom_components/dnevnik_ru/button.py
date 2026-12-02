"""Кнопка «Обновить данные» интеграции Dnevnik.ru."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DnevnikCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: DnevnikCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([RefreshButton(coordinator)])


class RefreshButton(CoordinatorEntity[DnevnikCoordinator], ButtonEntity):
    """Ручное обновление: опрос сразу, без ожидания интервала."""

    _attr_has_entity_name = True
    _attr_name = "Обновить данные"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: DnevnikCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_refresh"
        self._attr_device_info = coordinator.device_info

    async def async_press(self) -> None:
        """Запускает внеочередной цикл опроса, в том числе в тихие часы."""
        await self.coordinator.async_refresh_now()
