"""Services and LLM tools."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, llm
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.homebox_plus.const import DOMAIN

from .conftest import AA_ID, API, DRILL_ID, JSON, load


async def call(hass: HomeAssistant, service: str, data: dict, response: bool = True):
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=response
    )


async def test_search(hass: HomeAssistant, setup_integration) -> None:
    result = await call(hass, "search", {"query": "battery"})
    assert result["count"] == 1
    item = result["items"][0]
    assert item["name"] == "AA Batteries"
    assert item["location"] == "Kitchen"
    assert item["url"].endswith(f"/item/{AA_ID}")

    result = await call(hass, "search", {"location": "Garage"})
    assert {i["name"] for i in result["items"]} == {
        "Cordless Drill",
        "Red Toolbox",
        "Wood Screws",
        "Paint Brush",
    }
    screws = next(i for i in result["items"] if i["name"] == "Wood Screws")
    assert screws["container"] == "Red Toolbox"

    result = await call(hass, "search", {"tag": "consumable"})
    assert [i["name"] for i in result["items"]] == ["AA Batteries"]


async def test_resolve_by_asset_and_ambiguity(hass: HomeAssistant, setup_integration) -> None:
    coordinator = setup_integration.runtime_data
    assert (await coordinator.async_resolve_item("000-003")).id == AA_ID
    assert (await coordinator.async_resolve_item("drill")).id == DRILL_ID
    with pytest.raises(HomeAssistantError, match="No Homebox item"):
        await coordinator.async_resolve_item("unicorn")


async def test_adjust_quantity_untracked(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    raw = load("item_aa.json")
    raw.update(id=DRILL_ID, name="Cordless Drill", quantity=2, fields=[])
    mock_homebox.patch(f"{API}/entities/{DRILL_ID}", json=raw, headers=JSON)
    result = await call(hass, "adjust_quantity", {"item": "Cordless Drill", "amount": 1})
    assert result == {"item": "Cordless Drill", "id": DRILL_ID, "quantity": 2.0}


async def test_add_maintenance(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    mock_homebox.post(f"{API}/entities/{DRILL_ID}/maintenance", json={"id": "m1"}, headers=JSON)
    result = await call(
        hass,
        "add_maintenance",
        {"item": "000-004", "name": "Clean", "scheduled_date": "2026-12-01", "cost": 5},
    )
    assert result == {"id": "m1", "item": "Cordless Drill"}
    body = next(c[2] for c in mock_homebox.mock_calls if c[0] == "POST")
    assert body["scheduledDate"] == "2026-12-01"
    assert body["cost"] == "5"


async def test_create_item_creates_missing_tags(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    mock_homebox.post(f"{API}/tags", json={"id": "tag-new", "name": "Paint"}, headers=JSON)
    mock_homebox.post(
        f"{API}/entities", json={"id": "new-item", "assetId": "000-009"}, headers=JSON
    )
    result = await call(
        hass,
        "create_item",
        {
            "name": "Roller",
            "location": "Garage / Shelf A",
            "quantity": 2,
            "tags": ["Paint", "Consumable"],
        },
    )
    assert result["asset_id"] == "000-009"
    body = [c[2] for c in mock_homebox.mock_calls if c[0] == "POST"][-1]
    assert body["parentId"] == "dae21ccc-6881-43c4-839a-bc2d7f2c94e8"
    assert body["tagIds"][0] == "tag-new"
    assert len(body["tagIds"]) == 2


async def test_link_device_writes_backlink(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    await hass.config.async_update(external_url="https://ha.example.com")
    other = MockConfigEntry(domain="demo")
    other.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("demo", "drill")}, name="Drill charger"
    )
    drill_raw = load("item_aa.json")
    drill_raw.update(id=DRILL_ID, name="Cordless Drill", fields=[])
    mock_homebox.get(f"{API}/entities/{DRILL_ID}", json=drill_raw, headers=JSON)
    mock_homebox.put(f"{API}/entities/{DRILL_ID}", json=drill_raw, headers=JSON)

    await call(hass, "link_device", {"device_id": device.id, "item": "Cordless Drill"})
    await hass.async_block_till_done()

    put = next(c for c in mock_homebox.mock_calls if c[0] == "PUT")
    assert put[2]["fields"] == [
        {
            "name": "Home Assistant",
            "type": "text",
            "textValue": f"https://ha.example.com/config/devices/device/{device.id}",
        }
    ]
    # preserved fields from the original item
    assert put[2]["warrantyExpires"] == drill_raw["warrantyExpires"]
    assert setup_integration.options["device_links"] == {device.id: DRILL_ID}
    state = next(
        s for s in hass.states.async_all("sensor") if s.name == "Drill charger Homebox item"
    )
    assert state.state == "Cordless Drill"


async def test_ambiguous_location_rejected(hass: HomeAssistant, setup_integration) -> None:
    with pytest.raises(HomeAssistantError, match="Several Homebox locations"):
        await call(hass, "move_item", {"item": "drill", "location": "garage"})


async def test_sync_areas(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    from homeassistant.helpers import area_registry as ar

    area_reg = ar.async_get(hass)
    area_reg.async_create("Workshop")
    if area_reg.async_get_area_by_name("Kitchen") is None:
        area_reg.async_create("Kitchen")
    mock_homebox.post(f"{API}/entities", json={"id": "loc-new"}, headers=JSON)
    result = await call(hass, "sync_areas", {})
    assert result["created_locations"] == ["Workshop"]
    body = [c[2] for c in mock_homebox.mock_calls if c[0] == "POST"][-1]
    assert body["name"] == "Workshop"
    assert body["entityTypeId"] == "53e6cd32-94d6-44d5-92ad-b2b9d73d061d"


async def test_llm_tools(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    from custom_components.homebox_plus import llm as hb_llm

    tools = hb_llm.async_get_tools(
        hass,
        llm.LLMContext(
            platform="test", context=None, language="en", assistant="conversation", device_id=None
        ),
        llm.LLM_API_ASSIST,
    )
    names = {t.name for t in tools.tools}
    assert names == {
        "homebox_search_inventory",
        "homebox_update_quantity",
        "homebox_low_stock",
        "homebox_upcoming",
    }
    search = next(t for t in tools.tools if t.name == "homebox_search_inventory")
    result = await search.async_call(
        hass, llm.ToolInput("homebox_search_inventory", {"query": "screws"}), None
    )
    assert result["items"][0]["container"] == "Red Toolbox"
    assert result["items"][0]["location"] == "Garage"

    low = next(t for t in tools.tools if t.name == "homebox_low_stock")
    result = await low.async_call(hass, llm.ToolInput("homebox_low_stock", {}), None)
    assert result["items"][0]["name"] == "AA Batteries"


async def test_intents(hass: HomeAssistant, setup_integration) -> None:
    from homeassistant.helpers import intent
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "intent", {})
    await hass.async_block_till_done()

    response = await intent.async_handle(
        hass, "test", "HomeboxFindItem", {"item": {"value": "wood screws"}}
    )
    assert response.speech["plain"]["speech"] == (
        "Wood Screws are in the Red Toolbox in the Garage."
    )
    response = await intent.async_handle(hass, "test", "HomeboxLowStock", {})
    assert response.speech["plain"]["speech"] == "You're low on AA Batteries."


async def test_llm_platform_is_discovered(hass: HomeAssistant, setup_integration) -> None:
    from homeassistant.components.llm import async_get_tools
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "llm", {})
    await hass.async_block_till_done()
    ctx = llm.LLMContext(
        platform="test", context=None, language="en", assistant="conversation", device_id=None
    )
    result = await async_get_tools(hass, ctx, llm.LLM_API_ASSIST)
    assert "homebox_search_inventory" in {t.name for t in result.tools}
    assert "Homebox" in result.prompt
