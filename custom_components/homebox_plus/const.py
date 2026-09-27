"""Constants for the Homebox Plus integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "homebox_plus"
NAME: Final = "Homebox"

CONF_AUTH_METHOD: Final = "auth_method"
AUTH_API_KEY: Final = "api_key"
AUTH_PASSWORD: Final = "password"

# Options
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_TRACK_TAG: Final = "track_tag"
CONF_MIN_QTY_FIELD: Final = "min_quantity_field"
CONF_RESTOCK_QTY_FIELD: Final = "restock_quantity_field"
CONF_NFC_FIELD: Final = "nfc_field"
CONF_DEFAULT_MIN_QTY: Final = "default_min_quantity"
CONF_WARRANTY_DAYS: Final = "warranty_warning_days"
CONF_LOCATION_SENSORS: Final = "location_sensors"
CONF_TAG_SENSORS: Final = "tag_sensors"
CONF_NFC_ENABLED: Final = "nfc_enabled"
CONF_NFC_AMOUNT: Final = "nfc_amount"
CONF_DEVICE_LINKS: Final = "device_links"
CONF_BACKLINK_FIELD: Final = "backlink_field"
CONF_HA_URL: Final = "ha_url"

DEFAULT_SCAN_INTERVAL: Final = 300
DEFAULT_TRACK_TAG: Final = "Track Stock"
DEFAULT_MIN_QTY_FIELD: Final = "Min Quantity"
DEFAULT_RESTOCK_QTY_FIELD: Final = "Restock Quantity"
DEFAULT_NFC_FIELD: Final = "HA Tag"
DEFAULT_BACKLINK_FIELD: Final = "Home Assistant"
DEFAULT_MIN_QTY: Final = 1
DEFAULT_WARRANTY_DAYS: Final = 30
DEFAULT_NFC_AMOUNT: Final = 1

API_KEY_NAME: Final = "Home Assistant"
API_KEY_EXPIRY: Final = "2099-12-31T00:00:00Z"

# Heavier data (CSV export for warranty + text custom fields) is refreshed less often.
EXPORT_REFRESH: Final = timedelta(minutes=30)

# Events
EVENT_LOW_STOCK: Final = f"{DOMAIN}_low_stock"
EVENT_RESTOCKED: Final = f"{DOMAIN}_restocked"
EVENT_QUANTITY_CHANGED: Final = f"{DOMAIN}_quantity_changed"
EVENT_TAG_CONSUMED: Final = f"{DOMAIN}_tag_consumed"

# Services
SERVICE_SEARCH: Final = "search"
SERVICE_GET_ITEM: Final = "get_item"
SERVICE_ADJUST_QUANTITY: Final = "adjust_quantity"
SERVICE_SET_QUANTITY: Final = "set_quantity"
SERVICE_CREATE_ITEM: Final = "create_item"
SERVICE_MOVE_ITEM: Final = "move_item"
SERVICE_ADD_MAINTENANCE: Final = "add_maintenance"
SERVICE_COMPLETE_MAINTENANCE: Final = "complete_maintenance"
SERVICE_DELETE_MAINTENANCE: Final = "delete_maintenance"
SERVICE_LOOKUP_BARCODE: Final = "lookup_barcode"
SERVICE_LINK_DEVICE: Final = "link_device"
SERVICE_UNLINK_DEVICE: Final = "unlink_device"
SERVICE_SYNC_AREAS: Final = "sync_areas"
SERVICE_REFRESH: Final = "refresh"

ATTR_CONFIG_ENTRY: Final = "config_entry_id"
ATTR_ITEM: Final = "item"
ATTR_QUERY: Final = "query"
ATTR_TAG: Final = "tag"
ATTR_LOCATION: Final = "location"
ATTR_LIMIT: Final = "limit"
ATTR_AMOUNT: Final = "amount"
ATTR_QUANTITY: Final = "quantity"
ATTR_NAME: Final = "name"
ATTR_DESCRIPTION: Final = "description"
ATTR_TAGS: Final = "tags"
ATTR_SCHEDULED_DATE: Final = "scheduled_date"
ATTR_COMPLETED_DATE: Final = "completed_date"
ATTR_COST: Final = "cost"
ATTR_ENTRY_ID: Final = "maintenance_id"
ATTR_BARCODE: Final = "barcode"
ATTR_DEVICE_ID: Final = "device_id"
ATTR_MOVE_ITEMS: Final = "move_linked_items"
