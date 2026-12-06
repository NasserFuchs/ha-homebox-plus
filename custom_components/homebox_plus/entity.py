"""Base entities for Homebox Plus."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .models import CustomField, Item, custom_field_kind


def hub_device_info(coordinator: HomeboxCoordinator) -> DeviceInfo:
    entry = coordinator.config_entry
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title or NAME,
        manufacturer="Homebox",
        model="Inventory",
        sw_version=coordinator.server_version,
        configuration_url=coordinator.client.url,
        entry_type=dr.DeviceEntryType.SERVICE,
    )


def item_device_identifier(coordinator: HomeboxCoordinator, item_id: str) -> tuple[str, str]:
    return (DOMAIN, f"{coordinator.config_entry.entry_id}_{item_id}")


_KIND_TO_PLATFORM: dict[str, Platform] = {
    "number": Platform.NUMBER,
    "boolean": Platform.SWITCH,
    "text": Platform.TEXT,
}


def custom_field_platform(field_type: str) -> Platform:
    """Return the Home Assistant platform handling a Homebox custom field type."""
    return _KIND_TO_PLATFORM[custom_field_kind(field_type)]


def custom_field_key(field_name: str) -> str:
    """Per-item unique key suffix for a custom field entity."""
    return f"field_{field_name.casefold()}"


def custom_field_unique_id(entry_id: str, item_id: str, field_name: str) -> str:
    """Unique ID for a tracked item's custom field entity."""
    return f"{entry_id}_{item_id}_{custom_field_key(field_name)}"


def find_custom_field(item: Item, field_key: str, platform: Platform) -> CustomField | None:
    """Find a custom field on an item matching a folded name and platform."""
    for cf in item.custom_fields:
        if cf.name.casefold() == field_key and custom_field_platform(cf.type) == platform:
            return cf
    return None


def tracked_custom_field_keys(
    coordinator: HomeboxCoordinator, platform: Platform
) -> list[tuple[str, str]]:
    """Return deduplicated (item_id, folded_field_name) keys for tracked items."""
    keys: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item_id in coordinator.data.tracked:
        item = coordinator.data.items.get(item_id)
        if item is None:
            continue
        for cf in item.custom_fields:
            if custom_field_platform(cf.type) != platform:
                continue
            key = (item_id, cf.name.casefold())
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return keys


class HomeboxEntity(CoordinatorEntity[HomeboxCoordinator]):
    """Entity attached to the Homebox hub device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HomeboxCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = hub_device_info(coordinator)


class HomeboxItemEntity(CoordinatorEntity[HomeboxCoordinator]):
    """Entity attached to a per-item device (stock-tracked items)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HomeboxCoordinator, item: Item, key: str) -> None:
        super().__init__(coordinator)
        self.item_id = item.id
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{item.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={item_device_identifier(coordinator, item.id)},
            via_device_id=coordinator.hub_device_id,
            name=item.name,
            manufacturer=item.manufacturer or "Homebox",
            model=item.model_number or "Tracked item",
            serial_number=item.asset_id,
            suggested_area=item.location_name,
            configuration_url=coordinator.item_url(item.id),
        )

    @property
    def item(self) -> Item | None:
        return self.coordinator.data.items.get(self.item_id)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.item_id in self.coordinator.data.tracked
            and self.item is not None
        )


class HomeboxCustomFieldEntity(HomeboxItemEntity):
    """Editable entity representing a custom field on a stock-tracked item."""

    _attr_translation_key = "custom_field"

    def __init__(
        self,
        coordinator: HomeboxCoordinator,
        item: Item,
        custom_field: CustomField,
    ) -> None:
        super().__init__(coordinator, item, custom_field_key(custom_field.name))
        self.field_key = custom_field.name.casefold()
        self._platform = custom_field_platform(custom_field.type)
        self._attr_name = custom_field.name

    @property
    def custom_field(self) -> CustomField | None:
        if (item := self.item) is None:
            return None
        return find_custom_field(item, self.field_key, self._platform)

    @property
    def available(self) -> bool:
        return super().available and self.custom_field is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if (cf := self.custom_field) is None or (item := self.item) is None:
            return None
        attrs: dict[str, Any] = {
            "item_id": item.id,
            "field_name": cf.name,
            "field_type": cf.type,
        }
        if cf.id:
            attrs["field_id"] = cf.id
        return attrs


def add_dynamic_entities[K](
    coordinator: HomeboxCoordinator,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    keys: Callable[[], Iterable[K]],
    factory: Callable[[K], list[Entity]],
    *,
    prune: bool = False,
) -> None:
    """Add entities for keys now and whenever new keys appear after a refresh."""
    known: set[K] = set()

    @callback
    def _check() -> None:
        if coordinator.data is None:
            return
        current = list(keys())
        if prune and coordinator.last_update_success:
            known.intersection_update(current)
        new: list[K] = []
        for k in current:
            if k not in known:
                known.add(k)
                new.append(k)
        if not new:
            return
        entities: list[Entity] = []
        for key in new:
            entities.extend(factory(key))
        if entities:
            async_add_entities(entities)

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))


def add_custom_field_entities(
    coordinator: HomeboxCoordinator,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
    entity_cls: type[HomeboxCustomFieldEntity],
) -> None:
    """Dynamically add custom-field entities for tracked items on a platform."""

    def _factory(key: tuple[str, str]) -> list[Entity]:
        item_id, field_key = key
        item = coordinator.data.items.get(item_id)
        if item is None:
            return []
        cf = find_custom_field(item, field_key, platform)
        if cf is None:
            return []
        return [entity_cls(coordinator, item, cf)]

    add_dynamic_entities(
        coordinator,
        entry,
        async_add_entities,
        lambda: tracked_custom_field_keys(coordinator, platform),
        _factory,
        prune=True,
    )
