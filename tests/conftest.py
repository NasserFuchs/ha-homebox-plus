"""Fixtures for Homebox Plus tests (responses recorded from a real Homebox nightly)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.homebox_plus.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
URL = "http://homebox.test:7745"
API = f"{URL}/api/v1"
JSON = {"Content-Type": "application/json"}

AA_ID = "8b687fa1-ab1e-4436-b7b1-221690c0a745"
DRILL_ID = "dee48560-07ac-4732-84c8-362a2208b9dd"
GARAGE_ID = "a49f5ba3-65a8-4752-977f-83a1011aafcb"
GROUP_ID = "fb3b62be-e0e6-4b4c-9ace-2ecc6dd3a5e9"


def load(name: str) -> Any:
    text = (FIXTURES / name).read_text()
    return json.loads(text) if name.endswith(".json") else text


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


def register_homebox(aioclient_mock: AiohttpClientMocker) -> None:
    """Register the read endpoints with recorded responses."""
    aioclient_mock.get(f"{API}/status", json=load("status.json"), headers=JSON)
    aioclient_mock.get(f"{API}/users/self", json=load("self.json"), headers=JSON)
    aioclient_mock.get(f"{API}/groups/statistics", json=load("statistics.json"), headers=JSON)
    aioclient_mock.get(f"{API}/groups", json=load("group.json"), headers=JSON)
    aioclient_mock.get(f"{API}/entities/tree", json=load("tree.json"), headers=JSON)
    aioclient_mock.get(
        f"{API}/entities/export", text=load("export.csv"), headers={"Content-Type": "text/csv"}
    )
    aioclient_mock.get(f"{API}/entities/{AA_ID}", json=load("item_aa.json"), headers=JSON)
    aioclient_mock.get(f"{API}/entities", json=load("entities.json"), headers=JSON)
    aioclient_mock.get(f"{API}/tags", json=load("tags.json"), headers=JSON)
    aioclient_mock.get(f"{API}/maintenance", json=load("maintenance.json"), headers=JSON)
    aioclient_mock.get(f"{API}/entity-types", json=load("entity_types.json"), headers=JSON)


@pytest.fixture
def mock_homebox(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    register_homebox(aioclient_mock)
    return aioclient_mock


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test Home",
        unique_id=GROUP_ID,
        data={"url": URL, "verify_ssl": True, "api_key": "hb_test"},
        options={},
    )


@pytest.fixture
async def setup_integration(hass, mock_homebox, config_entry):
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
