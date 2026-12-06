"""Custom field entities on stock-tracked Homebox item devices."""

from __future__ import annotations

import copy
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.homebox_plus.const import DOMAIN

from .conftest import AA_ID, API, JSON, load, register_homebox


def _entity(hass: HomeAssistant, platform: str, unique_suffix: str) -> er.RegistryEntry:
    ent_reg = er.async_get(hass)
    for entry in ent_reg.entities.values():
        if (
            entry.platform == DOMAIN
            and entry.domain == platform
            and entry.unique_id.endswith(unique_suffix)
        ):
            return entry
    raise AssertionError(f"no {platform} entity ending in {unique_suffix}")


def _find_entity(hass: HomeAssistant, platform: str, unique_suffix: str) -> er.RegistryEntry | None:
    ent_reg = er.async_get(hass)
    for entry in ent_reg.entities.values():
        if (
            entry.platform == DOMAIN
            and entry.domain == platform
            and entry.unique_id.endswith(unique_suffix)
        ):
            return entry
    return None


async def test_custom_fields_exposed_on_tracked_item_device(
    hass: HomeAssistant, setup_integration
) -> None:
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{setup_integration.entry_id}_{AA_ID}"), setup_integration.entry_id
    )
    assert device is not None

    min_qty = _entity(hass, "number", f"{AA_ID}_field_min quantity")
    assert min_qty.device_id == device.id
    min_state = hass.states.get(min_qty.entity_id)
    assert min_state is not None
    assert min_state.state == "4.0"
    assert min_state.name == "AA Batteries Min Quantity"
    assert min_state.attributes["field_name"] == "Min Quantity"
    assert min_state.attributes["field_type"] == "number"

    ha_tag = _entity(hass, "text", f"{AA_ID}_field_ha tag")
    assert ha_tag.device_id == device.id
    tag_state = hass.states.get(ha_tag.entity_id)
    assert tag_state is not None
    assert tag_state.state == "abc-123"
    assert tag_state.name == "AA Batteries HA Tag"
    assert tag_state.attributes["field_name"] == "HA Tag"
    assert tag_state.attributes["field_type"] == "text"


async def test_edit_number_custom_field_updates_homebox_and_low_stock(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    updated_raw = load("item_aa.json")
    updated_raw["fields"][0]["numberValue"] = 1
    mock_homebox.put(f"{API}/entities/{AA_ID}", json=updated_raw, headers=JSON)

    min_qty = _entity(hass, "number", f"{AA_ID}_field_min quantity")
    low_stock = _entity(hass, "binary_sensor", f"{AA_ID}_low_stock")
    assert hass.states.get(low_stock.entity_id).state == "on"

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": min_qty.entity_id, "value": 1},
        blocking=True,
    )
    await hass.async_block_till_done()

    put = next(c for c in mock_homebox.mock_calls if c[0] == "PUT")
    fields_by_name = {f["name"]: f for f in put[2]["fields"]}
    assert fields_by_name["Min Quantity"]["numberValue"] == 1
    assert isinstance(fields_by_name["Min Quantity"]["numberValue"], int)
    assert fields_by_name["Min Quantity"]["id"] == "0e9b101e-892a-4c52-aec7-619da8be976c"
    assert fields_by_name["HA Tag"]["textValue"] == "abc-123"
    assert put[2]["warrantyExpires"] == updated_raw["warrantyExpires"]

    assert hass.states.get(min_qty.entity_id).state == "1.0"
    assert hass.states.get(low_stock.entity_id).state == "off"


async def test_edit_text_custom_field_and_clear(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    server_item = load("item_aa.json")

    async def handle_put(method: str, url: Any, data: dict[str, Any]) -> AiohttpClientMockResponse:
        server_item["fields"] = data["fields"]
        return AiohttpClientMockResponse(method, url, json=copy.deepcopy(server_item), headers=JSON)

    mock_homebox.put(f"{API}/entities/{AA_ID}", side_effect=handle_put)

    ha_tag = _entity(hass, "text", f"{AA_ID}_field_ha tag")
    await hass.services.async_call(
        "text",
        "set_value",
        {"entity_id": ha_tag.entity_id, "value": "nfc-999"},
        blocking=True,
    )
    await hass.async_block_till_done()

    puts = [c for c in mock_homebox.mock_calls if c[0] == "PUT"]
    fields_by_name = {f["name"]: f for f in puts[-1][2]["fields"]}
    assert fields_by_name["HA Tag"]["textValue"] == "nfc-999"
    assert fields_by_name["Min Quantity"]["numberValue"] == 4
    assert hass.states.get(ha_tag.entity_id).state == "nfc-999"

    # Clearing a text custom field to an empty string works too.
    await hass.services.async_call(
        "text",
        "set_value",
        {"entity_id": ha_tag.entity_id, "value": ""},
        blocking=True,
    )
    await hass.async_block_till_done()
    puts = [c for c in mock_homebox.mock_calls if c[0] == "PUT"]
    fields_by_name = {f["name"]: f for f in puts[-1][2]["fields"]}
    assert fields_by_name["HA Tag"]["textValue"] == ""
    assert hass.states.get(ha_tag.entity_id).state == ""


async def test_boolean_and_time_custom_fields_exposed_and_editable(
    hass: HomeAssistant, aioclient_mock, config_entry
) -> None:
    item_raw = load("item_aa.json")
    item_raw["fields"].extend(
        [
            {
                "id": "bool-1",
                "type": "boolean",
                "name": "Opened",
                "textValue": "",
                "numberValue": 0,
                "booleanValue": False,
            },
            {
                "id": "time-1",
                "type": "time",
                "name": "Best Before",
                "textValue": "",
                "numberValue": 0,
                "booleanValue": False,
                "timeValue": "2027-01-01",
            },
        ]
    )

    async def handle_get(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        return AiohttpClientMockResponse(method, url, json=copy.deepcopy(item_raw), headers=JSON)

    async def handle_put(method: str, url: Any, data: dict[str, Any]) -> AiohttpClientMockResponse:
        item_raw["fields"] = data["fields"]
        return AiohttpClientMockResponse(method, url, json=copy.deepcopy(item_raw), headers=JSON)

    # Register detail endpoint BEFORE generic register_homebox so it takes precedence
    aioclient_mock.get(f"{API}/entities/{AA_ID}", side_effect=handle_get)
    aioclient_mock.put(f"{API}/entities/{AA_ID}", side_effect=handle_put)
    register_homebox(aioclient_mock)

    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    opened = _entity(hass, "switch", f"{AA_ID}_field_opened")
    assert hass.states.get(opened.entity_id).state == "off"

    best_before = _entity(hass, "text", f"{AA_ID}_field_best before")
    assert hass.states.get(best_before.entity_id).state == "2027-01-01"

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": opened.entity_id}, blocking=True
    )
    await hass.async_block_till_done()

    puts = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]
    fields_by_name = {f["name"]: f for f in puts[-1][2]["fields"]}
    assert fields_by_name["Opened"]["booleanValue"] is True
    assert hass.states.get(opened.entity_id).state == "on"

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": opened.entity_id}, blocking=True
    )
    await hass.async_block_till_done()
    puts = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]
    fields_by_name = {f["name"]: f for f in puts[-1][2]["fields"]}
    assert fields_by_name["Opened"]["booleanValue"] is False
    assert hass.states.get(opened.entity_id).state == "off"

    await hass.services.async_call(
        "text",
        "set_value",
        {"entity_id": best_before.entity_id, "value": "2027-06-01"},
        blocking=True,
    )
    await hass.async_block_till_done()
    puts = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]
    fields_by_name = {f["name"]: f for f in puts[-1][2]["fields"]}
    assert fields_by_name["Best Before"]["timeValue"] == "2027-06-01"
    assert hass.states.get(best_before.entity_id).state == "2027-06-01"


async def test_custom_fields_dynamic_add_remove_type_change_and_readd(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    coordinator = setup_integration.runtime_data
    item_raw = load("item_aa.json")

    async def refresh_with(raw: dict[str, Any]) -> None:
        mock_homebox.clear_requests()
        mock_homebox.get(f"{API}/entities/{AA_ID}", json=raw, headers=JSON)
        register_homebox(mock_homebox)
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    # 1. Add a new boolean custom field
    with_bool = copy.deepcopy(item_raw)
    with_bool["fields"].append(
        {
            "id": "bool-new",
            "type": "boolean",
            "name": "Rechargeable",
            "textValue": "",
            "numberValue": 0,
            "booleanValue": True,
        }
    )
    await refresh_with(with_bool)
    rechg = _entity(hass, "switch", f"{AA_ID}_field_rechargeable")
    assert hass.states.get(rechg.entity_id).state == "on"

    # 2. Delete HA Tag and change Min Quantity from number -> text
    mutated = copy.deepcopy(with_bool)
    mutated["fields"] = [
        {
            "id": "0e9b101e-892a-4c52-aec7-619da8be976c",
            "type": "text",
            "name": "Min Quantity",
            "textValue": "four",
            "numberValue": 0,
            "booleanValue": False,
        },
        with_bool["fields"][2],
    ]
    await refresh_with(mutated)
    assert _find_entity(hass, "text", f"{AA_ID}_field_ha tag") is None
    assert _find_entity(hass, "number", f"{AA_ID}_field_min quantity") is None
    min_text = _entity(hass, "text", f"{AA_ID}_field_min quantity")
    assert hass.states.get(min_text.entity_id).state == "four"

    # 3. Re-add HA Tag later in the same session
    await refresh_with(item_raw)
    ha_tag = _entity(hass, "text", f"{AA_ID}_field_ha tag")
    assert hass.states.get(ha_tag.entity_id).state == "abc-123"
    assert _find_entity(hass, "switch", f"{AA_ID}_field_rechargeable") is None


async def test_quantity_update_without_fields_preserves_custom_field_entities(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    patch_resp = load("item_aa.json")
    patch_resp["quantity"] = 5
    patch_resp.pop("fields", None)
    mock_homebox.patch(f"{API}/entities/{AA_ID}", json=patch_resp, headers=JSON)

    qty = _entity(hass, "number", f"{AA_ID}_quantity")
    min_qty = _entity(hass, "number", f"{AA_ID}_field_min quantity")
    ha_tag = _entity(hass, "text", f"{AA_ID}_field_ha tag")

    await hass.services.async_call(
        "number", "set_value", {"entity_id": qty.entity_id, "value": 5}, blocking=True
    )
    await hass.async_block_till_done()

    assert hass.states.get(qty.entity_id).state == "5.0"
    assert hass.states.get(min_qty.entity_id).state == "4.0"
    assert hass.states.get(ha_tag.entity_id).state == "abc-123"


async def test_edit_deleted_custom_field_raises_error(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    empty_fields = load("item_aa.json")
    empty_fields["fields"] = []
    mock_homebox.clear_requests()
    mock_homebox.get(f"{API}/entities/{AA_ID}", json=empty_fields, headers=JSON)
    register_homebox(mock_homebox)

    ha_tag = _entity(hass, "text", f"{AA_ID}_field_ha tag")
    with pytest.raises(HomeAssistantError, match="no longer exists"):
        await hass.services.async_call(
            "text",
            "set_value",
            {"entity_id": ha_tag.entity_id, "value": "new"},
            blocking=True,
        )
