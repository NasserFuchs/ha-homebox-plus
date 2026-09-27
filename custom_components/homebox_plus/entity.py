"""Base entities for Homebox Plus."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .models import Item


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


def add_dynamic_entities(
    coordinator: HomeboxCoordinator,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    keys: Callable[[], Iterable[str]],
    factory: Callable[[str], list[Entity]],
) -> None:
    """Add entities for keys now and whenever new keys appear after a refresh."""
    known: set[str] = set()

    @callback
    def _check() -> None:
        new = [k for k in keys() if k not in known]
        if not new:
            return
        known.update(new)
        entities: list[Entity] = []
        for key in new:
            entities.extend(factory(key))
        async_add_entities(entities)

    _check()
    entry.async_on_unload(coordinator.async_add_listener(_check))
