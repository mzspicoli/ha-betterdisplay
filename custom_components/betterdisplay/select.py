"""Select platform for BetterDisplay -- exposes DDC input source switching."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import BetterDisplayCoordinator
from .entity import BetterDisplayEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: BetterDisplayCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        BetterDisplayInputSourceSelect(coordinator, tag_id)
        for tag_id in coordinator.data
        if coordinator.input_sources.get(tag_id)
    )


class BetterDisplayInputSourceSelect(BetterDisplayEntity, SelectEntity):
    """Input source picker.

    Reading the current input (VCP 0x60) works on some connections only. When it can't
    be read, the entity reports the last value it sent and is `unknown` until something
    switches the input.
    """

    def __init__(self, coordinator: BetterDisplayCoordinator, tag_id: str) -> None:
        super().__init__(coordinator, tag_id, "input_source")
        self._last_sent: str | None = None

    @property
    def _sources(self) -> dict[str, str]:
        return self.coordinator.input_sources[self._tag_id]

    @property
    def options(self) -> list[str]:
        return list(self._sources)

    @property
    def current_option(self) -> str | None:
        value = self._display["input"]
        if value is None:
            return self._last_sent
        return next((name for name, v in self._sources.items() if v == value), None)

    async def async_select_option(self, option: str) -> None:
        client = self.coordinator.client
        if self._tag_id in self.coordinator.ddc_input_displays:
            await client.set_ddc_input(self._tag_id, self._sources[option])
        else:
            await client.set_input_source(self._tag_id, self._sources[option])
        self._last_sent = option
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
