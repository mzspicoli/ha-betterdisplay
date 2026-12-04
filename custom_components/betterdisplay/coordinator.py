"""DataUpdateCoordinator for BetterDisplay."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import BetterDisplayClient, BetterDisplayError
from .const import (
    CONF_DISPLAYS,
    CONF_EXCLUDED,
    CONF_NEW_DISPLAYS,
    DEFAULT_NEW_DISPLAYS,
    DOMAIN,
    INPUT_PROBE_ATTEMPTS,
    NEW_DISPLAYS_ADD,
    RECONNECT_CHECK_SECONDS,
    RECONNECT_CHECKS,
    UPDATE_INTERVAL_SECONDS,
)
from .discovery import async_announce, async_ignore, async_withdraw, is_ignored
from .identity import make_record, match_displays, new_key, uuid_of
from .migration import async_rekey, legacy_records

_LOGGER = logging.getLogger(__name__)


class BetterDisplayCoordinator(DataUpdateCoordinator[dict[str, dict]]):
    """Polls the connected displays. `data` holds only those that answered, by key."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: BetterDisplayClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_SECONDS),
        )
        self.entry = entry
        self.client = client
        # Displays that have been added to Home Assistant, connected or not.
        self._first_run = CONF_DISPLAYS not in entry.data
        self.displays: dict[str, dict] = (
            legacy_records(hass, entry) if self._first_run else deepcopy(entry.data[CONF_DISPLAYS])
        )
        self._excluded: dict[str, str] = {
            item["key"]: item["name"] for item in entry.data.get(CONF_EXCLUDED, [])
        }
        # Connected displays waiting for the user to add them from the "Discovered" list.
        self.pending: dict[str, dict] = {}
        self._announced: set[str] = set()
        # What follows describes one connection of a display, and is dropped when it ends.
        self._connections: dict[str, tuple] = {}
        self.input_sources: dict[str, dict[str, str]] = {}
        # Displays whose inputs came from their DDC capabilities, switched with raw DDC.
        self.ddc_input_displays: set[str] = set()
        # Displays that report a hardwareBacklight value but ignore writes to it.
        self.backlight_unsupported: set[str] = set()
        self._input_probes: dict[str, int] = {}
        self._failing: set[str] = set()
        # Stops two switches turned off together from taking the last two screens.
        self._connection_lock = asyncio.Lock()
        # Displays just reconnected from here, each with a token for its latest reconnect.
        self._reconnecting: dict[str, object] = {}

    async def _async_update_data(self) -> dict[str, dict]:
        try:
            matched = match_displays(self.displays, await self.client.list_displays())
            adding = (
                self._first_run
                or self.entry.options.get(CONF_NEW_DISPLAYS, DEFAULT_NEW_DISPLAYS) == NEW_DISPLAYS_ADD
            )
            wanted = {
                key: display
                for key, display in matched.items()
                if key in self.displays
                or (adding and key not in self._excluded and not is_ignored(self.hass, self.entry, key))
            }

            results: dict[str, dict] = {}
            errors: dict[str, BetterDisplayError] = {}
            for key, display in wanted.items():
                self._track_connection(key, display)
                try:
                    results[key] = await self._read_display(key, display)
                except BetterDisplayError as err:
                    errors[key] = err

            # A display unplugged mid-poll fails some reads and answers "not available"
            # to others, so ask again which ones are still there before trusting any.
            present = {display["tagID"] for display in await self.client.list_displays()}
        except BetterDisplayError as err:
            raise UpdateFailed(str(err)) from err

        matched = {k: d for k, d in matched.items() if d["tagID"] in present}
        results = {k: d for k, d in results.items() if k in matched}
        errors = {k: e for k, e in errors.items() if k in matched}
        for key in set(self._connections) - set(matched):
            self._forget_connection(key)
        if errors and not results:
            raise UpdateFailed(str(next(iter(errors.values()))))
        for key, err in errors.items():
            if key not in self._failing:
                _LOGGER.warning("Could not read display %s: %s", wanted[key].get("name", key), err)
        self._failing = set(errors)

        # Worked out before `_remember` re-keys any legacy record.
        pending = {} if adding else {k: d for k, d in matched.items() if k not in self.displays}
        results = self._remember(results)
        self._update_pending(pending)
        self._first_run = False
        self._save()
        return results

    def _track_connection(self, key: str, display: dict) -> None:
        # Also catches a move to another port that no poll saw as a disconnect.
        connection = (display["tagID"], display.get("registryLocation"))
        if self._connections.get(key) != connection:
            self._forget_connection(key)
        self._connections[key] = connection

    def _forget_connection(self, key: str) -> None:
        self._connections.pop(key, None)
        self.input_sources.pop(key, None)
        self._input_probes.pop(key, None)
        self.ddc_input_displays.discard(key)
        self.backlight_unsupported.discard(key)

    async def _read_display(self, key: str, display: dict) -> dict:
        tag_id = display["tagID"]
        connected = await self.client.get_connected(tag_id)
        if connected is False:
            # Disconnected in software: it answers nothing else until reconnected.
            self._forget_connection(key)
            unread = dict.fromkeys(("brightness", "backlight", "volume", "mute", "input"))
            return {**display, **unread, "connected": False}
        await self._probe_inputs(key, tag_id)
        return {
            **display,
            "connected": connected,
            "brightness": await self.client.get_brightness(tag_id),
            "backlight": await self.client.get_backlight(tag_id),
            "volume": await self.client.get_volume(tag_id),
            "mute": await self.client.get_mute(tag_id),
            "input": await self.client.get_ddc_input(tag_id)
            if key in self.ddc_input_displays
            else None,
        }

    async def _probe_inputs(self, key: str, tag_id: str) -> None:
        """Find a display's inputs, which don't change while it stays connected.

        DDC can take a while to answer after a display is plugged in, so a missing
        capabilities string is asked for a few more times before giving up.
        """
        attempts = self._input_probes.get(key, 0)
        if key in self.ddc_input_displays or attempts >= INPUT_PROBE_ATTEMPTS:
            return
        # Prefer what the monitor advertises; BetterDisplay's own list is a
        # generic catalogue and some monitors reject changeInputSource.
        sources = await self.client.list_ddc_inputs(tag_id)
        if sources:
            self.ddc_input_displays.add(key)
        elif key in self._reconnecting:
            # DDC may not be answering yet, so don't settle for the generic list.
            return
        else:
            sources = self.input_sources.get(key) or await self.client.list_input_sources(tag_id)
        self.input_sources[key] = sources
        self._input_probes[key] = attempts + 1

    def _remember(self, results: dict[str, dict]) -> dict[str, dict]:
        """Update the records of the displays just read, returning them by final key."""
        remembered = {}
        for key, display in results.items():
            old = self.displays.get(key)
            if old and old.get("legacy") and (uuid := uuid_of(display)):
                target = new_key(display, set(self.displays) - {key})
                _LOGGER.info("Identifying display %s by UUID %s from now on", key, uuid)
                async_rekey(self.hass, self.entry, key, target)
                del self.displays[key]
                self._move_connection(key, target)
                key = target
            features = {"brightness", *(old["features"] if old else ())}
            features.update(f for f in ("volume", "mute", "connected") if display[f] is not None)
            if self.input_sources.get(key):
                features.add("input_source")
            self.displays[key] = make_record(display, sorted(features))
            remembered[key] = display
        return remembered

    def _move_connection(self, old: str, new: str) -> None:
        for cache in (self._connections, self.input_sources, self._input_probes):
            if old in cache:
                cache[new] = cache.pop(old)
        for flags in (self.ddc_input_displays, self.backlight_unsupported):
            if old in flags:
                flags.remove(old)
                flags.add(new)

    def _update_pending(self, pending: dict[str, dict]) -> None:
        self.pending = pending
        for key in self._announced - set(self.pending):
            async_withdraw(self.hass, self.entry, key)
        for key in set(self.pending) - self._announced:
            async_announce(self.hass, self.entry, key, make_record(self.pending[key])["name"])
        self._announced = set(self.pending)

    async def async_ignore_excluded(self) -> None:
        """Move the displays left out during setup to Home Assistant's ignored list."""
        if CONF_EXCLUDED not in self.entry.data:
            return
        for key, name in self._excluded.items():
            await async_ignore(self.hass, self.entry, key, name)
        self._excluded = {}
        data = {k: v for k, v in self.entry.data.items() if k != CONF_EXCLUDED}
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    async def async_add_display(self, key: str, name: str, area_id: str | None) -> bool:
        """Add a display offered in the "Discovered" list."""
        if (display := self.pending.pop(key, None)) is None:
            return False
        record = make_record(display, ["brightness"])
        self.displays[key] = record
        # Create the device first, so that its entity IDs follow the chosen name.
        registry = dr.async_get(self.hass)
        device = registry.async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, key)},
            name=record["name"],
            manufacturer=record["manufacturer"],
            model=record["model"],
        )
        registry.async_update_device(
            device.id, name_by_user=name if name != record["name"] else None, area_id=area_id
        )
        self._announced.discard(key)
        self._save()
        await self.async_request_refresh()
        return True

    async def async_set_connected(self, key: str, value: bool) -> None:
        """Connect or disconnect a display, never disconnecting the last one."""
        async with self._connection_lock:
            tag_id = self.data[key]["tagID"]
            try:
                # Reconnecting is always attempted, e.g. after a trial ends mid-disconnect.
                if not value and await self.client.get_pro_available() is False:
                    raise HomeAssistantError(
                        "Disconnecting a display needs BetterDisplay Pro, "
                        "which isn't active on this Mac."
                    )
                if not value and not await self._another_connected(tag_id):
                    raise HomeAssistantError(
                        "This is the only connected display, so it has been left connected."
                    )
                await self.client.set_connected(tag_id, value)
            except BetterDisplayError as err:
                raise HomeAssistantError(
                    f"BetterDisplay couldn't change the connection (it needs Pro): {err}"
                ) from err
        if value:
            token = self._reconnecting[key] = object()
            self.entry.async_create_background_task(
                self.hass, self._async_await_return(key, token), f"{DOMAIN}_reconnect_{key}"
            )
        else:
            self._reconnecting.pop(key, None)
        await self.async_request_refresh()

    async def _async_await_return(self, key: str, token: object) -> None:
        """Check often until a reconnected display answers, instead of waiting for polls."""
        for _ in range(RECONNECT_CHECKS):
            await asyncio.sleep(RECONNECT_CHECK_SECONDS)
            if self._reconnecting.get(key) is not token:
                return
            await self.async_refresh()
            if self._is_back(key):
                break
        if self._reconnecting.get(key) is token:
            del self._reconnecting[key]
            if not self._is_back(key):
                # One last look, now accepting whatever inputs can be found.
                await self.async_refresh()

    def _is_back(self, key: str) -> bool:
        display = self.data.get(key) if self.last_update_success else None
        if display is None or display["connected"] is False:
            return False
        if "input_source" not in self.displays[key]["features"]:
            return True
        return key in self.ddc_input_displays and display["input"] is not None

    async def _another_connected(self, tag_id: str) -> bool:
        # Asked afresh, and of every display, including ones not added to Home Assistant.
        for display in await self.client.list_displays():
            if display["tagID"] != tag_id and await self.client.get_connected(display["tagID"]) is not False:
                return True
        return False

    @callback
    def async_remove_display(self, key: str) -> bool:
        """Forget a display, unless it is connected right now."""
        if key in (self.data or {}):
            return False
        self.displays.pop(key, None)
        self._save()
        self.async_update_listeners()
        return True

    @callback
    def async_withdraw_all(self) -> None:
        for key in self._announced:
            async_withdraw(self.hass, self.entry, key)
        self._announced = set()

    def _save(self) -> None:
        if self.entry.data.get(CONF_DISPLAYS) != self.displays:
            self.hass.config_entries.async_update_entry(
                self.entry, data={**self.entry.data, CONF_DISPLAYS: deepcopy(self.displays)}
            )
