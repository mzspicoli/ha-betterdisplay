"""Offer new displays in Home Assistant's "Discovered" list.

Home Assistant's card has Add and Ignore buttons. Ignore is stored by Home Assistant
as an ignored config entry carrying the flow's unique ID.
"""
from __future__ import annotations

from homeassistant.config_entries import SOURCE_IGNORE, SOURCE_INTEGRATION_DISCOVERY, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import discovery_flow

from .const import DOMAIN


def flow_unique_id(entry: ConfigEntry, key: str) -> str:
    # A key without a UUID is a bare tagID, which is only unique within one Mac.
    return f"display:{key}" if len(key) >= 32 else f"display:{entry.entry_id}:{key}"


@callback
def ignored_entry(hass: HomeAssistant, unique_id: str) -> ConfigEntry | None:
    return next(
        (
            other
            for other in hass.config_entries.async_entries(DOMAIN)
            if other.source == SOURCE_IGNORE and other.unique_id == unique_id
        ),
        None,
    )


@callback
def is_ignored(hass: HomeAssistant, entry: ConfigEntry, key: str) -> bool:
    return ignored_entry(hass, flow_unique_id(entry, key)) is not None


async def async_ignore(hass: HomeAssistant, entry: ConfigEntry, key: str, name: str) -> None:
    """Record a display as ignored, just as the "Discovered" card's Ignore button does."""
    if not is_ignored(hass, entry, key):
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_IGNORE},
            data={"unique_id": flow_unique_id(entry, key), "title": name},
        )


@callback
def async_announce(hass: HomeAssistant, entry: ConfigEntry, key: str, name: str) -> None:
    discovery_flow.async_create_flow(
        hass,
        DOMAIN,
        context={"source": SOURCE_INTEGRATION_DISCOVERY},
        data={"entry_id": entry.entry_id, "key": key, "name": name},
    )


@callback
def async_withdraw(hass: HomeAssistant, entry: ConfigEntry, key: str) -> None:
    """Remove the card for a display that was unplugged or added some other way."""
    unique_id = flow_unique_id(entry, key)
    for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN):
        if flow["context"].get("unique_id") == unique_id:
            hass.config_entries.flow.async_abort(flow["flow_id"])
