"""Boolean custom field controls for stock-tracked Homebox items."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import Platform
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
        coordinator, entry, async_add_entities, Platform.SWITCH, CustomFieldSwitch
    )


class CustomFieldSwitch(HomeboxCustomFieldEntity, SwitchEntity):
    """Editable boolean custom field on a stock-tracked Homebox item."""

    @property
    def is_on(self) -> bool | None:
        if (cf := self.custom_field) is None:
            return None
        return bool(cf.value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        if (item := self.item) is not None and (cf := self.custom_field) is not None:
            await self.coordinator.async_set_custom_field(item, cf.name, cf.type, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if (item := self.item) is not None and (cf := self.custom_field) is not None:
            await self.coordinator.async_set_custom_field(item, cf.name, cf.type, False)
