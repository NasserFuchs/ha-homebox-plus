"""Text custom field controls for stock-tracked Homebox items."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.const import MAX_LENGTH_STATE_STATE, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HomeboxConfigEntry
from .entity import HomeboxCustomFieldEntity, add_custom_field_entities

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    add_custom_field_entities(
        coordinator, entry, async_add_entities, Platform.TEXT, CustomFieldText
    )


class CustomFieldText(HomeboxCustomFieldEntity, TextEntity):
    """Editable text custom field on a stock-tracked Homebox item."""

    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = MAX_LENGTH_STATE_STATE

    @property
    def native_value(self) -> str | None:
        if (cf := self.custom_field) is None:
            return None
        value = "" if cf.value is None else str(cf.value)
        return value[:MAX_LENGTH_STATE_STATE]

    async def async_set_value(self, value: str) -> None:
        if (item := self.item) is not None and (cf := self.custom_field) is not None:
            await self.coordinator.async_set_custom_field(item, cf.name, cf.type, value)
