"""Homebox Plus: Homebox inventory integration for Home Assistant."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_API_KEY, CONF_URL, CONF_VERIFY_SSL, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import HomeboxClient
from .const import (
    CONF_NFC_AMOUNT,
    CONF_NFC_ENABLED,
    CONF_NFC_FIELD,
    DEFAULT_NFC_AMOUNT,
    DEFAULT_NFC_FIELD,
    DOMAIN,
    EVENT_TAG_CONSUMED,
)
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .entity import (
    custom_field_platform,
    custom_field_unique_id,
    hub_device_info,
    item_device_identifier,
)
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.TODO,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

EVENT_TAG_SCANNED = "tag_scanned"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HomeboxConfigEntry) -> bool:
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, True)
    client = HomeboxClient(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        entry.data[CONF_URL],
        entry.data[CONF_API_KEY],
        verify_ssl,
    )
    coordinator = HomeboxCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    hub = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **hub_device_info(coordinator)
    )
    coordinator.hub_device_id = hub.id

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    cleanup = _stale_device_cleanup(hass, coordinator)
    cleanup()
    entry.async_on_unload(coordinator.async_add_listener(cleanup))
    if entry.options.get(CONF_NFC_ENABLED, True):
        entry.async_on_unload(
            hass.bus.async_listen(EVENT_TAG_SCANNED, _tag_listener(hass, coordinator))
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HomeboxConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: HomeboxConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting item devices that are no longer tracked."""
    coordinator = entry.runtime_data
    tracked = {item_device_identifier(coordinator, i) for i in coordinator.data.tracked}
    tracked.add((DOMAIN, entry.entry_id))
    return not (device.identifiers & tracked)


def _stale_device_cleanup(hass: HomeAssistant, coordinator: HomeboxCoordinator):  # type: ignore[no-untyped-def]
    @callback
    def _cleanup() -> None:
        if not coordinator.last_update_success or coordinator.data is None:
            return
        dev_reg = dr.async_get(hass)
        entry_id = coordinator.config_entry.entry_id
        keep = {item_device_identifier(coordinator, i) for i in coordinator.data.tracked}
        keep.add((DOMAIN, entry_id))
        for device in dr.async_entries_for_config_entry(dev_reg, entry_id):
            ours = {i for i in device.identifiers if i[0] == DOMAIN}
            if ours and not ours & keep:
                dev_reg.async_remove_device(device.id)

        prefix = f"{entry_id}_"
        keep_fields = {
            (
                custom_field_platform(cf.type),
                custom_field_unique_id(entry_id, item_id, cf.name),
            )
            for item_id in coordinator.data.tracked
            if (item := coordinator.data.items.get(item_id)) is not None
            for cf in item.custom_fields
        }
        ent_reg = er.async_get(hass)
        for ent in er.async_entries_for_config_entry(ent_reg, entry_id):
            if (
                ent.domain in (Platform.NUMBER, Platform.SWITCH, Platform.TEXT)
                and ent.unique_id.startswith(prefix)
                and "_field_" in ent.unique_id[len(prefix) :]
                and (ent.domain, ent.unique_id) not in keep_fields
            ):
                ent_reg.async_remove(ent.entity_id)

    return _cleanup


def _tag_listener(hass: HomeAssistant, coordinator: HomeboxCoordinator):  # type: ignore[no-untyped-def]
    """Decrease an item's quantity when an NFC/QR tag mapped to it is scanned."""

    async def _handle(event: Event) -> None:
        if coordinator.data is None:
            return
        tag_id = str(event.data.get("tag_id") or "").strip()
        tag_name = str(event.data.get("name") or "").strip()
        field = coordinator.opt(CONF_NFC_FIELD, DEFAULT_NFC_FIELD)
        candidates = {c for c in (tag_id, tag_name) if c}
        match = None
        for item in coordinator.data.items.values():
            if item.archived:
                continue
            keys = {item.id, item.asset_id, item.field_text(field)}
            if candidates & {k for k in keys if k}:
                match = item
                break
        if match is None:
            return
        amount = float(coordinator.opt(CONF_NFC_AMOUNT, DEFAULT_NFC_AMOUNT))
        before = match.quantity
        updated = match
        if amount:
            updated = await coordinator.async_adjust_quantity(match, -amount)
        hass.bus.async_fire(
            EVENT_TAG_CONSUMED,
            {
                "tag_id": tag_id,
                "item_id": updated.id,
                "name": updated.name,
                "old_quantity": before,
                "quantity": updated.quantity,
                "device_id": event.data.get("device_id"),
                "config_entry_id": coordinator.config_entry.entry_id,
            },
            context=event.context,
        )
        _LOGGER.debug("Tag %s consumed %s of %s", tag_id, amount, updated.name)

    return _handle
