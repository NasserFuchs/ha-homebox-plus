"""Data models for Homebox Plus."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date
import io
from typing import Any


def parse_date(value: Any) -> date | None:
    """Parse the date formats Homebox emits ('' / '0001-01-01' mean unset)."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value[:10])
    except ValueError:
        return None
    return None if parsed.year <= 1 else parsed


def parse_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class Location:
    id: str
    name: str
    parent_id: str | None = None
    path: list[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return " / ".join([*self.path, self.name])


def custom_field_kind(field_type: str) -> str:
    """Normalize a Homebox custom field type to 'number', 'boolean', or 'text'."""
    normalized = (field_type or "text").lower()
    if normalized in ("number", "integer"):
        return "number"
    if normalized == "boolean":
        return "boolean"
    return "text"


@dataclass(slots=True)
class CustomField:
    """A typed custom field on a Homebox item (from GET /entities/{id})."""

    id: str
    name: str
    type: str  # "text", "number", "boolean", "time"
    value: Any

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> CustomField | None:
        name = (data.get("name") or "").strip()
        if not name:
            return None
        ftype = (data.get("type") or "text").lower()
        if ftype in ("number", "integer"):
            ftype = "number"
            value: Any = data.get("numberValue")
        elif ftype == "boolean":
            value = bool(data.get("booleanValue"))
        elif ftype == "time":
            value = data.get("timeValue") or ""
        else:
            value = data.get("textValue") or ""
        return cls(
            id=str(data.get("id") or ""),
            name=name,
            type=ftype,
            value=value,
        )


@dataclass(slots=True)
class Item:
    id: str
    name: str
    asset_id: str | None
    quantity: float
    purchase_price: float
    description: str
    archived: bool
    parent_id: str | None
    parent_name: str | None
    tags: list[str]
    tag_ids: list[str]
    thumbnail_id: str | None
    updated_at: str | None
    location_id: str | None = None
    location_name: str | None = None
    # From the CSV export / detail endpoint
    warranty_expires: date | None = None
    lifetime_warranty: bool = False
    purchase_date: date | None = None
    manufacturer: str | None = None
    model_number: str | None = None
    serial_number: str | None = None
    fields: dict[str, Any] = field(default_factory=dict)
    custom_fields: list[CustomField] = field(default_factory=list)

    @classmethod
    def from_summary(cls, data: dict[str, Any]) -> Item:
        parent = data.get("parent") or {}
        tags = data.get("tags") or []
        return cls(
            id=data["id"],
            name=data.get("name") or "",
            asset_id=data.get("assetId") or None,
            quantity=float(data.get("quantity") or 0),
            purchase_price=float(data.get("purchasePrice") or 0),
            description=data.get("description") or "",
            archived=bool(data.get("archived")),
            parent_id=parent.get("id"),
            parent_name=parent.get("name"),
            tags=[t.get("name", "") for t in tags],
            tag_ids=[t.get("id", "") for t in tags],
            thumbnail_id=data.get("thumbnailId") or data.get("imageId") or None,
            updated_at=data.get("updatedAt"),
        )

    def apply_fields(self, raw_fields: list[dict[str, Any]]) -> None:
        """Replace typed custom fields and the flat name->value map from API field objects."""
        parsed = [cf for f in raw_fields if (cf := CustomField.from_api(f)) is not None]
        self.custom_fields = parsed
        self.fields = {cf.name: cf.value for cf in parsed}

    def apply_detail(self, data: dict[str, Any]) -> None:
        """Merge information only available from GET /entities/{id}."""
        self.warranty_expires = parse_date(data.get("warrantyExpires"))
        self.lifetime_warranty = bool(data.get("lifetimeWarranty"))
        self.purchase_date = parse_date(data.get("purchaseDate"))
        self.manufacturer = data.get("manufacturer") or None
        self.model_number = data.get("modelNumber") or None
        self.serial_number = data.get("serialNumber") or None
        raw_fields = data.get("fields")
        if raw_fields is not None:
            self.apply_fields(raw_fields)

    def field_number(self, name: str) -> float | None:
        for key, value in self.fields.items():
            if key.casefold() == name.casefold():
                return parse_number(value)
        return None

    def field_text(self, name: str) -> str | None:
        for key, value in self.fields.items():
            if key.casefold() == name.casefold() and value not in (None, ""):
                return str(value)
        return None

    def as_dict(self, web_url: str | None = None) -> dict[str, Any]:
        """Serialisable representation for service responses and LLM tools."""
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "asset_id": self.asset_id,
            "quantity": _num(self.quantity),
            "location": self.location_name,
            "container": self.parent_name if self.parent_id != self.location_id else None,
            "tags": self.tags,
            "description": self.description or None,
            "purchase_price": _num(self.purchase_price) or None,
            "warranty_expires": self.warranty_expires.isoformat()
            if self.warranty_expires
            else None,
            "lifetime_warranty": self.lifetime_warranty or None,
            "manufacturer": self.manufacturer,
            "model_number": self.model_number,
            "serial_number": self.serial_number,
            "fields": self.fields or None,
            "url": web_url,
        }
        return {k: v for k, v in data.items() if v not in (None, [], {})}


@dataclass(slots=True)
class MaintenanceEntry:
    id: str
    item_id: str
    item_name: str
    name: str
    description: str
    scheduled_date: date | None
    completed_date: date | None
    cost: float | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> MaintenanceEntry:
        return cls(
            id=data["id"],
            item_id=data.get("itemID") or data.get("itemId") or "",
            item_name=data.get("itemName") or "",
            name=data.get("name") or "",
            description=data.get("description") or "",
            scheduled_date=parse_date(data.get("scheduledDate")),
            completed_date=parse_date(data.get("completedDate")),
            cost=parse_number(data.get("cost")),
        )

    @property
    def completed(self) -> bool:
        return self.completed_date is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "item_id": self.item_id,
            "item": self.item_name,
            "name": self.name,
            "description": self.description or None,
            "scheduled_date": self.scheduled_date.isoformat() if self.scheduled_date else None,
            "completed_date": self.completed_date.isoformat() if self.completed_date else None,
            "cost": self.cost,
        }

    def to_api(self) -> dict[str, Any]:
        # Homebox rejects an empty cost string, so omit it when unknown.
        data: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "scheduledDate": self.scheduled_date.isoformat() if self.scheduled_date else "",
            "completedDate": self.completed_date.isoformat() if self.completed_date else "",
        }
        if self.cost is not None:
            data["cost"] = f"{self.cost:g}"
        return data


@dataclass(slots=True)
class ExportRow:
    """Subset of the CSV export we care about (warranty + text custom fields)."""

    warranty_expires: date | None
    lifetime_warranty: bool
    purchase_date: date | None
    manufacturer: str | None
    model_number: str | None
    serial_number: str | None
    fields: dict[str, str]


def parse_export(text: str) -> dict[str, ExportRow]:
    """Parse the Homebox CSV export, keyed by item id."""
    rows: dict[str, ExportRow] = {}
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        url = row.get("HB.url") or ""
        if not url.startswith("/item/"):
            continue
        item_id = url.removeprefix("/item/").strip("/")
        rows[item_id] = ExportRow(
            warranty_expires=parse_date(row.get("HB.warranty_expires")),
            lifetime_warranty=(row.get("HB.lifetime_warranty") or "").lower() == "true",
            purchase_date=parse_date(row.get("HB.purchase_date")),
            manufacturer=row.get("HB.manufacturer") or None,
            model_number=row.get("HB.model_number") or None,
            serial_number=row.get("HB.serial_number") or None,
            fields={
                key.removeprefix("HB.field."): value
                for key, value in row.items()
                if key and key.startswith("HB.field.") and value
            },
        )
    return rows


def _num(value: float) -> float | int:
    return int(value) if float(value).is_integer() else value


@dataclass(slots=True)
class HomeboxData:
    """Everything the coordinator knows about the inventory."""

    statistics: dict[str, Any]
    items: dict[str, Item]
    locations: dict[str, Location]
    tags: dict[str, str]  # id -> name
    maintenance: list[MaintenanceEntry]
    tracked: set[str]  # item ids tracked for stock

    def items_in_location(self, location_id: str) -> list[Item]:
        """Items in a location including all nested sub-locations."""
        ids = {location_id} | {
            loc.id
            for loc in self.locations.values()
            if location_id in _ancestors(loc, self.locations)
        }
        return [i for i in self.items.values() if i.location_id in ids]


def _ancestors(loc: Location, locations: dict[str, Location]) -> set[str]:
    seen: set[str] = set()
    parent = loc.parent_id
    while parent and parent not in seen:
        seen.add(parent)
        parent = locations[parent].parent_id if parent in locations else None
    return seen
