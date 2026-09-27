"""Setup, entities and events."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.homebox_plus.const import (
    DOMAIN,
    EVENT_LOW_STOCK,
    EVENT_TAG_CONSUMED,
)

from .conftest import AA_ID, API, GARAGE_ID, JSON, load


def _entity(hass: HomeAssistant, platform: str, unique_suffix: str) -> str:
    ent_reg = er.async_get(hass)
    for entry in ent_reg.entities.values():
        if (
            entry.platform == DOMAIN
            and entry.domain == platform
            and entry.unique_id.endswith(unique_suffix)
        ):
            return entry.entity_id
    raise AssertionError(f"no {platform} entity ending in {unique_suffix}")


async def test_setup_and_unload(hass: HomeAssistant, setup_integration) -> None:
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_hub_sensors(hass: HomeAssistant, setup_integration) -> None:
    assert hass.states.get(_entity(hass, "sensor", "_total_items")).state == "5"
    value = hass.states.get(_entity(hass, "sensor", "_total_value"))
    assert value.attributes["unit_of_measurement"] == "USD"
    low = hass.states.get(_entity(hass, "sensor", "_low_stock"))
    assert low.state == "1"
    assert low.attributes["items"][0]["name"] == "AA Batteries"
    assert low.attributes["items"][0]["min_quantity"] == 4
    assert hass.states.get(_entity(hass, "sensor", "_tracked_items")).state == "1"
    # warranty from the CSV export
    with patch("custom_components.homebox_plus.sensor._today", return_value=date(2026, 9, 27)):
        coordinator = setup_integration.runtime_data
        assert coordinator.data.items[AA_ID].warranty_expires == date(2026, 10, 15)


async def test_location_sensor_includes_sublocations_and_containers(
    hass: HomeAssistant, setup_integration
) -> None:
    garage = next(
        s for s in hass.states.async_all("sensor") if s.attributes.get("location_id") == GARAGE_ID
    )
    # Drill, Red Toolbox, Wood Screws (in the toolbox), Paint Brush (on Shelf A)
    assert garage.state == "4"
    shelf = next(
        s for s in hass.states.async_all("sensor") if s.attributes.get("path") == "Garage / Shelf A"
    )
    assert shelf.state == "1"


async def test_tracked_item_device(hass: HomeAssistant, setup_integration) -> None:
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device_by_identifier(
        (DOMAIN, f"{setup_integration.entry_id}_{AA_ID}"), setup_integration.entry_id
    )
    assert device is not None
    assert device.name == "AA Batteries"
    assert device.serial_number == "000-003"
    qty = hass.states.get(_entity(hass, "number", f"{AA_ID}_quantity"))
    assert qty.state == "2.0"
    assert hass.states.get(_entity(hass, "binary_sensor", f"{AA_ID}_low_stock")).state == "on"
    assert hass.states.get(_entity(hass, "binary_sensor", "_any_low_stock")).state == "on"


async def test_set_quantity_fires_restocked(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    raw = load("item_aa.json")
    raw["quantity"] = 10
    mock_homebox.patch(f"{API}/entities/{AA_ID}", json=raw, headers=JSON)
    events = async_capture_events(hass, "homebox_plus_restocked")
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": _entity(hass, "number", f"{AA_ID}_quantity"), "value": 10},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert hass.states.get(_entity(hass, "number", f"{AA_ID}_quantity")).state == "10.0"
    assert hass.states.get(_entity(hass, "binary_sensor", f"{AA_ID}_low_stock")).state == "off"
    assert len(events) == 1
    method, url, data, _ = mock_homebox.mock_calls[-1]
    assert method == "PATCH" and data == {"id": AA_ID, "quantity": 10.0}


async def test_use_one_button_fires_low_stock(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.data.items[AA_ID].quantity = 4  # not low yet (min 4)
    raw = load("item_aa.json")
    raw["quantity"] = 3
    mock_homebox.patch(f"{API}/entities/{AA_ID}", json=raw, headers=JSON)
    events = async_capture_events(hass, EVENT_LOW_STOCK)
    await hass.services.async_call(
        "button", "press", {"entity_id": _entity(hass, "button", f"{AA_ID}_use_one")}, blocking=True
    )
    assert len(events) == 1
    assert events[0].data["quantity"] == 3


async def test_nfc_tag_consumes_item(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    raw = load("item_aa.json")
    raw["quantity"] = 1
    mock_homebox.patch(f"{API}/entities/{AA_ID}", json=raw, headers=JSON)
    events = async_capture_events(hass, EVENT_TAG_CONSUMED)
    # "HA Tag" custom field on the item is "abc-123"
    hass.bus.async_fire("tag_scanned", {"tag_id": "abc-123", "name": None, "device_id": None})
    await hass.async_block_till_done()
    assert len(events) == 1
    assert events[0].data["item_id"] == AA_ID
    assert events[0].data["quantity"] == 1
    # unknown tags are ignored
    hass.bus.async_fire("tag_scanned", {"tag_id": "nope"})
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_auth_failure_starts_reauth(
    hass: HomeAssistant, aioclient_mock, config_entry
) -> None:
    aioclient_mock.get(f"{API}/status", json=load("status.json"), headers=JSON)
    aioclient_mock.get(f"{API}/groups", status=401)
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_connection_failure_retries(
    hass: HomeAssistant, aioclient_mock, config_entry
) -> None:
    aioclient_mock.get(f"{API}/status", exc=TimeoutError())
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_untracked_item_device_removed(
    hass: HomeAssistant, setup_integration, mock_homebox
) -> None:
    coordinator = setup_integration.runtime_data
    dev_reg = dr.async_get(hass)
    ident = (DOMAIN, f"{setup_integration.entry_id}_{AA_ID}")
    assert dev_reg.async_get_device_by_identifier(ident, setup_integration.entry_id)
    hass.config_entries.async_update_entry(
        setup_integration, options={"track_tag": "Something else"}
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert dev_reg.async_get_device_by_identifier(ident, setup_integration.entry_id) is None
