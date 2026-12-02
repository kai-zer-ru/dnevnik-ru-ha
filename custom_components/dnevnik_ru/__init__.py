"""Интеграция Dnevnik.ru: инициализация записи и координатора."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_PERSON_ID,
    CONF_PERSON_NAME,
    CONF_QUIET_HOURS,
    CONF_SCHOOL_ID,
    CONF_SCHOOL_NAME,
    CONF_UPDATE_INTERVAL_MIN,
    DEFAULT_UPDATE_INTERVAL_MIN,
    DOMAIN,
)
from .coordinator import DnevnikClient, DnevnikCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Создаём координатор, делаем первый опрос и поднимаем платформы."""
    session = async_get_clientsession(hass)
    client = DnevnikClient(session, entry.data[CONF_ACCESS_TOKEN])
    coordinator = DnevnikCoordinator(
        hass,
        client,
        entry_id=entry.entry_id,
        person_id=entry.data[CONF_PERSON_ID],
        person_name=entry.data[CONF_PERSON_NAME],
        school_id=entry.data[CONF_SCHOOL_ID],
        school_name=entry.data[CONF_SCHOOL_NAME],
        update_interval_min=entry.options.get(
            CONF_UPDATE_INTERVAL_MIN,
            entry.data.get(CONF_UPDATE_INTERVAL_MIN, DEFAULT_UPDATE_INTERVAL_MIN),
        ),
        quiet_hours=entry.options.get(
            CONF_QUIET_HOURS, entry.data.get(CONF_QUIET_HOURS, False)
        ),
    )
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """При смене опций — перезагружаем запись (подхватится интервал/тихие часы)."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Выгрузка: снимаем платформы и чистим hass.data."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.setdefault(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded
