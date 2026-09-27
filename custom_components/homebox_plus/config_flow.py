"""Config flow for Homebox Plus."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_API_KEY,
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import voluptuous as vol

from .api import HomeboxAuthError, HomeboxClient, HomeboxError, normalize_url
from .const import (
    AUTH_API_KEY,
    AUTH_PASSWORD,
    CONF_AUTH_METHOD,
    CONF_BACKLINK_FIELD,
    CONF_DEFAULT_MIN_QTY,
    CONF_DEVICE_LINKS,
    CONF_LOCATION_SENSORS,
    CONF_MIN_QTY_FIELD,
    CONF_NFC_AMOUNT,
    CONF_NFC_ENABLED,
    CONF_NFC_FIELD,
    CONF_RESTOCK_QTY_FIELD,
    CONF_SCAN_INTERVAL,
    CONF_TAG_SENSORS,
    CONF_TRACK_TAG,
    CONF_WARRANTY_DAYS,
    DEFAULT_BACKLINK_FIELD,
    DEFAULT_MIN_QTY,
    DEFAULT_MIN_QTY_FIELD,
    DEFAULT_NFC_AMOUNT,
    DEFAULT_NFC_FIELD,
    DEFAULT_RESTOCK_QTY_FIELD,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TRACK_TAG,
    DEFAULT_WARRANTY_DAYS,
    DOMAIN,
    NAME,
)

_LOGGER = logging.getLogger(__name__)

TEXT = selector.TextSelector()
PASSWORD = selector.TextSelector(
    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.URL)
        ),
        vol.Required(CONF_AUTH_METHOD, default=AUTH_API_KEY): selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[AUTH_API_KEY, AUTH_PASSWORD],
                translation_key="auth_method",
                mode=selector.SelectSelectorMode.LIST,
            )
        ),
        vol.Required(CONF_VERIFY_SSL, default=True): bool,
    }
)
STEP_API_KEY_SCHEMA = vol.Schema({vol.Required(CONF_API_KEY): PASSWORD})
STEP_PASSWORD_SCHEMA = vol.Schema(
    {vol.Required(CONF_USERNAME): TEXT, vol.Required(CONF_PASSWORD): PASSWORD}
)


async def _validate(
    hass, url: str, verify_ssl: bool, user_input: dict[str, Any]
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Return (api_key, user, group). Password logins are exchanged for an API key."""
    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    client = HomeboxClient(session, url, verify_ssl=verify_ssl)
    if CONF_API_KEY in user_input:
        api_key = user_input[CONF_API_KEY].strip()
        client = HomeboxClient(session, url, api_key, verify_ssl)
    else:
        await client.login(user_input[CONF_USERNAME], user_input[CONF_PASSWORD])
        api_key = await client.create_api_key()
        await client.logout()
        client = HomeboxClient(session, url, api_key, verify_ssl)
    user = await client.get_self()
    group = await client.get_group()
    return api_key, user, group


class HomeboxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Homebox."""

    VERSION = 1

    def __init__(self) -> None:
        self._url: str = ""
        self._verify_ssl = True

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> HomeboxOptionsFlow:  # type: ignore[no-untyped-def]
        return HomeboxOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._url = normalize_url(user_input[CONF_URL])
            self._verify_ssl = user_input[CONF_VERIFY_SSL]
            session = async_get_clientsession(self.hass, verify_ssl=self._verify_ssl)
            try:
                await HomeboxClient(session, self._url, verify_ssl=self._verify_ssl).get_status()
            except HomeboxError:
                errors["base"] = "cannot_connect"
            else:
                if user_input[CONF_AUTH_METHOD] == AUTH_PASSWORD:
                    return await self.async_step_password()
                return await self.async_step_api_key()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_api_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._credentials_step("api_key", STEP_API_KEY_SCHEMA, user_input)

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._credentials_step("password", STEP_PASSWORD_SCHEMA, user_input)

    async def _credentials_step(
        self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                api_key, user, group = await _validate(
                    self.hass, self._url, self._verify_ssl, user_input
                )
            except HomeboxAuthError:
                errors["base"] = "invalid_auth"
            except HomeboxError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected error validating Homebox credentials")
                errors["base"] = "unknown"
            else:
                data = {
                    CONF_URL: self._url,
                    CONF_VERIFY_SSL: self._verify_ssl,
                    CONF_API_KEY: api_key,
                }
                unique_id = group.get("id") or user.get("defaultGroupId") or user["id"]
                await self.async_set_unique_id(unique_id)
                if self.source == "reauth":
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(), data_updates=data
                    )
                if self.source == "reconfigure":
                    self._abort_if_unique_id_mismatch(reason="wrong_account")
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data_updates=data
                    )
                self._abort_if_unique_id_configured(updates={CONF_URL: self._url})
                return self.async_create_entry(title=group.get("name") or NAME, data=data)
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
            description_placeholders={"url": self._url},
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        self._url = entry_data[CONF_URL]
        self._verify_ssl = entry_data.get(CONF_VERIFY_SSL, True)
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="reauth_confirm",
            menu_options=["api_key", "password"],
            description_placeholders={"url": self._url},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=self.add_suggested_values_to_schema(
                    STEP_USER_SCHEMA,
                    {
                        CONF_URL: entry.data[CONF_URL],
                        CONF_VERIFY_SSL: entry.data.get(CONF_VERIFY_SSL, True),
                    },
                ),
            )
        return await self.async_step_user(user_input)


def _number(lo: float, hi: float, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=lo, max=hi, step=1, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


class HomeboxOptionsFlow(OptionsFlowWithReload):
    """Options: behaviour settings and Home Assistant device links."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        menu = ["settings", "link_device"]
        if self.config_entry.options.get(CONF_DEVICE_LINKS):
            menu.append("unlink_device")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={**self.config_entry.options, **user_input})
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(_number(30, 86400, "s"), vol.Coerce(int)),
                vol.Required(
                    CONF_TRACK_TAG, default=opts.get(CONF_TRACK_TAG, DEFAULT_TRACK_TAG)
                ): TEXT,
                vol.Required(
                    CONF_MIN_QTY_FIELD,
                    default=opts.get(CONF_MIN_QTY_FIELD, DEFAULT_MIN_QTY_FIELD),
                ): TEXT,
                vol.Required(
                    CONF_DEFAULT_MIN_QTY,
                    default=opts.get(CONF_DEFAULT_MIN_QTY, DEFAULT_MIN_QTY),
                ): _number(0, 100000),
                vol.Required(
                    CONF_RESTOCK_QTY_FIELD,
                    default=opts.get(CONF_RESTOCK_QTY_FIELD, DEFAULT_RESTOCK_QTY_FIELD),
                ): TEXT,
                vol.Required(
                    CONF_WARRANTY_DAYS,
                    default=opts.get(CONF_WARRANTY_DAYS, DEFAULT_WARRANTY_DAYS),
                ): vol.All(_number(1, 3650, "d"), vol.Coerce(int)),
                vol.Required(CONF_NFC_ENABLED, default=opts.get(CONF_NFC_ENABLED, True)): bool,
                vol.Required(
                    CONF_NFC_FIELD, default=opts.get(CONF_NFC_FIELD, DEFAULT_NFC_FIELD)
                ): TEXT,
                vol.Required(
                    CONF_NFC_AMOUNT, default=opts.get(CONF_NFC_AMOUNT, DEFAULT_NFC_AMOUNT)
                ): _number(0, 1000),
                vol.Required(
                    CONF_BACKLINK_FIELD,
                    default=opts.get(CONF_BACKLINK_FIELD, DEFAULT_BACKLINK_FIELD),
                ): TEXT,
                vol.Required(
                    CONF_LOCATION_SENSORS, default=opts.get(CONF_LOCATION_SENSORS, True)
                ): bool,
                vol.Required(CONF_TAG_SENSORS, default=opts.get(CONF_TAG_SENSORS, False)): bool,
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    async def async_step_link_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        coordinator = self.config_entry.runtime_data
        errors: dict[str, str] = {}
        if user_input is not None:
            from .services import async_link_device  # noqa: PLC0415

            try:
                await async_link_device(
                    self.hass,
                    coordinator,
                    user_input["device_id"],
                    user_input["item"],
                    user_input.get("backlink", True),
                    reload=False,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Could not link device: %s", err)
                errors["base"] = "link_failed"
            else:
                links = dict(self.config_entry.options.get(CONF_DEVICE_LINKS, {}))
                links[user_input["device_id"]] = user_input["item"]
                return self.async_create_entry(
                    data={**self.config_entry.options, CONF_DEVICE_LINKS: links}
                )
        items = sorted(
            (i for i in coordinator.data.items.values() if not i.archived),
            key=lambda i: i.name.casefold(),
        )
        options = [
            selector.SelectOptionDict(
                value=i.id,
                label=" · ".join(p for p in (i.name, i.asset_id, i.location_name) if p),
            )
            for i in items
        ]
        schema = vol.Schema(
            {
                vol.Required("device_id"): selector.DeviceSelector(),
                vol.Required("item"): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options, mode=selector.SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Required("backlink", default=True): bool,
            }
        )
        return self.async_show_form(step_id="link_device", data_schema=schema, errors=errors)

    async def async_step_unlink_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        links: dict[str, str] = dict(self.config_entry.options.get(CONF_DEVICE_LINKS, {}))
        if user_input is not None:
            for device_id in user_input["devices"]:
                links.pop(device_id, None)
            return self.async_create_entry(
                data={**self.config_entry.options, CONF_DEVICE_LINKS: links}
            )
        coordinator = self.config_entry.runtime_data
        dev_reg = dr.async_get(self.hass)
        options = []
        for device_id, item_id in links.items():
            device = dev_reg.async_get(device_id)
            item = coordinator.data.items.get(item_id)
            dev_name = (device.name_by_user or device.name) if device else device_id
            options.append(
                selector.SelectOptionDict(
                    value=device_id,
                    label=f"{dev_name} → {item.name if item else item_id}",
                )
            )
        schema = vol.Schema(
            {
                vol.Required("devices"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, multiple=True)
                )
            }
        )
        return self.async_show_form(step_id="unlink_device", data_schema=schema)
