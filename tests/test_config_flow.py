"""Config and options flow."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.homebox_plus.const import DOMAIN

from .conftest import API, GROUP_ID, JSON, URL, load, register_homebox


async def test_api_key_flow(hass: HomeAssistant, aioclient_mock) -> None:
    register_homebox(aioclient_mock)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"url": "homebox.test:7745/", "auth_method": "api_key", "verify_ssl": True},
    )
    assert result["step_id"] == "api_key"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_key": " hb_key "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "t's Home"
    assert result["data"] == {"url": URL, "verify_ssl": True, "api_key": "hb_key"}
    assert result["result"].unique_id == GROUP_ID


async def test_password_flow_creates_api_key(hass: HomeAssistant, aioclient_mock) -> None:
    register_homebox(aioclient_mock)
    aioclient_mock.post(f"{API}/users/login", json={"token": "Bearer session"}, headers=JSON)
    aioclient_mock.post(f"{API}/users/self/api-keys", json={"token": "hb_created"}, headers=JSON)
    aioclient_mock.post(f"{API}/users/logout", status=204)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"url": URL, "auth_method": "password", "verify_ssl": True}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "t@t.io", "password": "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["api_key"] == "hb_created"
    assert "password" not in result["data"]
    key_call = next(c for c in aioclient_mock.mock_calls if str(c[1]).endswith("api-keys"))
    assert key_call[2]["expiresAt"].startswith("2099")


async def test_invalid_auth(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(f"{API}/status", json=load("status.json"), headers=JSON)
    aioclient_mock.get(f"{API}/users/self", status=401)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"url": URL, "auth_method": "api_key", "verify_ssl": True}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "bad"})
    assert result["errors"] == {"base": "invalid_auth"}


async def test_cannot_connect(hass: HomeAssistant, aioclient_mock) -> None:
    aioclient_mock.get(f"{API}/status", exc=TimeoutError())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"url": URL, "auth_method": "api_key", "verify_ssl": True}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_already_configured(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"url": URL, "auth_method": "api_key", "verify_ssl": True}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "x"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    result = await setup_integration.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "api_key"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_key": "hb_new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert setup_integration.data["api_key"] == "hb_new"


async def test_options_settings(hass: HomeAssistant, setup_integration, mock_homebox) -> None:
    result = await hass.config_entries.options.async_init(setup_integration.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "scan_interval": 120,
            "track_tag": "Consumable",
            "min_quantity_field": "Min Quantity",
            "default_min_quantity": 1,
            "restock_quantity_field": "Restock Quantity",
            "warranty_warning_days": 60,
            "nfc_enabled": False,
            "nfc_field": "HA Tag",
            "nfc_amount": 1,
            "backlink_field": "Home Assistant",
            "location_sensors": False,
            "tag_sensors": True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert setup_integration.options["scan_interval"] == 120
    assert not any(s.attributes.get("path") for s in hass.states.async_all("sensor"))
    assert any(s.name.endswith("Tag Consumable items") for s in hass.states.async_all("sensor"))
