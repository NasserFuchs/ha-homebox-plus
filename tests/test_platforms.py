"""To-do lists and calendars."""

from __future__ import annotations

from datetime import date

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.homebox_plus.const import DOMAIN

from .conftest import AA_ID, API, DRILL_ID, JSON, load


def _eid(hass: HomeAssistant, domain: str, suffix: str) -> str:
    for e in er.async_get(hass).entities.values():
        if e.platform == DOMAIN and e.domain == domain and e.unique_id.endswith(suffix):
            return e.entity_id
    raise AssertionError(suffix)


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    result = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return result[entity_id]["items"]


async def test_shopping_list(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    entity_id = _eid(hass, "todo", "todo_shopping")
    items = await _items(hass, entity_id)
    assert [i["summary"] for i in items] == ["AA Batteries"]
    assert "restock to 4" in items[0]["description"]

    raw = load("item_aa.json")
    raw["quantity"] = 4
    mock_homebox.patch(f"{API}/entities/{AA_ID}", json=raw, headers=JSON)
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": entity_id, "item": "AA Batteries", "status": "completed"},
        blocking=True,
    )
    assert mock_homebox.mock_calls[-1][2] == {"id": AA_ID, "quantity": 4.0}
    assert await _items(hass, entity_id) == []


async def test_maintenance_todo(
    hass: HomeAssistant, setup_integration, mock_homebox, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-09-27 12:00:00")
    entity_id = _eid(hass, "todo", "todo_maintenance")
    items = await _items(hass, entity_id)
    summaries = {i["summary"]: i for i in items}
    assert summaries["Cordless Drill: Oil chuck"]["due"] == "2026-10-03"
    assert summaries["AA Batteries: Check"]["status"] == "needs_action"

    mock_homebox.post(f"{API}/entities/{DRILL_ID}/maintenance", json={"id": "new"}, headers=JSON)
    await hass.services.async_call(
        "todo",
        "add_item",
        {
            "entity_id": entity_id,
            "item": "Cordless Drill: Replace battery",
            "due_date": "2026-11-01",
        },
        blocking=True,
    )
    body = (
        mock_homebox.mock_calls[-11][2]
        if False
        else next(c[2] for c in mock_homebox.mock_calls if c[0] == "POST")
    )
    assert body == {
        "name": "Replace battery",
        "description": "",
        "scheduledDate": "2026-11-01",
        "completedDate": "",
    }

    entry_id = summaries["AA Batteries: Check"]["uid"]
    mock_homebox.put(f"{API}/maintenance/{entry_id}", json={}, headers=JSON)
    await hass.services.async_call(
        "todo",
        "update_item",
        {"entity_id": entity_id, "item": entry_id, "status": "completed"},
        blocking=True,
    )
    put = next(c for c in mock_homebox.mock_calls if c[0] == "PUT")
    assert put[2]["completedDate"] == "2026-09-27"
    assert put[2]["name"] == "Check"


async def test_calendars(hass: HomeAssistant, setup_integration, freezer) -> None:
    freezer.move_to("2026-09-27 12:00:00")
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    warranty = hass.states.get(_eid(hass, "calendar", "calendar_warranty"))
    assert warranty.attributes["message"] == "Warranty expires: AA Batteries"
    assert warranty.attributes["start_time"].startswith("2026-10-15")
    maint = hass.states.get(_eid(hass, "calendar", "calendar_maintenance"))
    assert maint.attributes["message"] == "Cordless Drill: Oil chuck"

    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": _eid(hass, "calendar", "calendar_maintenance"),
            "start_date_time": "2026-09-01 00:00:00",
            "end_date_time": "2026-10-31 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    events = next(iter(result.values()))["events"]
    assert {e["summary"] for e in events} >= {
        "✓ Cordless Drill: Done thing",
        "Cordless Drill: Oil chuck",
    }
    assert date.fromisoformat(events[0]["start"]) <= date.fromisoformat(events[-1]["start"])
