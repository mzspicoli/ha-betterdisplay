"""Select platform for BetterDisplay -- exposes DDC input source switching."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import BetterDisplayCoordinator
from .entity import BetterDisplayEntity, async_add_display_entities


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: BetterDisplayCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_display_entities(entry, coordinator, async_add_entities, "input_source", BetterDisplayInputSourceSelect)


class BetterDisplayInputSourceSelect(BetterDisplayEntity, SelectEntity):
    """Input source picker.

    Reading the current input (VCP 0x60) works on some connections only. When it can't
    be read, the entity reports the last value it sent and is `unknown` until something
    switches the input.
    """

    def __init__(self, coordinator: BetterDisplayCoordinator, key: str) -> None:
        super().__init__(coordinator, key, "input_source")
        self._last_sent: str | None = None
        self._last_options: list[str] = []

    @property
    def _sources(self) -> dict[str, str]:
        return self.coordinator.input_sources.get(self._key, {})

    @property
    def available(self) -> bool:
        return super().available and bool(self._sources)

    @property
    def options(self) -> list[str]:
        # Home Assistant reads this even while the entity is unavailable.
        if self._sources:
            self._last_options = list(self._sources)
        return self._last_options

    @callback
    def _handle_coordinator_update(self) -> None:
        # The input may have been changed while the display was away.
        if not self.available:
            self._last_sent = None
        super()._handle_coordinator_update()

    @property
    def current_option(self) -> str | None:
        value = self._display["input"]
        if value is None:
            return self._last_sent
        return next((name for name, v in self._sources.items() if v == value), None)

    async def async_select_option(self, option: str) -> None:
        client = self.coordinator.client
        if self._key in self.coordinator.ddc_input_displays:
            await client.set_ddc_input(self._tag_id, self._sources[option])
        else:
            await client.set_input_source(self._tag_id, self._sources[option])
        self._last_sent = option
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()
