"""Recognise a display across disconnects, restarts and BetterDisplay resets.

BetterDisplay's `tagID` is a number it assigns itself and keeps in its settings, so it
normally survives a replug but not a settings reset or reinstall. `UUID` is assigned by
macOS. Neither is documented as permanent, so a known display is matched on both, and
its HA identity (the "key") never changes once assigned.
"""
from __future__ import annotations


def uuid_of(display: dict) -> str | None:
    value = str(display.get("UUID") or "").strip().upper()
    # BetterDisplay can report `UNKNOWN` for some virtual screens.
    if not value or value == "UNKNOWN" or not value.strip("0-"):
        return None
    return value


def hardware_of(display: dict) -> list[str]:
    return [str(display.get(field, "")) for field in ("vendor", "model", "serial")]


def match_displays(records: dict[str, dict], displays: list[dict]) -> dict[str, dict]:
    """Map each connected display to its key: a known one from `records`, or a new one."""
    rules = (
        lambda r, d: r["uuid"] == uuid_of(d) is not None and r["tag_id"] == d["tagID"],
        # Same display under a new tagID, e.g. after BetterDisplay's settings were reset.
        lambda r, d: r["uuid"] == uuid_of(d) is not None,
        # Same tagID and hardware under a new UUID.
        lambda r, d: r["tag_id"] == d["tagID"] and r["hardware"] == hardware_of(d),
        # Set up by an earlier version, which only knew the tagID.
        lambda r, d: r.get("legacy", False) and r["tag_id"] == d["tagID"],
    )
    matched: dict[str, dict] = {}
    unmatched = list(displays)
    for rule in rules:
        for display in list(unmatched):
            key = next((k for k, r in records.items() if k not in matched and rule(r, display)), None)
            if key is not None:
                matched[key] = display
                unmatched.remove(display)
    for display in unmatched:
        matched[new_key(display, {*records, *matched})] = display
    return matched


def new_key(display: dict, taken: set[str]) -> str:
    base = uuid_of(display) or display["tagID"]
    key = base
    suffix = 1
    while key in taken:
        suffix += 1
        key = f"{base}-{suffix}"
    return key


def make_record(display: dict, features: list[str] | None = None) -> dict:
    return {
        "uuid": uuid_of(display),
        "tag_id": display["tagID"],
        "hardware": hardware_of(display),
        "name": display.get("name") or f"Display {display['tagID']}",
        "manufacturer": display.get("vendor"),
        "model": display.get("productName"),
        "features": features or [],
    }
