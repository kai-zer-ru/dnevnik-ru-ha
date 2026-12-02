"""Бинарный сенсор соединения с API Dnevnik.ru."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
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
    async_add_entities([ConnectionBinarySensor(coordinator)])


class ConnectionBinarySensor(CoordinatorEntity[DnevnikCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_name = "Соединение с API"
    _attr_icon = "mdi:cloud-check"

    def __init__(self, coordinator: DnevnikCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry_id}_connection"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.last_update_success

    @property
    def icon(self) -> str | None:
        """При деградации — предупреждающая иконка, без изменения состояния."""
        data = self.coordinator.data or {}
        if data.get("degraded"):
            return "mdi:cloud-alert"
        return self._attr_icon

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        error = self.coordinator.last_exception
        return {
            "last_error": str(error) if error else None,
            "last_sync": data.get("last_sync"),
            "degraded": data.get("degraded", False),
            "stale_sections": data.get("stale_sections", []),
        }
