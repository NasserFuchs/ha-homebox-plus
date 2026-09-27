"""LLM tools so conversation agents can query and update the Homebox inventory."""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.llm import LLMTools
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.llm import LLM_API_ASSIST, LLMContext, Tool, ToolInput
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType
import voluptuous as vol

from .const import DOMAIN
from .coordinator import HomeboxCoordinator

PROMPT = (
    "The household keeps a home inventory in Homebox. Use the homebox tools to answer "
    "questions about where things are, how many of something there are, what is running "
    "low, and upcoming maintenance or warranty expiries. When the user says they used up, "
    "bought or restocked something, update its quantity."
)


def _coordinators(hass: HomeAssistant) -> list[HomeboxCoordinator]:
    return [
        e.runtime_data
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
    ]


class _HomeboxTool(Tool):
    def __init__(self, coordinators: list[HomeboxCoordinator]) -> None:
        self.coordinators = coordinators

    async def _resolve(self, ref: str):  # type: ignore[no-untyped-def]
        errors = []
        for c in self.coordinators:
            try:
                return c, await c.async_resolve_item(ref)
            except HomeAssistantError as err:
                errors.append(str(err))
        raise HomeAssistantError("; ".join(errors))


class SearchInventoryTool(_HomeboxTool):
    name = "homebox_search_inventory"
    description = (
        "Search the Homebox home inventory. Returns matching items with their location, "
        "container, quantity and tags. Use for 'where is my drill', 'do we have AA "
        "batteries', 'what is in the garage'."
    )
    parameters = vol.Schema(
        {
            vol.Optional("query", description="Words to search for, e.g. 'drill'"): str,
            vol.Optional("location", description="Only items in this location"): str,
            vol.Optional("tag", description="Only items with this tag"): str,
        }
    )

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> JsonObjectType:
        args = self.parameters(tool_input.tool_args)
        results: list[dict[str, Any]] = []
        for c in self.coordinators:
            for item in c.search(
                args.get("query"), args.get("tag"), args.get("location"), limit=20
            ):
                data = item.as_dict()
                data.pop("fields", None)
                data.pop("id", None)
                results.append(data)
        return {"success": True, "count": len(results), "items": results}


class UpdateQuantityTool(_HomeboxTool):
    name = "homebox_update_quantity"
    description = (
        "Change how many of an item the household has in Homebox. Use 'change' for "
        "relative updates (-1 when one is used up, +6 when a 6-pack was bought) or "
        "'quantity' to set an exact count."
    )
    parameters = vol.Schema(
        {
            vol.Required("item", description="Item name or asset ID"): str,
            vol.Optional("change", description="Relative change, e.g. -1 or 4"): vol.Coerce(float),
            vol.Optional("quantity", description="New absolute quantity"): vol.Coerce(float),
        }
    )

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> JsonObjectType:
        args = self.parameters(tool_input.tool_args)
        try:
            c, item = await self._resolve(args["item"])
        except HomeAssistantError as err:
            return {"success": False, "error": str(err)}
        before = item.quantity
        if "quantity" in args:
            updated = await c.async_set_quantity(item, args["quantity"])
        else:
            updated = await c.async_adjust_quantity(item, args.get("change", -1))
        return {
            "success": True,
            "item": updated.name,
            "old_quantity": before,
            "quantity": updated.quantity,
            "low_stock": c.is_low(updated) if updated.id in c.data.tracked else None,
        }


class LowStockTool(_HomeboxTool):
    name = "homebox_low_stock"
    description = "List household supplies that are running low and need to be bought."

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> JsonObjectType:
        items = [
            {
                "name": i.name,
                "quantity": i.quantity,
                "min_quantity": c.min_quantity(i),
                "location": i.location_name,
            }
            for c in self.coordinators
            for i in c.low_stock_items()
        ]
        return {"success": True, "items": items}


class UpcomingTool(_HomeboxTool):
    name = "homebox_upcoming"
    description = (
        "List overdue and upcoming maintenance tasks and warranties that expire soon "
        "for items in the Homebox inventory."
    )
    parameters = vol.Schema(
        {vol.Optional("days", default=30, description="How far ahead to look"): vol.Coerce(int)}
    )

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> JsonObjectType:
        days = self.parameters(tool_input.tool_args)["days"]
        today = dt_util.now().date()
        horizon = today.toordinal() + days
        maintenance = []
        warranties = []
        for c in self.coordinators:
            for m in c.data.maintenance:
                if m.completed or not m.scheduled_date:
                    continue
                if m.scheduled_date.toordinal() <= horizon:
                    maintenance.append({**m.as_dict(), "overdue": m.scheduled_date < today})
            for i in c.data.items.values():
                if (
                    i.warranty_expires
                    and not i.archived
                    and today <= i.warranty_expires
                    and i.warranty_expires.toordinal() <= horizon
                ):
                    warranties.append({"item": i.name, "expires": i.warranty_expires.isoformat()})
        maintenance.sort(key=lambda m: m["scheduled_date"])
        warranties.sort(key=lambda w: w["expires"])
        return {"success": True, "maintenance": maintenance, "warranties": warranties}


@callback
def async_get_tools(hass: HomeAssistant, llm_context: LLMContext, api_id: str) -> LLMTools | None:
    if api_id != LLM_API_ASSIST:
        return None
    coordinators = [c for c in _coordinators(hass) if c.data is not None]
    if not coordinators:
        return None
    return LLMTools(
        tools=[
            SearchInventoryTool(coordinators),
            UpdateQuantityTool(coordinators),
            LowStockTool(coordinators),
            UpcomingTool(coordinators),
        ],
        prompt=PROMPT,
    )
