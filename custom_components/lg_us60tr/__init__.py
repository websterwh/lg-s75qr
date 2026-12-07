from __future__ import annotations

import logging
from typing import TypeAlias

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import DEFAULT_NAME
from .coordinator import LGUS60TRCoordinator

_LOGGER = logging.getLogger(__name__)

# Titles written by the model-specific builds this integration grew out of only
# feed the device name; entity_ids are derived once and stay untouched by this.
_LEGACY_TITLE_MARKERS = ("US60TR", "US60T", "US70TR", "S60TR", "S70T")

LGUS60TRConfigEntry: TypeAlias = ConfigEntry[LGUS60TRCoordinator]

PLATFORMS = (
    Platform.MEDIA_PLAYER,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SENSOR,
    Platform.SELECT,
)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Retitle an entry created by an older, model-specific build."""
    if entry.version < 2:
        if any(marker in entry.title for marker in _LEGACY_TITLE_MARKERS):
            hass.config_entries.async_update_entry(entry, title=DEFAULT_NAME)
        _LOGGER.info("Migrated soundbar entry %s to version 2", entry.entry_id)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: LGUS60TRConfigEntry) -> bool:
    """Set up an LG soundbar from a config entry."""
    _LOGGER.info("Setting up LG US60TR integration entry %s", entry.entry_id)
    coordinator = LGUS60TRCoordinator(hass, entry)
    entry.runtime_data = coordinator
    coordinator.async_initialize()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _LOGGER.info("LG US60TR integration entry %s is ready", entry.entry_id)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LGUS60TRConfigEntry) -> bool:
    """Unload an LG soundbar config entry."""
    _LOGGER.info("Unloading LG US60TR integration entry %s", entry.entry_id)
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_shutdown()
    _LOGGER.info("LG US60TR integration entry %s unloaded", entry.entry_id)
    return True
