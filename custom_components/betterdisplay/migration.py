"""Move devices and entities set up under a bare tagID to their new key."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN


def unique_id(key: str, feature: str) -> str:
    return f"betterdisplay_{key}_{feature}"


@callback
def legacy_records(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, dict]:
    """Records for displays an earlier version registered, keyed by their tagID."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    records: dict[str, dict] = {}
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        for domain, tag_id in device.identifiers:
            # tagIDs are integers; anything else is already a new-style key.
            if domain != DOMAIN or not tag_id.lstrip("-").isdigit():
                continue
            prefix = unique_id(tag_id, "")
            records[tag_id] = {
                "uuid": None,
                "tag_id": tag_id,
                "hardware": None,
                "name": device.name,
                "manufacturer": device.manufacturer,
                "model": device.model,
                "features": sorted(
                    e.unique_id.removeprefix(prefix) for e in entities if e.unique_id.startswith(prefix)
                ),
                "legacy": True,
            }
    return records


@callback
def async_rekey(hass: HomeAssistant, entry: ConfigEntry, old: str, new: str) -> None:
    """Re-point registry entries from `old` to `new`, keeping entity IDs and history."""
    ent_reg = er.async_get(hass)
    prefix = unique_id(old, "")
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if not entity.unique_id.startswith(prefix):
            continue
        target = unique_id(new, entity.unique_id.removeprefix(prefix))
        if ent_reg.async_get_entity_id(entity.domain, DOMAIN, target) is None:
            ent_reg.async_update_entity(entity.entity_id, new_unique_id=target)

    dev_reg = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    if any((DOMAIN, new) in device.identifiers for device in devices):
        return
    for device in devices:
        if (DOMAIN, old) in device.identifiers:
            dev_reg.async_update_device(device.id, new_identifiers={(DOMAIN, new)})
