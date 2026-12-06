# Homebox Plus for Home Assistant

Author: [MarshyMadness](https://github.com/Marshy-Madness)

A [Homebox](https://github.com/sysadminsmedia/homebox) integration for Home Assistant. Besides inventory totals, it adds stock tracking, a shopping list, NFC/QR "use one" scanning, maintenance and warranty calendars, voice/LLM tools, and device linking.

Built for the Homebox **entities API (v0.26+ / nightly)** and Home Assistant **2026.8+**.

## Features

| | |
|---|---|
| **Setup** | UI config flow. Sign in with an API key, or with email and password once: HA then creates a long-lived API key named "Home Assistant" and does **not** store your password. Supports re-auth, reconfigure and diagnostics. |
| **Inventory sensors** | Items, locations, tags, total value (in your Homebox currency), items with warranty, and item count per location (includes sub-locations and items inside containers). Optional sensor per tag. |
| **Stock tracking** | Tag items with `Track Stock`. Each one becomes a device placed in the matching HA area, with a **Quantity** number, editable entities for all of its **custom fields** (number, text, switch), a **Low stock** binary sensor, and **Use one / Add one / Restock** buttons. |
| **Shopping list** | A to-do list of everything below its minimum. Ticking an item off restocks it in Homebox. |
| **Maintenance** | A to-do list and a calendar with two-way sync: add, complete, reschedule and delete Homebox maintenance from HA. Sensors for overdue, due today, due this week and next due. |
| **Warranties** | A calendar of expiry dates, a "warranties expiring soon" sensor with a configurable window, and a "next expiry" sensor. |
| **NFC / QR tags** | Scanning an HA tag whose ID matches an item's asset ID (e.g. `000-012`), item ID, or `HA Tag` custom field uses one of that item. |
| **Voice & AI** | LLM conversation agents automatically get `homebox_search_inventory`, `homebox_update_quantity`, `homebox_low_stock` and `homebox_upcoming` tools. For the built-in agent, use the included custom sentences ("where is my drill?", "we used 2 AA batteries", "what's running low?"). |
| **Device linking** | Link any HA device to its Homebox item. The device then shows the item's details (location, warranty, manuals, open maintenance) and a warranty date sensor, and Homebox gets a link back to the HA device. |
| **Area sync** | Creates Homebox locations for your HA areas and can move linked items to their device's area. |
| **Events** | `homebox_plus_low_stock`, `homebox_plus_restocked`, `homebox_plus_quantity_changed`, `homebox_plus_tag_consumed`, for automations. |

## Install

### HACS

1. HACS → ⋮ → *Custom repositories* → add this repository URL as an **Integration**.
2. Install **Homebox Plus** and restart Home Assistant.
3. *Settings → Devices & services → Add integration → Homebox Plus*.

### Manual

Copy `custom_components/homebox_plus` into `<config>/custom_components/` and restart.

## Stock tracking setup

1. In Homebox, add the tag **Track Stock** to consumables (batteries, filters, coffee…). You can rename the tag in the options.
2. Optionally add these **custom fields** to each item:
   - `Min Quantity` (number): the item is *low* when its quantity drops **below** this. Default: 1, configurable.
   - `Restock Quantity` (number): what ticking the item off the shopping list sets the quantity to. Default: the minimum, or +1 if that's not higher than the current quantity.
   - `HA Tag` (text): the ID of an HA NFC/QR tag that should "use one" of this item.

All field names can be changed in the options.

## Services

All services accept an optional `config_entry_id`, which you only need if you run several Homebox servers. Anywhere an `item` is accepted, you can pass the item ID, asset ID (`000-012`), or name (partial names work if they're unique).

| Service | Returns | |
|---|---|---|
| `homebox_plus.search` | ✅ | Text / tag / location search (plural-tolerant) |
| `homebox_plus.get_item` | ✅ | Full item details, path, notes, maintenance |
| `homebox_plus.adjust_quantity` | ✅ | ± quantity (default −1) |
| `homebox_plus.set_quantity` | ✅ | |
| `homebox_plus.create_item` | ✅ | Creates missing tags |
| `homebox_plus.move_item` | ✅ | Location name, `Parent / Child` path, or ID |
| `homebox_plus.add_maintenance` | ✅ | Schedule, or log with `completed_date` |
| `homebox_plus.complete_maintenance` | ✅ | |
| `homebox_plus.delete_maintenance` | | |
| `homebox_plus.lookup_barcode` | ✅ | Checks your inventory, then Homebox's product lookup |
| `homebox_plus.link_device` / `unlink_device` | | Also available in the options menu |
| `homebox_plus.sync_areas` | ✅ | |
| `homebox_plus.refresh` | | |

### Example: low-stock notification

```yaml
automation:
  - alias: Homebox low stock
    triggers:
      - trigger: event
        event_type: homebox_plus_low_stock
    actions:
      - action: notify.mobile_app_phone
        data:
          title: "Running low: {{ trigger.event.data.name }}"
          message: >-
            {{ trigger.event.data.quantity }} left
            (minimum {{ trigger.event.data.min_quantity }}) in
            {{ trigger.event.data.location }}.
```

### Example: script that says where something is

```yaml
script:
  where_is:
    fields:
      thing: { selector: { text: {} } }
    sequence:
      - action: homebox_plus.search
        data: { query: "{{ thing }}", limit: 1 }
        response_variable: result
      - action: persistent_notification.create
        data:
          message: >-
            {% set i = result['items'][0] if result['items'] else none %}
            {{ i.name ~ ' is in ' ~ i.location if i else 'Not found' }}
```

## Voice (built-in Assist agent)

Copy [`custom_sentences/en/homebox.yaml`](custom_sentences/en/homebox.yaml) to `<config>/custom_sentences/en/` and reload *Conversation*. LLM agents such as OpenAI, Anthropic, Google or Ollama don't need this: the tools appear automatically when the agent has the **Assist** API enabled.

## Compared to other Homebox integrations

- API-key auth, so your password is never stored.
- Two-way sync: quantities, maintenance, items, locations and tags can be changed from HA, not just read.
- Stock tracking with a shopping list and events.
- To-do lists and calendars.
- NFC/QR consumption.
- Voice and LLM tools.
- Nested location and container awareness: *"Wood Screws are in the Red Toolbox in the Garage"*.
- Built against the current Homebox entities API.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -r requirements_test.txt ruff
.venv/bin/pytest            # tests use responses recorded from a real Homebox nightly
.venv/bin/ruff check custom_components tests
```
