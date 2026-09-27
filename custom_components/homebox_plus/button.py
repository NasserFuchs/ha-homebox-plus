"""Buttons for Homebox Plus."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import HomeboxEntity, HomeboxItemEntity, add_dynamic_entities
from .models import Item

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([RefreshButton(coordinator)])
    add_dynamic_entities(
        coordinator,
        entry,
        async_add_entities,
        lambda: list(coordinator.data.tracked),
        lambda item_id: [
            UseOneButton(coordinator, coordinator.data.items[item_id]),
            AddOneButton(coordinator, coordinator.data.items[item_id]),
            RestockButton(coordinator, coordinator.data.items[item_id]),
        ],
    )


class RefreshButton(HomeboxEntity, ButtonEntity):
    _attr_translation_key = "refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "refresh")

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


class UseOneButton(HomeboxItemEntity, ButtonEntity):
    _attr_translation_key = "use_one"

    def __init__(self, coordinator: HomeboxCoordinator, item: Item) -> None:
        super().__init__(coordinator, item, "use_one")

    async def async_press(self) -> None:
        if (item := self.item) is not None:
            await self.coordinator.async_adjust_quantity(item, -1)


class AddOneButton(HomeboxItemEntity, ButtonEntity):
    _attr_translation_key = "add_one"

    def __init__(self, coordinator: HomeboxCoordinator, item: Item) -> None:
        super().__init__(coordinator, item, "add_one")

    async def async_press(self) -> None:
        if (item := self.item) is not None:
            await self.coordinator.async_adjust_quantity(item, 1)


class RestockButton(HomeboxItemEntity, ButtonEntity):
    _attr_translation_key = "restock"

    def __init__(self, coordinator: HomeboxCoordinator, item: Item) -> None:
        super().__init__(coordinator, item, "restock")

    async def async_press(self) -> None:
        if (item := self.item) is not None:
            await self.coordinator.async_set_quantity(item, self.coordinator.restock_quantity(item))
