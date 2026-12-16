"""Philips Air+ heaters (CX5120) through the Philips Air+ cloud."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.update_coordinator import UpdateFailed

from .coordinator import PhilipsHeaterConfigEntry, PhilipsHeaterCoordinator

PLATFORMS: list[Platform] = [Platform.CLIMATE, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: PhilipsHeaterConfigEntry) -> bool:
    """Set up from a config entry."""
    coordinator = PhilipsHeaterCoordinator(hass, entry)
    try:
        await coordinator.async_start()
    except UpdateFailed as err:
        await coordinator.async_stop()
        raise ConfigEntryNotReady(str(err)) from err
    except Exception:
        await coordinator.async_stop()
        raise

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PhilipsHeaterConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded

