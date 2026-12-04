"""Config flow for BetterDisplay."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    AreaSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import BetterDisplayClient, BetterDisplayError
from .const import (
    CONF_DISPLAYS,
    CONF_EXCLUDED,
    CONF_NEW_DISPLAYS,
    CONF_TOKEN,
    DEFAULT_NEW_DISPLAYS,
    DEFAULT_PORT,
    DOMAIN,
    NEW_DISPLAYS_ADD,
    NEW_DISPLAYS_ASK,
)
from .discovery import flow_unique_id, ignored_entry
from .identity import make_record, match_displays

CONF_AREA_ID = "area_id"

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME): str,
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Optional(CONF_TOKEN): str,
    }
)


class BetterDisplayConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BetterDisplayOptionsFlow(config_entry)

    async def async_step_integration_discovery(self, discovery_info: dict[str, str]) -> Any:
        """A new display was connected and the user wants to be asked about it."""
        entry = self.hass.config_entries.async_get_entry(discovery_info["entry_id"])
        if entry is None:
            return self.async_abort(reason="not_connected")
        await self.async_set_unique_id(flow_unique_id(entry, discovery_info["key"]))
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info["name"]}
        return await self.async_step_discovery_confirm()

    # The display's card opens on two buttons: Identify, or Continue to name it.
    async def async_step_discovery_confirm(self, user_input: None = None) -> Any:
        return self._discovery_menu("discovery_confirm")

    async def async_step_discovery_failed(self, user_input: None = None) -> Any:
        return self._discovery_menu("discovery_failed")

    def _discovery_menu(self, step_id: str) -> Any:
        return self.async_show_menu(
            step_id=step_id,
            menu_options=["identify", "details"],
            description_placeholders={"name": self._discovery["name"]},
        )

    async def async_step_identify(self, user_input: None = None) -> Any:
        coordinator = self.hass.data.get(DOMAIN, {}).get(self._discovery["entry_id"])
        display = coordinator and coordinator.pending.get(self._discovery["key"])
        if not display:
            return self.async_abort(reason="not_connected")
        if await self._identify(coordinator.client, display["tagID"]):
            return await self.async_step_discovery_confirm()
        return await self.async_step_discovery_failed()

    async def async_step_details(self, user_input: dict[str, Any] | None = None) -> Any:
        placeholders = {"name": self._discovery["name"]}
        if user_input is None:
            schema = vol.Schema(
                {
                    vol.Optional(CONF_NAME, default=self._discovery["name"]): str,
                    vol.Optional(CONF_AREA_ID): AreaSelector(),
                }
            )
            return self.async_show_form(
                step_id="details", data_schema=schema, description_placeholders=placeholders
            )
        # The display joins the existing BetterDisplay entry, so no entry is created here.
        coordinator = self.hass.data.get(DOMAIN, {}).get(self._discovery["entry_id"])
        name = user_input.get(CONF_NAME, "").strip() or self._discovery["name"]
        if coordinator is None or not await coordinator.async_add_display(
            self._discovery["key"], name, user_input.get(CONF_AREA_ID)
        ):
            return self.async_abort(reason="not_connected")
        return self.async_abort(reason="display_added", description_placeholders={"name": name})

    @staticmethod
    async def _identify(client: BetterDisplayClient, tag_id: str) -> bool:
        try:
            await client.identify(tag_id)
        except BetterDisplayError:
            return False
        return True

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            client = BetterDisplayClient(
                session, user_input[CONF_HOST], user_input[CONF_PORT], user_input.get(CONF_TOKEN)
            )
            try:
                displays = await client.list_displays()
            except BetterDisplayError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(f"{user_input[CONF_HOST]}:{user_input[CONF_PORT]}")
                self._abort_if_unique_id_configured()
                # The name is only the entry's title, which Home Assistant lets you rename.
                data = dict(user_input)
                title = data.pop(CONF_NAME, "").strip() or "BetterDisplay"
                self._title, self._data, self._client = title, data, client
                # Keyed as the coordinator will key them on its first poll.
                self._found = match_displays({}, displays)
                if not self._found:
                    return self.async_create_entry(title=title, data=data)
                return await self.async_step_choose()

        # Keep what was typed when the form is shown again after an error.
        schema = self.add_suggested_values_to_schema(STEP_USER_SCHEMA, user_input)
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    # An "Identify" button for each connected display, then Continue to the tick list.
    async def async_step_choose(self, user_input: None = None) -> Any:
        return self._choose_menu("choose")

    async def async_step_choose_failed(self, user_input: None = None) -> Any:
        return self._choose_menu("choose_failed")

    def _choose_menu(self, step_id: str) -> Any:
        options = {
            f"identify_{index}": f"Identify {label}"
            for index, label in enumerate(self._labels().values())
        }
        return self.async_show_menu(step_id=step_id, menu_options={**options, "displays": "Continue"})

    def __getattr__(self, attribute: str) -> Any:
        """Provide the `async_step_identify_<n>` step behind each display's button."""
        prefix, _, index = attribute.rpartition("_")
        if prefix != "async_step_identify" or not index.isdigit():
            raise AttributeError(attribute)

        async def identify(user_input: None = None) -> Any:
            display = list(self._found.values())[int(index)]
            if await self._identify(self._client, display["tagID"]):
                return await self.async_step_choose()
            return await self.async_step_choose_failed()

        return identify

    def _names(self) -> dict[str, str]:
        return {key: make_record(display)["name"] for key, display in self._found.items()}

    def _labels(self) -> dict[str, str]:
        """Display names, told apart by tag where two are the same."""
        names = self._names()
        return {
            key: f"{name} (tag {self._found[key]['tagID']})"
            if list(names.values()).count(name) > 1
            else name
            for key, name in names.items()
        }

    async def async_step_displays(self, user_input: dict[str, Any] | None = None) -> Any:
        """Choose which of the connected displays to add."""
        names = self._names()
        if user_input is None:
            options = [
                SelectOptionDict(value=key, label=label) for key, label in self._labels().items()
            ]
            schema = vol.Schema(
                {
                    vol.Optional(CONF_DISPLAYS): SelectSelector(
                        SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST)
                    )
                }
            )
            ticked = [key for key in names if ignored_entry(self.hass, f"display:{key}") is None]
            return self.async_show_form(
                step_id="displays",
                data_schema=self.add_suggested_values_to_schema(schema, {CONF_DISPLAYS: ticked}),
            )
        # With every box unticked the field may be left out altogether.
        chosen = user_input.get(CONF_DISPLAYS, [])
        for key in chosen:
            # Ticking a display that was ignored before takes it off the ignored list.
            if ignored := ignored_entry(self.hass, f"display:{key}"):
                await self.hass.config_entries.async_remove(ignored.entry_id)
        excluded = [{"key": key, "name": name} for key, name in names.items() if key not in chosen]
        data = {**self._data, CONF_EXCLUDED: excluded} if excluded else self._data
        return self.async_create_entry(title=self._title, data=data)


class BetterDisplayOptionsFlow(OptionsFlow):
    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NEW_DISPLAYS,
                    default=self._entry.options.get(CONF_NEW_DISPLAYS, DEFAULT_NEW_DISPLAYS),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[NEW_DISPLAYS_ADD, NEW_DISPLAYS_ASK],
                        mode=SelectSelectorMode.LIST,
                        translation_key=CONF_NEW_DISPLAYS,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
