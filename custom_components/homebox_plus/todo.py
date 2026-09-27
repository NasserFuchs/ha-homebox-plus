"""To-do lists for Homebox Plus: low-stock shopping list and maintenance tasks."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from homeassistant.components.todo import (
    TodoItem,
    TodoItemStatus,
    TodoListEntity,
    TodoListEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .api import HomeboxError
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import HomeboxEntity
from .models import MaintenanceEntry

PARALLEL_UPDATES = 1
COMPLETED_HISTORY = timedelta(days=30)


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([ShoppingTodoList(coordinator), MaintenanceTodoList(coordinator)])


class ShoppingTodoList(HomeboxEntity, TodoListEntity):
    """Tracked items below their minimum quantity. Completing one restocks it."""

    _attr_translation_key = "shopping"
    _attr_supported_features = TodoListEntityFeature.UPDATE_TODO_ITEM

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "todo_shopping")

    @property
    def todo_items(self) -> list[TodoItem]:
        items = []
        for item in self.coordinator.low_stock_items():
            want = self.coordinator.restock_quantity(item)
            description = f"Have {_fmt(item.quantity)}, restock to {_fmt(want)}"
            if item.location_name:
                description += f" ({item.location_name})"
            items.append(
                TodoItem(
                    uid=item.id,
                    summary=item.name,
                    description=description,
                    status=TodoItemStatus.NEEDS_ACTION,
                )
            )
        return items

    async def async_update_todo_item(self, item: TodoItem) -> None:
        if item.status != TodoItemStatus.COMPLETED or not item.uid:
            return
        if (hb_item := self.coordinator.data.items.get(item.uid)) is None:
            raise HomeAssistantError("Item no longer exists in Homebox")
        await self.coordinator.async_set_quantity(
            hb_item, self.coordinator.restock_quantity(hb_item)
        )


class MaintenanceTodoList(HomeboxEntity, TodoListEntity):
    """Scheduled Homebox maintenance as a to-do list."""

    _attr_translation_key = "maintenance"
    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "todo_maintenance")

    @property
    def todo_items(self) -> list[TodoItem]:
        cutoff = dt_util.now().date() - COMPLETED_HISTORY
        entries = [
            m
            for m in self.coordinator.data.maintenance
            if not m.completed or (m.completed_date and m.completed_date >= cutoff)
        ]
        entries.sort(key=lambda m: (m.completed, m.scheduled_date or date.max, m.item_name))
        return [
            TodoItem(
                uid=m.id,
                summary=f"{m.item_name}: {m.name}" if m.item_name else m.name,
                due=m.scheduled_date,
                description=m.description or None,
                status=TodoItemStatus.COMPLETED if m.completed else TodoItemStatus.NEEDS_ACTION,
            )
            for m in entries
        ]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        summary = item.summary or ""
        if ":" not in summary:
            raise HomeAssistantError(
                "Use the format '<Homebox item>: <task>', e.g. 'Furnace: replace filter'"
            )
        item_ref, task = (part.strip() for part in summary.split(":", 1))
        hb_item = await self.coordinator.async_resolve_item(item_ref)
        entry = MaintenanceEntry(
            id="",
            item_id=hb_item.id,
            item_name=hb_item.name,
            name=task,
            description=item.description or "",
            scheduled_date=_as_date(item.due) or dt_util.now().date(),
            completed_date=dt_util.now().date()
            if item.status == TodoItemStatus.COMPLETED
            else None,
            cost=None,
        )
        try:
            await self.coordinator.client.create_maintenance(hb_item.id, entry.to_api())
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not create maintenance: {err}") from err
        await self.coordinator.async_refresh()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        current = self.coordinator.get_maintenance(item.uid or "")
        name = item.summary or current.name
        prefix = f"{current.item_name}:"
        if current.item_name and name.startswith(prefix):
            name = name[len(prefix) :].strip()
        completed = current.completed_date
        if item.status == TodoItemStatus.COMPLETED and not completed:
            completed = dt_util.now().date()
        elif item.status == TodoItemStatus.NEEDS_ACTION:
            completed = None
        updated = replace(
            current,
            name=name,
            description=item.description or "",
            scheduled_date=_as_date(item.due) or current.scheduled_date,
            completed_date=completed,
        )
        try:
            await self.coordinator.client.update_maintenance(current.id, updated.to_api())
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not update maintenance: {err}") from err
        await self.coordinator.async_refresh()

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        try:
            for uid in uids:
                await self.coordinator.client.delete_maintenance(uid)
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not delete maintenance: {err}") from err
        await self.coordinator.async_refresh()


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    if hasattr(value, "date") and callable(value.date):
        return value.date()  # datetime
    return value  # type: ignore[return-value]
