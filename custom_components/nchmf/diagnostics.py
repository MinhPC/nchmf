"""Diagnostics cho NCHMF (Settings -> ... -> Download diagnostics)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_LAT, CONF_LON, DOMAIN

# Toạ độ người dùng/trạm -> che (file diagnostics hay được đính vào issue công khai).
TO_REDACT = {CONF_LAT, CONF_LON, "lat", "lon"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Xuất trạng thái coordinator + dữ liệu đã chuẩn hoá để chẩn đoán."""
    coordinator = hass.data[DOMAIN][entry.entry_id]
    diagnostics = {
        "entry": {
            "title": entry.title,
            "latitude": entry.data.get(CONF_LAT),
            "longitude": entry.data.get(CONF_LON),
            "options": dict(entry.options),
        },
        "last_update_success": coordinator.last_update_success,
        "update_interval_seconds": (
            coordinator.update_interval.total_seconds()
            if coordinator.update_interval
            else None
        ),
        "data": coordinator.data,
    }
    return async_redact_data(diagnostics, TO_REDACT)
