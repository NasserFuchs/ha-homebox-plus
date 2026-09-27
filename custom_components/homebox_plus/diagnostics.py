"""Diagnostics for Homebox Plus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_KEY, CONF_URL
from homeassistant.core import HomeAssistant

from .coordinator import HomeboxConfigEntry

TO_REDACT = {CONF_API_KEY, CONF_URL}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HomeboxConfigEntry
) -> dict[str, Any]:
    c = entry.runtime_data
    data = c.data
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "server_version": c.server_version,
        "currency": c.currency,
        "statistics": data.statistics,
        "counts": {
            "items": len(data.items),
            "locations": len(data.locations),
            "tags": len(data.tags),
            "maintenance": len(data.maintenance),
            "tracked": len(data.tracked),
            "low_stock": len(c.low_stock_items()),
            "with_warranty_date": sum(1 for i in data.items.values() if i.warranty_expires),
        },
        "tracked_items": [
            {
                "quantity": data.items[i].quantity,
                "min_quantity": c.min_quantity(data.items[i]),
                "fields": sorted(data.items[i].fields),
            }
            for i in data.tracked
            if i in data.items
        ],
    }
