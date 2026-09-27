"""Binary sensors for Homebox Plus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import HomeboxEntity, HomeboxItemEntity, add_dynamic_entities
from .models import Item

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [AnyLowStockBinarySensor(coordinator), MaintenanceOverdueBinarySensor(coordinator)]
    )
    add_dynamic_entities(
        coordinator,
        entry,
        async_add_entities,
        lambda: list(coordinator.data.tracked),
        lambda item_id: [LowStockBinarySensor(coordinator, coordinator.data.items[item_id])],
    )


class AnyLowStockBinarySensor(HomeboxEntity, BinarySensorEntity):
    _attr_translation_key = "any_low_stock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "any_low_stock")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.low_stock_items())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"items": [i.name for i in self.coordinator.low_stock_items()]}


class MaintenanceOverdueBinarySensor(HomeboxEntity, BinarySensorEntity):
    _attr_translation_key = "maintenance_overdue"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "maintenance_overdue_problem")

    @property
    def is_on(self) -> bool:
        today = dt_util.now().date()
        return any(
            not m.completed and m.scheduled_date and m.scheduled_date < today
            for m in self.coordinator.data.maintenance
        )


class LowStockBinarySensor(HomeboxItemEntity, BinarySensorEntity):
    _attr_translation_key = "low_stock"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: HomeboxCoordinator, item: Item) -> None:
        super().__init__(coordinator, item, "low_stock")

    @property
    def is_on(self) -> bool | None:
        if (item := self.item) is None:
            return None
        return self.coordinator.is_low(item)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (item := self.item) is None:
            return None
        return {
            "quantity": item.quantity,
            "min_quantity": self.coordinator.min_quantity(item),
            "restock_quantity": self.coordinator.restock_quantity(item),
            "location": item.location_name,
            "asset_id": item.asset_id,
        }
