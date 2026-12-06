"""Quantity and numeric custom field controls for stock-tracked Homebox items."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import (
    HomeboxCustomFieldEntity,
    HomeboxItemEntity,
    add_custom_field_entities,
    add_dynamic_entities,
)
from .models import Item

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    add_dynamic_entities(
        coordinator,
        entry,
        async_add_entities,
        lambda: list(coordinator.data.tracked),
        lambda item_id: [QuantityNumber(coordinator, coordinator.data.items[item_id])],
    )
    add_custom_field_entities(
        coordinator, entry, async_add_entities, Platform.NUMBER, CustomFieldNumber
    )


class QuantityNumber(HomeboxItemEntity, NumberEntity):
    _attr_translation_key = "quantity"
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 1_000_000
    _attr_native_step = 1

    def __init__(self, coordinator: HomeboxCoordinator, item: Item) -> None:
        super().__init__(coordinator, item, "quantity")

    @property
    def native_value(self) -> float | None:
        return self.item.quantity if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (item := self.item) is None:
            return None
        return {
            "item_id": item.id,
            "asset_id": item.asset_id,
            "min_quantity": self.coordinator.min_quantity(item),
            "location": item.location_name,
            "url": self.coordinator.item_url(item.id),
        }

    async def async_set_native_value(self, value: float) -> None:
        if (item := self.item) is not None:
            await self.coordinator.async_set_quantity(item, value)


class CustomFieldNumber(HomeboxCustomFieldEntity, NumberEntity):
    """Editable numeric custom field on a stock-tracked Homebox item."""

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = -1_000_000_000
    _attr_native_max_value = 1_000_000_000
    _attr_native_step = 1

    @property
    def native_value(self) -> float | None:
        if (cf := self.custom_field) is None or cf.value is None:
            return None
        try:
            return float(cf.value)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        if (item := self.item) is not None and (cf := self.custom_field) is not None:
            await self.coordinator.async_set_custom_field(item, cf.name, cf.type, value)
