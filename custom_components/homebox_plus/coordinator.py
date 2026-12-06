"""Data update coordinator for Homebox Plus."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timedelta
import logging
import re
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    HomeboxAuthError,
    HomeboxClient,
    HomeboxError,
    HomeboxNotFoundError,
    build_update_payload,
)
from .const import (
    CONF_DEFAULT_MIN_QTY,
    CONF_MIN_QTY_FIELD,
    CONF_NFC_FIELD,
    CONF_RESTOCK_QTY_FIELD,
    CONF_SCAN_INTERVAL,
    CONF_TRACK_TAG,
    CONF_WARRANTY_DAYS,
    DEFAULT_MIN_QTY,
    DEFAULT_MIN_QTY_FIELD,
    DEFAULT_NFC_FIELD,
    DEFAULT_RESTOCK_QTY_FIELD,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TRACK_TAG,
    DEFAULT_WARRANTY_DAYS,
    DOMAIN,
    EVENT_LOW_STOCK,
    EVENT_QUANTITY_CHANGED,
    EVENT_RESTOCKED,
    EXPORT_REFRESH,
)
from .models import (
    ExportRow,
    HomeboxData,
    Item,
    Location,
    MaintenanceEntry,
    custom_field_kind,
    parse_export,
)

_LOGGER = logging.getLogger(__name__)

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
ASSET_RE = re.compile(r"^\d{3}-\d{3}$")

type HomeboxConfigEntry = ConfigEntry[HomeboxCoordinator]


class HomeboxCoordinator(DataUpdateCoordinator[HomeboxData]):
    """Polls Homebox and exposes helpers used by platforms and services."""

    config_entry: HomeboxConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HomeboxConfigEntry, client: HomeboxClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        self.server_version: str | None = None
        self.currency: str | None = None
        self.hub_device_id: str | None = None
        self._export: dict[str, ExportRow] = {}
        self._export_at: datetime | None = None
        self._location_type_id: str | None = None
        self._item_locks: dict[str, asyncio.Lock] = {}

    # --- options ------------------------------------------------------------

    def opt(self, key: str, default: Any) -> Any:
        return self.config_entry.options.get(key, default)

    @property
    def track_tag(self) -> str:
        return self.opt(CONF_TRACK_TAG, DEFAULT_TRACK_TAG)

    @property
    def warranty_days(self) -> int:
        return int(self.opt(CONF_WARRANTY_DAYS, DEFAULT_WARRANTY_DAYS))

    def min_quantity(self, item: Item) -> float:
        value = item.field_number(self.opt(CONF_MIN_QTY_FIELD, DEFAULT_MIN_QTY_FIELD))
        if value is None:
            return float(self.opt(CONF_DEFAULT_MIN_QTY, DEFAULT_MIN_QTY))
        return value

    def restock_quantity(self, item: Item) -> float:
        value = item.field_number(self.opt(CONF_RESTOCK_QTY_FIELD, DEFAULT_RESTOCK_QTY_FIELD))
        if value is None:
            return max(self.min_quantity(item), item.quantity + 1)
        return value

    def is_low(self, item: Item) -> bool:
        return item.quantity < self.min_quantity(item)

    def low_stock_items(self) -> list[Item]:
        return sorted(
            (
                self.data.items[i]
                for i in self.data.tracked
                if i in self.data.items and self.is_low(self.data.items[i])
            ),
            key=lambda i: i.name.casefold(),
        )

    def item_url(self, item_id: str) -> str:
        return self.client.web_url("item", item_id)

    def location_url(self, location_id: str) -> str:
        return self.client.web_url("location", location_id)

    # --- polling ------------------------------------------------------------

    async def _async_setup(self) -> None:
        try:
            status = await self.client.get_status()
        except HomeboxError as err:
            raise UpdateFailed(f"Error talking to Homebox: {err}") from err
        build = status.get("build") or {}
        self.server_version = build.get("version")
        try:
            group = await self.client.get_group()
        except HomeboxAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except HomeboxError:
            group = {}
        self.currency = group.get("currency") or None

    async def _async_update_data(self) -> HomeboxData:
        try:
            data = await self._fetch()
        except HomeboxAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except HomeboxError as err:
            raise UpdateFailed(f"Error talking to Homebox: {err}") from err
        if self.data is not None:
            self._fire_transitions(self.data, data)
        return data

    async def _fetch(self) -> HomeboxData:
        now = dt_util.utcnow()
        refresh_export = self._export_at is None or now - self._export_at > EXPORT_REFRESH

        stats, raw_items, tree, tags, maintenance, export = await asyncio.gather(
            self.client.get_statistics(),
            self.client.list_items(),
            self.client.get_tree(with_items=True),
            self.client.get_tags(),
            self.client.get_maintenance("both"),
            self.client.export_csv() if refresh_export else _none(),
        )
        if export is not None:
            try:
                self._export = parse_export(export)
                self._export_at = now
            except Exception:  # noqa: BLE001 - export parsing is best effort
                _LOGGER.debug("Could not parse Homebox CSV export", exc_info=True)

        items = {i["id"]: Item.from_summary(i) for i in raw_items}
        locations = _walk_tree(tree, items)

        for item_id, row in self._export.items():
            if item := items.get(item_id):
                item.warranty_expires = row.warranty_expires
                item.lifetime_warranty = row.lifetime_warranty
                item.purchase_date = row.purchase_date
                item.manufacturer = row.manufacturer
                item.model_number = row.model_number
                item.serial_number = row.serial_number
                item.fields.update(row.fields)

        track = self.track_tag.casefold()
        tracked = {
            i.id
            for i in items.values()
            if not i.archived and any(t.casefold() == track for t in i.tags)
        }
        # Number custom fields (Min Quantity etc.) are only in the detail endpoint.
        sem = asyncio.Semaphore(5)

        async def detail(item_id: str) -> None:
            async with sem:
                with contextlib.suppress(HomeboxNotFoundError):
                    items[item_id].apply_detail(await self.client.get_item(item_id))

        await asyncio.gather(*(detail(i) for i in tracked))

        return HomeboxData(
            statistics=stats or {},
            items=items,
            locations=locations,
            tags={t["id"]: t.get("name", "") for t in tags},
            maintenance=[MaintenanceEntry.from_api(m) for m in maintenance],
            tracked=tracked,
        )

    def _fire_transitions(self, old: HomeboxData, new: HomeboxData) -> None:
        for item_id in new.tracked:
            before = old.items.get(item_id)
            after = new.items[item_id]
            if before is None or item_id not in old.tracked:
                continue
            self._fire_item_events(before, after)

    def _fire_item_events(self, before: Item, after: Item) -> None:
        if before.quantity == after.quantity:
            return
        payload = {
            "item_id": after.id,
            "name": after.name,
            "asset_id": after.asset_id,
            "old_quantity": before.quantity,
            "quantity": after.quantity,
            "min_quantity": self.min_quantity(after),
            "location": after.location_name,
            "config_entry_id": self.config_entry.entry_id,
        }
        self.hass.bus.async_fire(EVENT_QUANTITY_CHANGED, payload)
        was_low, is_low = self.is_low(before), self.is_low(after)
        if is_low and not was_low:
            self.hass.bus.async_fire(EVENT_LOW_STOCK, payload)
        elif was_low and not is_low:
            self.hass.bus.async_fire(EVENT_RESTOCKED, payload)

    # --- lookups ------------------------------------------------------------

    async def async_resolve_item(self, ref: str) -> Item:
        """Resolve an item by id, asset id, HA tag field, or (fuzzy) name."""
        ref = ref.strip()
        items = self.data.items
        if ref in items:
            return items[ref]
        folded = ref.casefold()
        if ASSET_RE.match(ref):
            for item in items.values():
                if item.asset_id == ref:
                    return item
        nfc_field = self.opt(CONF_NFC_FIELD, DEFAULT_NFC_FIELD)
        exact = [i for i in items.values() if i.name.casefold() == folded]
        if len(exact) == 1:
            return exact[0]
        for item in items.values():
            if item.field_text(nfc_field) == ref:
                return item
        if UUID_RE.match(ref):
            try:
                raw = await self.client.get_item(ref)
            except HomeboxNotFoundError:
                pass
            else:
                item = Item.from_summary(raw)
                item.apply_detail(raw)
                return item
        partial = [i for i in items.values() if folded in i.name.casefold()]
        if len(partial) == 1:
            return partial[0]
        candidates = exact or partial
        if candidates:
            names = ", ".join(sorted({c.name for c in candidates})[:10])
            raise HomeAssistantError(
                f"'{ref}' matches several Homebox items ({names}); use the asset ID"
            )
        raise HomeAssistantError(f"No Homebox item found matching '{ref}'")

    def search(
        self,
        query: str | None = None,
        tag: str | None = None,
        location: str | None = None,
        limit: int = 25,
        include_archived: bool = False,
    ) -> list[Item]:
        """Search the cached inventory (name, description, tags, fields, location)."""
        results: list[tuple[int, Item]] = []
        terms = [t for t in (query or "").casefold().split() if t]
        tag_f = tag.casefold() if tag else None
        loc_ids: set[str] | None = None
        if location:
            loc_ids = set()
            for loc in self.find_locations(location):
                loc_ids |= {i.location_id for i in self.data.items_in_location(loc.id)}
        for item in self.data.items.values():
            if item.archived and not include_archived:
                continue
            if tag_f and not any(t.casefold() == tag_f for t in item.tags):
                continue
            if loc_ids is not None and item.location_id not in loc_ids:
                continue
            name = item.name.casefold()
            haystack = " ".join(
                [
                    name,
                    item.description.casefold(),
                    " ".join(item.tags).casefold(),
                    (item.asset_id or ""),
                    (item.location_name or "").casefold(),
                    (item.manufacturer or "").casefold(),
                    (item.model_number or "").casefold(),
                    " ".join(str(v) for v in item.fields.values()).casefold(),
                ]
            )
            if terms and not all(t in haystack for t in terms):
                # Tolerate plurals ("batteries" vs "battery").
                stemmed = " ".join(_stem(w) for w in haystack.split())
                if not all(_stem(t) in stemmed for t in terms):
                    continue
            score = 0
            if query and name == query.casefold():
                score -= 100
            elif terms and all(_stem(t) in name for t in terms):
                score -= 50
            results.append((score, item))
        results.sort(key=lambda r: (r[0], r[1].name.casefold()))
        return [i for _, i in results[:limit]]

    def get_maintenance(self, entry_id: str) -> MaintenanceEntry:
        for entry in self.data.maintenance:
            if entry.id == entry_id:
                return entry
        raise HomeAssistantError(f"Unknown Homebox maintenance entry {entry_id}")

    # --- writes -------------------------------------------------------------

    async def async_set_quantity(self, item: Item, quantity: float) -> Item:
        quantity = max(0.0, float(quantity))
        try:
            raw = await self.client.patch_item(item.id, quantity=quantity)
        except HomeboxError as err:
            raise HomeAssistantError(f"Could not update {item.name}: {err}") from err
        before = self.data.items.get(item.id)
        if before is not None:
            updated = Item.from_summary(raw)
            # keep enrichment we already had
            updated.location_id = before.location_id
            updated.location_name = before.location_name
            updated.warranty_expires = before.warranty_expires
            updated.lifetime_warranty = before.lifetime_warranty
            updated.purchase_date = before.purchase_date
            updated.manufacturer = before.manufacturer
            updated.model_number = before.model_number
            updated.serial_number = before.serial_number
            updated.fields = dict(before.fields)
            updated.custom_fields = list(before.custom_fields)
            if raw.get("fields"):
                updated.apply_detail(raw)
            self.data.items[item.id] = updated
            if item.id in self.data.tracked:
                self._fire_item_events(before, updated)
            else:
                self.hass.bus.async_fire(
                    EVENT_QUANTITY_CHANGED,
                    {
                        "item_id": item.id,
                        "name": updated.name,
                        "old_quantity": before.quantity,
                        "quantity": updated.quantity,
                        "config_entry_id": self.config_entry.entry_id,
                    },
                )
            self.async_set_updated_data(self.data)
            return updated
        await self.async_request_refresh()
        return item

    async def async_adjust_quantity(self, item: Item, delta: float) -> Item:
        current = self.data.items.get(item.id, item)
        return await self.async_set_quantity(current, current.quantity + delta)

    async def async_set_custom_field(
        self, item: Item, field_name: str, field_type: str, value: Any
    ) -> Item:
        """Update an existing custom field on a Homebox item via PUT /entities/{id}."""
        lock = self._item_locks.setdefault(item.id, asyncio.Lock())
        async with lock:
            try:
                current = await self.client.get_item(item.id)
            except HomeboxError as err:
                raise HomeAssistantError(f"Could not read {item.name}: {err}") from err

            payload = build_update_payload(current)
            fields: list[dict[str, Any]] = payload["fields"]
            target_kind = custom_field_kind(field_type)
            target = next(
                (
                    f
                    for f in fields
                    if (f.get("name") or "").strip().casefold() == field_name.casefold()
                    and custom_field_kind(f.get("type") or "text") == target_kind
                ),
                None,
            )
            if target is None:
                raise HomeAssistantError(
                    f"Custom field '{field_name}' no longer exists on {item.name}"
                )

            ftype = (target.get("type") or field_type).lower()
            if ftype in ("number", "integer"):
                target["numberValue"] = int(round(float(value)))
            elif ftype == "boolean":
                target["booleanValue"] = bool(value)
            elif ftype == "time":
                target["timeValue"] = str(value)
            else:
                target["textValue"] = str(value)

            try:
                raw = await self.client.update_item(item.id, {"fields": fields}, current=current)
            except HomeboxError as err:
                raise HomeAssistantError(
                    f"Could not update '{field_name}' on {item.name}: {err}"
                ) from err

            before = self.data.items.get(item.id)
            if before is not None:
                source = raw if isinstance(raw, dict) and "id" in raw else current
                updated = Item.from_summary(source)
                updated.location_id = before.location_id
                updated.location_name = before.location_name
                updated.warranty_expires = before.warranty_expires
                updated.lifetime_warranty = before.lifetime_warranty
                updated.purchase_date = before.purchase_date
                updated.manufacturer = before.manufacturer
                updated.model_number = before.model_number
                updated.serial_number = before.serial_number
                updated.fields = dict(before.fields)
                updated.custom_fields = list(before.custom_fields)
                if isinstance(raw, dict) and raw.get("fields") is not None:
                    updated.apply_detail(raw)
                else:
                    updated.apply_fields(fields)
                self.data.items[item.id] = updated
                self.async_set_updated_data(self.data)
                return updated
            await self.async_request_refresh()
            return item

    async def async_location_type_id(self) -> str:
        if self._location_type_id is None:
            types = await self.client.get_entity_types()
            for entity_type in types:
                if entity_type.get("isLocation"):
                    self._location_type_id = entity_type["id"]
                    break
            else:
                raise HomeAssistantError("Homebox has no location entity type")
        return self._location_type_id

    def find_locations(self, ref: str) -> list[Location]:
        """All locations whose id, name or full path matches."""
        if ref in self.data.locations:
            return [self.data.locations[ref]]
        folded = ref.strip().casefold()
        return [
            loc
            for loc in self.data.locations.values()
            if loc.name.casefold() == folded or loc.full_name.casefold() == folded
        ]

    def find_location(self, ref: str) -> Location | None:
        """Single location for writes; raises if the name is ambiguous."""
        matches = self.find_locations(ref)
        if len(matches) > 1:
            raise HomeAssistantError(
                f"Several Homebox locations are called '{ref}'; use the full path "
                "(e.g. 'Garage / Shelf A') or the location ID"
            )
        return matches[0] if matches else None


async def _none() -> None:
    return None


def _stem(word: str) -> str:
    """Very small English singulariser so 'battery' matches 'batteries'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _walk_tree(tree: list[dict[str, Any]], items: dict[str, Item]) -> dict[str, Location]:
    """Build the location map and attach each item's nearest location."""
    locations: dict[str, Location] = {}

    def visit(node: dict[str, Any], parent_loc: Location | None, path: list[str]) -> None:
        node_id = node.get("id")
        is_location = node.get("type") == "location"
        current = parent_loc
        if is_location and node_id:
            current = Location(
                id=node_id,
                name=node.get("name") or "",
                parent_id=parent_loc.id if parent_loc else None,
                path=list(path),
            )
            locations[node_id] = current
        elif node_id in items and parent_loc is not None:
            items[node_id].location_id = parent_loc.id
            items[node_id].location_name = parent_loc.name
        child_path = [*path, node.get("name") or ""] if is_location else path
        for child in node.get("children") or []:
            visit(child, current, child_path)

    for root in tree:
        visit(root, None, [])
    # Items the tree didn't place (e.g. older servers) fall back to their parent.
    for item in items.values():
        if item.location_id is None and item.parent_id:
            item.location_id = item.parent_id
            item.location_name = item.parent_name
    return locations
