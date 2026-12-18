"""Number platform for BetterDisplay -- exposes DDC volume."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import BetterDisplayCoordinator
from .entity import BetterDisplayEntity, async_add_display_entities


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator: BetterDisplayCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_display_entities(entry, coordinator, async_add_entities, "volume", BetterDisplayVolumeNumber)


class BetterDisplayVolumeNumber(BetterDisplayEntity, NumberEntity):
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: BetterDisplayCoordinator, key: str) -> None:
        super().__init__(coordinator, key, "volume")

    @property
    def native_value(self) -> float | None:
        volume = self._display["volume"]
        return None if volume is None else round(volume * 100)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.client.set_volume(self._tag_id, value / 100)
        await self.coordinator.async_request_refresh()
