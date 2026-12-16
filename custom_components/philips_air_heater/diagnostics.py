"""Diagnostics download: shows every property the heater reports."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_ACCESS_TOKEN, CONF_PHILIPS_USER_ID, CONF_REFRESH_TOKEN, CONF_USER_ID
from .coordinator import PhilipsHeaterConfigEntry

TO_REDACT = {
    CONF_ACCESS_TOKEN,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_PHILIPS_USER_ID,
    "email",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PhilipsHeaterConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "device": entry.runtime_data.diagnostics_snapshot(),
    }
