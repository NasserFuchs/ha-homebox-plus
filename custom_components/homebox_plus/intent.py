"""Intent handlers for Homebox Plus (used by custom sentences with the built-in agent)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, intent
import voluptuous as vol

from .const import DOMAIN
from .coordinator import HomeboxCoordinator
from .models import Item

INTENT_FIND = "HomeboxFindItem"
INTENT_COUNT = "HomeboxItemCount"
INTENT_USE = "HomeboxUseItem"
INTENT_ADD = "HomeboxAddItem"
INTENT_LOW = "HomeboxLowStock"


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _coordinators(hass: HomeAssistant) -> list[HomeboxCoordinator]:
    return [
        e.runtime_data
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED and e.runtime_data.data is not None
    ]


def _find(hass: HomeAssistant, query: str) -> tuple[HomeboxCoordinator, list[Item]] | None:
    for c in _coordinators(hass):
        if items := c.search(query, limit=5):
            return c, items
    return None


def _is(name: str) -> str:
    return "are" if name.endswith("s") and not name.endswith("ss") else "is"


def _where(item: Item) -> str:
    if item.parent_name and item.parent_name != item.location_name:
        return f"in the {item.parent_name} in the {item.location_name}"
    if item.location_name:
        return f"in the {item.location_name}"
    return "somewhere without a location"


class FindItemHandler(intent.IntentHandler):
    intent_type = INTENT_FIND
    description = "Tells where an item from the Homebox inventory is stored"
    slot_schema = {vol.Required("item"): cv.string}

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        query = self.async_validate_slots(intent_obj.slots)["item"]["value"]
        response = intent_obj.create_response()
        found = _find(intent_obj.hass, query)
        if not found:
            response.async_set_speech(f"I couldn't find {query} in Homebox.")
            return response
        _, items = found
        first = items[0]
        speech = f"{first.name} {_is(first.name)} {_where(first)}."
        if len(items) > 1:
            others = ", ".join(f"{i.name} {_where(i)}" for i in items[1:3])
            speech += f" I also found {others}."
        response.async_set_speech(speech)
        return response


class ItemCountHandler(intent.IntentHandler):
    intent_type = INTENT_COUNT
    description = "Tells how many of an item there are in the Homebox inventory"
    slot_schema = {vol.Required("item"): cv.string}

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        query = self.async_validate_slots(intent_obj.slots)["item"]["value"]
        response = intent_obj.create_response()
        found = _find(intent_obj.hass, query)
        if not found:
            response.async_set_speech(f"I couldn't find {query} in Homebox.")
            return response
        _, items = found
        total = (
            sum(i.quantity for i in items if query.casefold() in i.name.casefold())
            or items[0].quantity
        )
        response.async_set_speech(f"You have {_fmt(total)} {items[0].name}.")
        return response


class _ChangeHandler(intent.IntentHandler):
    sign = -1
    slot_schema = {
        vol.Required("item"): cv.string,
        vol.Optional("amount"): vol.Coerce(float),
    }

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        slots = self.async_validate_slots(intent_obj.slots)
        query = slots["item"]["value"]
        amount = slots.get("amount", {}).get("value", 1)
        response = intent_obj.create_response()
        for c in _coordinators(intent_obj.hass):
            try:
                item = await c.async_resolve_item(query)
            except HomeAssistantError:
                continue
            updated = await c.async_adjust_quantity(item, self.sign * amount)
            speech = f"You now have {_fmt(updated.quantity)} {updated.name}."
            if updated.id in c.data.tracked and c.is_low(updated):
                speech += " That's running low."
            response.async_set_speech(speech)
            return response
        response.async_set_speech(f"I couldn't find {query} in Homebox.")
        return response


class UseItemHandler(_ChangeHandler):
    intent_type = INTENT_USE
    description = "Decreases the quantity of a Homebox item when it is used up"
    sign = -1


class AddItemHandler(_ChangeHandler):
    intent_type = INTENT_ADD
    description = "Increases the quantity of a Homebox item after buying more"
    sign = 1


class LowStockHandler(intent.IntentHandler):
    intent_type = INTENT_LOW
    description = "Lists Homebox items that are running low"

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        response = intent_obj.create_response()
        low = [i.name for c in _coordinators(intent_obj.hass) for i in c.low_stock_items()]
        if not low:
            response.async_set_speech("Nothing is running low.")
        elif len(low) == 1:
            response.async_set_speech(f"You're low on {low[0]}.")
        else:
            response.async_set_speech(f"You're low on {', '.join(low[:-1])} and {low[-1]}.")
        return response


async def async_setup_intents(hass: HomeAssistant) -> None:
    """Called by the intent integration for every integration with an intent platform."""
    for handler in (
        FindItemHandler(),
        ItemCountHandler(),
        UseItemHandler(),
        AddItemHandler(),
        LowStockHandler(),
    ):
        intent.async_register(hass, handler)
