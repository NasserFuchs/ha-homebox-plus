"""Services for Homebox Plus."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
)
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .api import HomeboxError
from .const import (
    ATTR_AMOUNT,
    ATTR_BARCODE,
    ATTR_COMPLETED_DATE,
    ATTR_CONFIG_ENTRY,
    ATTR_COST,
    ATTR_DESCRIPTION,
    ATTR_DEVICE_ID,
    ATTR_ENTRY_ID,
    ATTR_ITEM,
    ATTR_LIMIT,
    ATTR_LOCATION,
    ATTR_MOVE_ITEMS,
    ATTR_NAME,
    ATTR_QUANTITY,
    ATTR_QUERY,
    ATTR_SCHEDULED_DATE,
    ATTR_TAG,
    ATTR_TAGS,
    CONF_BACKLINK_FIELD,
    CONF_DEVICE_LINKS,
    DEFAULT_BACKLINK_FIELD,
    DOMAIN,
    SERVICE_ADD_MAINTENANCE,
    SERVICE_ADJUST_QUANTITY,
    SERVICE_COMPLETE_MAINTENANCE,
    SERVICE_CREATE_ITEM,
    SERVICE_DELETE_MAINTENANCE,
    SERVICE_GET_ITEM,
    SERVICE_LINK_DEVICE,
    SERVICE_LOOKUP_BARCODE,
    SERVICE_MOVE_ITEM,
    SERVICE_REFRESH,
    SERVICE_SEARCH,
    SERVICE_SET_QUANTITY,
    SERVICE_SYNC_AREAS,
    SERVICE_UNLINK_DEVICE,
)
from .coordinator import HomeboxConfigEntry, HomeboxCoordinator
from .models import Item, MaintenanceEntry

_LOGGER = logging.getLogger(__name__)

BASE = {vol.Optional(ATTR_CONFIG_ENTRY): cv.string}
ITEM = {**BASE, vol.Required(ATTR_ITEM): cv.string}

SCHEMAS: dict[str, vol.Schema] = {
    SERVICE_SEARCH: vol.Schema(
        {
            **BASE,
            vol.Optional(ATTR_QUERY): cv.string,
            vol.Optional(ATTR_TAG): cv.string,
            vol.Optional(ATTR_LOCATION): cv.string,
            vol.Optional(ATTR_LIMIT, default=25): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=500)
            ),
        }
    ),
    SERVICE_GET_ITEM: vol.Schema(ITEM),
    SERVICE_ADJUST_QUANTITY: vol.Schema(
        {**ITEM, vol.Optional(ATTR_AMOUNT, default=-1): vol.Coerce(float)}
    ),
    SERVICE_SET_QUANTITY: vol.Schema(
        {**ITEM, vol.Required(ATTR_QUANTITY): vol.All(vol.Coerce(float), vol.Range(min=0))}
    ),
    SERVICE_CREATE_ITEM: vol.Schema(
        {
            **BASE,
            vol.Required(ATTR_NAME): cv.string,
            vol.Required(ATTR_LOCATION): cv.string,
            vol.Optional(ATTR_QUANTITY, default=1): vol.Coerce(float),
            vol.Optional(ATTR_DESCRIPTION): cv.string,
            vol.Optional(ATTR_TAGS, default=[]): vol.All(cv.ensure_list, [cv.string]),
        }
    ),
    SERVICE_MOVE_ITEM: vol.Schema({**ITEM, vol.Required(ATTR_LOCATION): cv.string}),
    SERVICE_ADD_MAINTENANCE: vol.Schema(
        {
            **ITEM,
            vol.Required(ATTR_NAME): cv.string,
            vol.Optional(ATTR_SCHEDULED_DATE): cv.date,
            vol.Optional(ATTR_COMPLETED_DATE): cv.date,
            vol.Optional(ATTR_DESCRIPTION, default=""): cv.string,
            vol.Optional(ATTR_COST): vol.Coerce(float),
        }
    ),
    SERVICE_COMPLETE_MAINTENANCE: vol.Schema(
        {
            **BASE,
            vol.Required(ATTR_ENTRY_ID): cv.string,
            vol.Optional(ATTR_COMPLETED_DATE): cv.date,
            vol.Optional(ATTR_COST): vol.Coerce(float),
        }
    ),
    SERVICE_DELETE_MAINTENANCE: vol.Schema({**BASE, vol.Required(ATTR_ENTRY_ID): cv.string}),
    SERVICE_LOOKUP_BARCODE: vol.Schema({**BASE, vol.Required(ATTR_BARCODE): cv.string}),
    SERVICE_LINK_DEVICE: vol.Schema(
        {
            **ITEM,
            vol.Required(ATTR_DEVICE_ID): cv.string,
            vol.Optional("backlink", default=True): cv.boolean,
        }
    ),
    SERVICE_UNLINK_DEVICE: vol.Schema({**BASE, vol.Required(ATTR_DEVICE_ID): cv.string}),
    SERVICE_SYNC_AREAS: vol.Schema(
        {**BASE, vol.Optional(ATTR_MOVE_ITEMS, default=False): cv.boolean}
    ),
    SERVICE_REFRESH: vol.Schema(BASE),
}


def get_coordinator(hass: HomeAssistant, entry_id: str | None) -> HomeboxCoordinator:
    entries: list[HomeboxConfigEntry] = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.state is ConfigEntryState.LOADED
    ]
    if entry_id:
        entries = [e for e in entries if e.entry_id == entry_id]
    if not entries:
        raise ServiceValidationError("No loaded Homebox config entry found")
    if len(entries) > 1:
        raise ServiceValidationError("Several Homebox servers are configured; pass config_entry_id")
    return entries[0].runtime_data


def ha_url(hass: HomeAssistant) -> str | None:
    try:
        return get_url(hass, prefer_external=True)
    except NoURLAvailableError:
        return None


async def async_link_device(
    hass: HomeAssistant,
    coordinator: HomeboxCoordinator,
    device_id: str,
    item_ref: str,
    backlink: bool,
    reload: bool = True,
) -> Item:
    """Link a Home Assistant device to a Homebox item (optionally writing a backlink)."""
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        raise ServiceValidationError(f"Unknown device {device_id}")
    item = await coordinator.async_resolve_item(item_ref)
    if backlink and (base := ha_url(hass)):
        field_name = coordinator.opt(CONF_BACKLINK_FIELD, DEFAULT_BACKLINK_FIELD)
        url = f"{base}/config/devices/device/{device_id}"
        current = await coordinator.client.get_item(item.id)
        fields = [f for f in current.get("fields") or [] if f.get("name") != field_name]
        fields.append({"name": field_name, "type": "text", "textValue": url})
        current["fields"] = fields
        await coordinator.client.update_item(item.id, {}, current=current)
    if reload:
        entry = coordinator.config_entry
        links = dict(entry.options.get(CONF_DEVICE_LINKS, {}))
        links[device_id] = item.id
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_DEVICE_LINKS: links}
        )
        hass.config_entries.async_schedule_reload(entry.entry_id)
    return item


def _web(coordinator: HomeboxCoordinator, item: Item) -> dict[str, Any]:
    return item.as_dict(coordinator.item_url(item.id))


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register integration-wide services."""

    async def search(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        items = c.search(
            call.data.get(ATTR_QUERY),
            call.data.get(ATTR_TAG),
            call.data.get(ATTR_LOCATION),
            call.data[ATTR_LIMIT],
        )
        return {"count": len(items), "items": [_web(c, i) for i in items]}

    async def get_item(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await c.async_resolve_item(call.data[ATTR_ITEM])
        try:
            raw = await c.client.get_item(item.id)
            path = await c.client.get_item_path(item.id)
        except HomeboxError as err:
            raise HomeAssistantError(str(err)) from err
        full = Item.from_summary(raw)
        full.location_id, full.location_name = item.location_id, item.location_name
        full.apply_detail(raw)
        data = _web(c, full)
        data["path"] = [p.get("name") for p in path]
        data["notes"] = raw.get("notes") or None
        data["maintenance"] = [m.as_dict() for m in c.data.maintenance if m.item_id == item.id]
        if item.id in c.data.tracked:
            data["min_quantity"] = c.min_quantity(full)
            data["low_stock"] = c.is_low(full)
        return data

    async def adjust_quantity(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await c.async_resolve_item(call.data[ATTR_ITEM])
        updated = await c.async_adjust_quantity(item, call.data[ATTR_AMOUNT])
        return {"item": updated.name, "id": updated.id, "quantity": updated.quantity}

    async def set_quantity(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await c.async_resolve_item(call.data[ATTR_ITEM])
        updated = await c.async_set_quantity(item, call.data[ATTR_QUANTITY])
        return {"item": updated.name, "id": updated.id, "quantity": updated.quantity}

    async def create_item(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        location = c.find_location(call.data[ATTR_LOCATION])
        if location is None:
            raise ServiceValidationError(f"Unknown Homebox location '{call.data[ATTR_LOCATION]}'")
        tag_ids = [await _ensure_tag(c, name) for name in call.data[ATTR_TAGS]]
        payload: dict[str, Any] = {
            "name": call.data[ATTR_NAME],
            "parentId": location.id,
            "quantity": call.data[ATTR_QUANTITY],
            "tagIds": tag_ids,
        }
        if desc := call.data.get(ATTR_DESCRIPTION):
            payload["description"] = desc
        try:
            raw = await c.client.create_item(payload)
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not create item: {err}") from err
        await c.async_refresh()
        return {"id": raw["id"], "asset_id": raw.get("assetId"), "url": c.item_url(raw["id"])}

    async def move_item(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await c.async_resolve_item(call.data[ATTR_ITEM])
        location = c.find_location(call.data[ATTR_LOCATION])
        if location is None:
            raise ServiceValidationError(f"Unknown Homebox location '{call.data[ATTR_LOCATION]}'")
        try:
            await c.client.patch_item(item.id, parentId=location.id)
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not move item: {err}") from err
        await c.async_refresh()
        return {"item": item.name, "location": location.full_name}

    async def add_maintenance(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await c.async_resolve_item(call.data[ATTR_ITEM])
        completed: date | None = call.data.get(ATTR_COMPLETED_DATE)
        entry = MaintenanceEntry(
            id="",
            item_id=item.id,
            item_name=item.name,
            name=call.data[ATTR_NAME],
            description=call.data[ATTR_DESCRIPTION],
            scheduled_date=call.data.get(ATTR_SCHEDULED_DATE)
            or (None if completed else dt_util.now().date()),
            completed_date=completed,
            cost=call.data.get(ATTR_COST),
        )
        try:
            raw = await c.client.create_maintenance(item.id, entry.to_api())
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not add maintenance: {err}") from err
        await c.async_refresh()
        return {"id": raw.get("id"), "item": item.name}

    async def complete_maintenance(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        current = c.get_maintenance(call.data[ATTR_ENTRY_ID])
        updated = replace(
            current,
            completed_date=call.data.get(ATTR_COMPLETED_DATE) or dt_util.now().date(),
            cost=call.data.get(ATTR_COST, current.cost),
        )
        try:
            await c.client.update_maintenance(current.id, updated.to_api())
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not update maintenance: {err}") from err
        await c.async_refresh()
        return updated.as_dict()

    async def delete_maintenance(call: ServiceCall) -> None:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        try:
            await c.client.delete_maintenance(call.data[ATTR_ENTRY_ID])
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not delete maintenance: {err}") from err
        await c.async_refresh()

    async def lookup_barcode(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        barcode = call.data[ATTR_BARCODE].strip()
        # First see if we already own it (barcode stored in a custom field / model / serial).
        owned = [
            _web(c, i)
            for i in c.data.items.values()
            if barcode in {i.model_number, i.serial_number, *(str(v) for v in i.fields.values())}
        ]
        try:
            products = await c.client.lookup_barcode(barcode)
        except HomeboxError as err:
            _LOGGER.debug("Barcode lookup failed: %s", err)
            products = []
        return {"owned": owned, "products": products}

    async def link_device(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        item = await async_link_device(
            hass, c, call.data[ATTR_DEVICE_ID], call.data[ATTR_ITEM], call.data["backlink"]
        )
        return {"device_id": call.data[ATTR_DEVICE_ID], "item": item.name, "id": item.id}

    async def unlink_device(call: ServiceCall) -> None:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        entry = c.config_entry
        links = dict(entry.options.get(CONF_DEVICE_LINKS, {}))
        if links.pop(call.data[ATTR_DEVICE_ID], None) is None:
            raise ServiceValidationError("That device is not linked")
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_DEVICE_LINKS: links}
        )
        hass.config_entries.async_schedule_reload(entry.entry_id)

    async def sync_areas(call: ServiceCall) -> ServiceResponse:
        c = get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY))
        return await async_sync_areas(hass, c, call.data[ATTR_MOVE_ITEMS])

    async def refresh(call: ServiceCall) -> None:
        await get_coordinator(hass, call.data.get(ATTR_CONFIG_ENTRY)).async_refresh()

    handlers = {
        SERVICE_SEARCH: (search, SupportsResponse.ONLY),
        SERVICE_GET_ITEM: (get_item, SupportsResponse.ONLY),
        SERVICE_ADJUST_QUANTITY: (adjust_quantity, SupportsResponse.OPTIONAL),
        SERVICE_SET_QUANTITY: (set_quantity, SupportsResponse.OPTIONAL),
        SERVICE_CREATE_ITEM: (create_item, SupportsResponse.OPTIONAL),
        SERVICE_MOVE_ITEM: (move_item, SupportsResponse.OPTIONAL),
        SERVICE_ADD_MAINTENANCE: (add_maintenance, SupportsResponse.OPTIONAL),
        SERVICE_COMPLETE_MAINTENANCE: (complete_maintenance, SupportsResponse.OPTIONAL),
        SERVICE_DELETE_MAINTENANCE: (delete_maintenance, SupportsResponse.NONE),
        SERVICE_LOOKUP_BARCODE: (lookup_barcode, SupportsResponse.ONLY),
        SERVICE_LINK_DEVICE: (link_device, SupportsResponse.OPTIONAL),
        SERVICE_UNLINK_DEVICE: (unlink_device, SupportsResponse.NONE),
        SERVICE_SYNC_AREAS: (sync_areas, SupportsResponse.OPTIONAL),
        SERVICE_REFRESH: (refresh, SupportsResponse.NONE),
    }
    for name, (handler, response) in handlers.items():
        hass.services.async_register(
            DOMAIN, name, handler, schema=SCHEMAS[name], supports_response=response
        )


async def _ensure_tag(c: HomeboxCoordinator, name: str) -> str:
    for tag_id, tag_name in c.data.tags.items():
        if tag_name.casefold() == name.casefold():
            return tag_id
    try:
        tag = await c.client.create_tag(name)
    except HomeboxError as err:
        raise HomeAssistantError(f"Could not create tag {name}: {err}") from err
    c.data.tags[tag["id"]] = tag.get("name", name)
    return tag["id"]


async def async_sync_areas(
    hass: HomeAssistant, c: HomeboxCoordinator, move_linked_items: bool
) -> dict[str, Any]:
    """Create a Homebox location for every HA area and optionally move linked items."""
    created: list[str] = []
    moved: list[str] = []
    area_reg = ar.async_get(hass)
    area_to_location: dict[str, str] = {}
    try:
        for area in area_reg.async_list_areas():
            matches = c.find_locations(area.name)
            # Prefer a top-level location when several share the area's name.
            matches.sort(key=lambda loc: len(loc.path))
            location = matches[0] if matches else None
            if location is None:
                raw = await c.client.create_item(
                    {
                        "name": area.name,
                        "entityTypeId": await c.async_location_type_id(),
                    }
                )
                created.append(area.name)
                area_to_location[area.id] = raw["id"]
            else:
                area_to_location[area.id] = location.id
        if move_linked_items:
            dev_reg = dr.async_get(hass)
            for device_id, item_id in c.config_entry.options.get(CONF_DEVICE_LINKS, {}).items():
                device = dev_reg.async_get(device_id)
                item = c.data.items.get(item_id)
                if not device or not device.area_id or not item:
                    continue
                target = area_to_location.get(device.area_id)
                if target and item.location_id != target:
                    await c.client.patch_item(item.id, parentId=target)
                    moved.append(item.name)
    except HomeboxError as err:
        raise HomeAssistantError(f"Area sync failed: {err}") from err
    await c.async_refresh()
    return {"created_locations": created, "moved_items": moved}
