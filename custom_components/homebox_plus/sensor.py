"""Sensors for Homebox Plus."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import CONF_DEVICE_LINKS, CONF_LOCATION_SENSORS, CONF_TAG_SENSORS
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import HomeboxEntity, add_dynamic_entities
from .models import HomeboxData, Item, MaintenanceEntry

PARALLEL_UPDATES = 0
MAX_LIST_ATTR = 50


def _today() -> date:
    return dt_util.now().date()


def _pending(data: HomeboxData) -> list[MaintenanceEntry]:
    return sorted(
        (m for m in data.maintenance if not m.completed and m.scheduled_date),
        key=lambda m: m.scheduled_date,  # type: ignore[arg-type,return-value]
    )


def _overdue(data: HomeboxData) -> list[MaintenanceEntry]:
    today = _today()
    return [m for m in _pending(data) if m.scheduled_date < today]  # type: ignore[operator]


def _due_within(data: HomeboxData, days: int) -> list[MaintenanceEntry]:
    today = _today()
    end = today + timedelta(days=days)
    return [m for m in _pending(data) if today <= m.scheduled_date <= end]  # type: ignore[operator]


def _expiring(coordinator: HomeboxCoordinator) -> list[Item]:
    today = _today()
    end = today + timedelta(days=coordinator.warranty_days)
    return sorted(
        (
            i
            for i in coordinator.data.items.values()
            if not i.archived
            and not i.lifetime_warranty
            and i.warranty_expires
            and today <= i.warranty_expires <= end
        ),
        key=lambda i: i.warranty_expires,  # type: ignore[arg-type,return-value]
    )


def _maint_list(entries: list[MaintenanceEntry]) -> dict[str, Any]:
    return {"entries": [m.as_dict() for m in entries[:MAX_LIST_ATTR]]}


def _item_brief(coordinator: HomeboxCoordinator, item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "asset_id": item.asset_id,
        "quantity": item.quantity,
        "location": item.location_name,
        "warranty_expires": item.warranty_expires.isoformat() if item.warranty_expires else None,
    }


@dataclass(frozen=True, kw_only=True)
class HomeboxSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HomeboxCoordinator], Any]
    attrs_fn: Callable[[HomeboxCoordinator], dict[str, Any]] | None = None
    monetary: bool = False


HUB_SENSORS: tuple[HomeboxSensorDescription, ...] = (
    HomeboxSensorDescription(
        key="total_items",
        translation_key="total_items",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.data.statistics.get("totalItems"),
    ),
    HomeboxSensorDescription(
        key="total_locations",
        translation_key="total_locations",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: c.data.statistics.get("totalLocations", len(c.data.locations)),
    ),
    HomeboxSensorDescription(
        key="total_tags",
        translation_key="total_tags",
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=lambda c: c.data.statistics.get("totalTags", len(c.data.tags)),
    ),
    HomeboxSensorDescription(
        key="total_value",
        translation_key="total_value",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        monetary=True,
        value_fn=lambda c: c.data.statistics.get("totalItemPrice"),
    ),
    HomeboxSensorDescription(
        key="items_with_warranty",
        translation_key="items_with_warranty",
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        value_fn=lambda c: c.data.statistics.get("totalWithWarranty"),
    ),
    HomeboxSensorDescription(
        key="tracked_items",
        translation_key="tracked_items",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.data.tracked),
    ),
    HomeboxSensorDescription(
        key="low_stock",
        translation_key="low_stock",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.low_stock_items()),
        attrs_fn=lambda c: {
            "items": [
                {**_item_brief(c, i), "min_quantity": c.min_quantity(i)}
                for i in c.low_stock_items()[:MAX_LIST_ATTR]
            ]
        },
    ),
    HomeboxSensorDescription(
        key="maintenance_overdue",
        translation_key="maintenance_overdue",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(_overdue(c.data)),
        attrs_fn=lambda c: _maint_list(_overdue(c.data)),
    ),
    HomeboxSensorDescription(
        key="maintenance_due_today",
        translation_key="maintenance_due_today",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(_due_within(c.data, 0)),
        attrs_fn=lambda c: _maint_list(_due_within(c.data, 0)),
    ),
    HomeboxSensorDescription(
        key="maintenance_due_week",
        translation_key="maintenance_due_week",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(_due_within(c.data, 7)),
        attrs_fn=lambda c: _maint_list(_due_within(c.data, 7)),
    ),
    HomeboxSensorDescription(
        key="next_maintenance",
        translation_key="next_maintenance",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda c: next(
            (m.scheduled_date for m in _pending(c.data) if m.scheduled_date >= _today()),  # type: ignore[operator]
            None,
        ),
        attrs_fn=lambda c: next(
            (m.as_dict() for m in _pending(c.data) if m.scheduled_date >= _today()),  # type: ignore[operator]
            {},
        ),
    ),
    HomeboxSensorDescription(
        key="warranties_expiring",
        translation_key="warranties_expiring",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(_expiring(c)),
        attrs_fn=lambda c: {
            "days": c.warranty_days,
            "items": [_item_brief(c, i) for i in _expiring(c)[:MAX_LIST_ATTR]],
        },
    ),
    HomeboxSensorDescription(
        key="next_warranty_expiry",
        translation_key="next_warranty_expiry",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda c: min(
            (
                i.warranty_expires
                for i in c.data.items.values()
                if i.warranty_expires and i.warranty_expires >= _today() and not i.archived
            ),
            default=None,
        ),
        attrs_fn=lambda c: next(
            (
                _item_brief(c, i)
                for i in sorted(
                    (
                        i
                        for i in c.data.items.values()
                        if i.warranty_expires and i.warranty_expires >= _today() and not i.archived
                    ),
                    key=lambda i: i.warranty_expires,  # type: ignore[arg-type,return-value]
                )
            ),
            {},
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(HomeboxHubSensor(coordinator, d) for d in HUB_SENSORS)

    if entry.options.get(CONF_LOCATION_SENSORS, True):
        add_dynamic_entities(
            coordinator,
            entry,
            async_add_entities,
            lambda: list(coordinator.data.locations),
            lambda loc_id: [HomeboxLocationSensor(coordinator, loc_id)],
        )
    if entry.options.get(CONF_TAG_SENSORS, False):
        add_dynamic_entities(
            coordinator,
            entry,
            async_add_entities,
            lambda: list(coordinator.data.tags),
            lambda tag_id: [HomeboxTagSensor(coordinator, tag_id)],
        )

    dev_reg = dr.async_get(hass)
    linked: list[SensorEntity] = []
    for device_id, item_id in entry.options.get(CONF_DEVICE_LINKS, {}).items():
        if (device := dev_reg.async_get(device_id)) is None:
            continue
        linked.append(LinkedItemSensor(coordinator, device, item_id))
        linked.append(LinkedWarrantySensor(coordinator, device, item_id))
    async_add_entities(linked)


class HomeboxHubSensor(HomeboxEntity, SensorEntity):
    entity_description: HomeboxSensorDescription

    def __init__(
        self, coordinator: HomeboxCoordinator, description: HomeboxSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description
        if description.monetary:
            self._attr_native_unit_of_measurement = coordinator.currency

    @property
    def native_value(self) -> Any:
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator)


class HomeboxLocationSensor(HomeboxEntity, SensorEntity):
    """Number of items in a location (including sub-locations)."""

    _attr_translation_key = "location_items"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: HomeboxCoordinator, location_id: str) -> None:
        super().__init__(coordinator, f"location_{location_id}")
        self.location_id = location_id
        loc = coordinator.data.locations[location_id]
        self._attr_translation_placeholders = {"location": loc.full_name}

    @property
    def available(self) -> bool:
        return super().available and self.location_id in self.coordinator.data.locations

    @property
    def native_value(self) -> int | None:
        if not self.available:
            return None
        return len(
            [i for i in self.coordinator.data.items_in_location(self.location_id) if not i.archived]
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.available:
            return None
        items = [
            i for i in self.coordinator.data.items_in_location(self.location_id) if not i.archived
        ]
        loc = self.coordinator.data.locations[self.location_id]
        return {
            "location_id": self.location_id,
            "path": loc.full_name,
            "total_quantity": sum(i.quantity for i in items),
            "total_value": round(sum(i.purchase_price for i in items), 2),
            "url": self.coordinator.location_url(self.location_id),
        }


class HomeboxTagSensor(HomeboxEntity, SensorEntity):
    """Number of items with a tag."""

    _attr_translation_key = "tag_items"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: HomeboxCoordinator, tag_id: str) -> None:
        super().__init__(coordinator, f"tag_{tag_id}")
        self.tag_id = tag_id
        self._attr_translation_placeholders = {"tag": coordinator.data.tags[tag_id]}

    def _items(self) -> list[Item]:
        return [
            i
            for i in self.coordinator.data.items.values()
            if self.tag_id in i.tag_ids and not i.archived
        ]

    @property
    def available(self) -> bool:
        return super().available and self.tag_id in self.coordinator.data.tags

    @property
    def native_value(self) -> int | None:
        return len(self._items()) if self.available else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.available:
            return None
        items = self._items()
        return {
            "tag_id": self.tag_id,
            "total_quantity": sum(i.quantity for i in items),
            "total_value": round(sum(i.purchase_price for i in items), 2),
        }


class _LinkedBase(CoordinatorEntity[HomeboxCoordinator], SensorEntity):
    """Sensor shown on a Home Assistant device that is linked to a Homebox item."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: HomeboxCoordinator,
        device: dr.DeviceEntry,
        item_id: str,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self.item_id = item_id
        self.device_entry = device
        self._attr_device_info: DeviceInfo | None = None
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_link_{device.id}_{key}"

    @property
    def item(self) -> Item | None:
        return self.coordinator.data.items.get(self.item_id)

    @property
    def available(self) -> bool:
        return super().available and self.item is not None


class LinkedItemSensor(_LinkedBase):
    _attr_translation_key = "linked_item"

    def __init__(
        self, coordinator: HomeboxCoordinator, device: dr.DeviceEntry, item_id: str
    ) -> None:
        super().__init__(coordinator, device, item_id, "item")

    @property
    def native_value(self) -> str | None:
        return self.item.name if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (item := self.item) is None:
            return None
        attrs = item.as_dict(self.coordinator.item_url(item.id))
        attrs["maintenance"] = [
            m.as_dict()
            for m in self.coordinator.data.maintenance
            if m.item_id == item.id and not m.completed
        ]
        return attrs


class LinkedWarrantySensor(_LinkedBase):
    _attr_translation_key = "linked_warranty"
    _attr_device_class = SensorDeviceClass.DATE

    def __init__(
        self, coordinator: HomeboxCoordinator, device: dr.DeviceEntry, item_id: str
    ) -> None:
        super().__init__(coordinator, device, item_id, "warranty")

    @property
    def native_value(self) -> date | None:
        return self.item.warranty_expires if self.item else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (item := self.item) is None:
            return None
        return {"lifetime_warranty": item.lifetime_warranty}
