"""Shared base entity for BetterDisplay."""
from __future__ import annotations

from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import BetterDisplayCoordinator
from .migration import unique_id


@callback
def async_add_display_entities(
    hass_entry: ConfigEntry,
    coordinator: BetterDisplayCoordinator,
    async_add_entities: AddEntitiesCallback,
    feature: str,
    factory: Callable[[BetterDisplayCoordinator, str], Entity],
) -> None:
    """Create an entity for every display that has `feature`, now and as they appear."""
    added: set[str] = set()

    @callback
    def add_new() -> None:
        # Forget removed displays so that adding one again recreates its entities.
        added.intersection_update(coordinator.displays)
        new = [
            key
            for key, record in coordinator.displays.items()
            # A legacy record gets its final key when the display is next seen.
            if key not in added and feature in record["features"] and not record.get("legacy")
        ]
        if new:
            added.update(new)
            async_add_entities(factory(coordinator, key) for key in new)

    add_new()
    hass_entry.async_on_unload(coordinator.async_add_listener(add_new))


class BetterDisplayEntity(CoordinatorEntity[BetterDisplayCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: BetterDisplayCoordinator, key: str, feature: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_translation_key = feature
        self._attr_unique_id = unique_id(key, feature)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self._key in self.coordinator.data
            and self._display["connected"] is not False
        )

    @property
    def _display(self) -> dict:
        """The latest readings. Only valid while the entity is available."""
        return self.coordinator.data[self._key]

    @property
    def _tag_id(self) -> str:
        return self._display["tagID"]

    @property
    def device_info(self) -> DeviceInfo:
        record = self.coordinator.displays[self._key]
        return DeviceInfo(
            identifiers={(DOMAIN, self._key)},
            name=record["name"],
            manufacturer=record["manufacturer"],
            model=record["model"],
        )
