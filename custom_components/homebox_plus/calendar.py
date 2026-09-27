"""Calendars for Homebox Plus: maintenance schedule and warranty expiries."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import HomeboxEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeboxConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([MaintenanceCalendar(coordinator), WarrantyCalendar(coordinator)])


class _HomeboxCalendar(HomeboxEntity, CalendarEntity):
    def _events(self) -> list[CalendarEvent]:
        raise NotImplementedError

    @property
    def event(self) -> CalendarEvent | None:
        today = dt_util.now().date()
        upcoming = [e for e in self._events() if e.end > today]  # type: ignore[operator]
        return min(upcoming, key=lambda e: e.start, default=None)  # type: ignore[arg-type,return-value]

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        start, end = start_date.date(), end_date.date()
        return [
            e
            for e in self._events()
            if e.start <= end and e.end > start  # type: ignore[operator]
        ]


class MaintenanceCalendar(_HomeboxCalendar):
    _attr_translation_key = "maintenance"

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "calendar_maintenance")

    def _events(self) -> list[CalendarEvent]:
        events = []
        for m in self.coordinator.data.maintenance:
            day: date | None = m.completed_date or m.scheduled_date
            if day is None:
                continue
            summary = f"{m.item_name}: {m.name}" if m.item_name else m.name
            if m.completed:
                summary = f"✓ {summary}"
            events.append(
                CalendarEvent(
                    start=day,
                    end=day + timedelta(days=1),
                    summary=summary,
                    description=m.description or None,
                    uid=m.id,
                    location=self.coordinator.item_url(m.item_id) if m.item_id else None,
                )
            )
        return events


class WarrantyCalendar(_HomeboxCalendar):
    _attr_translation_key = "warranty"

    def __init__(self, coordinator: HomeboxCoordinator) -> None:
        super().__init__(coordinator, "calendar_warranty")

    def _events(self) -> list[CalendarEvent]:
        return [
            CalendarEvent(
                start=item.warranty_expires,
                end=item.warranty_expires + timedelta(days=1),
                summary=f"Warranty expires: {item.name}",
                description=item.location_name,
                uid=f"warranty_{item.id}",
                location=self.coordinator.item_url(item.id),
            )
            for item in self.coordinator.data.items.values()
            if item.warranty_expires and not item.archived and not item.lifetime_warranty
        ]
