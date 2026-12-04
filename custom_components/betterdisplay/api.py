"""Thin async client for the BetterDisplay HTTP integration API.

API reference: https://github.com/waydabber/BetterDisplay/wiki/Integration-features,-CLI
`GET /get?identifiers` returns comma-separated JSON objects (not a valid JSON
document on its own) -- BetterDisplay does not wrap them in an array.
"""
from __future__ import annotations

import json
import re

from aiohttp import ClientSession, ClientTimeout

TIMEOUT = ClientTimeout(total=5)

# MCCS values of VCP 0x60 (input select).
INPUT_NAMES = {
    0x01: "VGA 1",
    0x02: "VGA 2",
    0x03: "DVI 1",
    0x04: "DVI 2",
    0x0F: "DisplayPort 1",
    0x10: "DisplayPort 2",
    0x11: "HDMI 1",
    0x12: "HDMI 2",
    0x1B: "USB-C",
}


def parse_input_values(capabilities: str) -> list[int]:
    """Input values a monitor advertises in its DDC capabilities string, e.g. `60(0F 11 12 )`."""
    # Value lists of other codes are skipped whole, so a `60` inside one can't match.
    for code, values in re.findall(r"([0-9A-Fa-f]{2})\s*\(([0-9A-Fa-f\s]*)\)", capabilities):
        if code == "60":
            return [int(v, 16) for v in values.split()]
    return []


class BetterDisplayError(Exception):
    """Raised when the BetterDisplay HTTP API returns an error or is unreachable."""


class BetterDisplayUnsupportedError(BetterDisplayError):
    """Raised when a display doesn't offer the requested value (HTTP 404, `Failed.`)."""


class BetterDisplayClient:
    def __init__(self, session: ClientSession, host: str, port: int, token: str | None = None) -> None:
        self._session = session
        self._base = f"http://{host}:{port}"
        self._token = token

    def _params(self, **kwargs):
        # A value of None means "flag-style" parameter (e.g. `?identifiers`, `?brightness`
        # with no value) -- BetterDisplay treats an empty string the same way.
        params = {k: ("" if v is None else v) for k, v in kwargs.items()}
        if self._token:
            params["token"] = self._token
        return params

    async def _get_text(self, **params) -> str:
        try:
            async with self._session.get(f"{self._base}/get", params=self._params(**params), timeout=TIMEOUT) as resp:
                text = await resp.text()
                if resp.status == 404:
                    raise BetterDisplayUnsupportedError(text.strip() or "HTTP 404")
                if resp.status != 200:
                    raise BetterDisplayError(text.strip() or f"HTTP {resp.status}")
                return text.strip()
        except BetterDisplayError:
            raise
        except Exception as err:
            raise BetterDisplayError(str(err)) from err

    async def _get_optional_text(self, **params) -> str | None:
        """Like `_get_text`, but None for a value the display doesn't offer.

        Not every display has every feature -- a MacBook's built-in panel has no DDC,
        for instance. Other failures (bad token, app unreachable) still raise.
        """
        try:
            return await self._get_text(**params)
        except BetterDisplayUnsupportedError:
            return None

    async def list_displays(self) -> list[dict]:
        raw = await self._get_text(identifiers=None)
        try:
            return [d for d in json.loads(f"[{raw}]") if d.get("deviceType") == "Display"]
        except json.JSONDecodeError as err:
            raise BetterDisplayError(f"unexpected identifiers payload: {raw!r}") from err

    async def _set(self, operation: str = "set", **params) -> None:
        try:
            async with self._session.get(f"{self._base}/{operation}", params=self._params(**params), timeout=TIMEOUT) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise BetterDisplayError(text.strip() or f"HTTP {resp.status}")
        except BetterDisplayError:
            raise
        except Exception as err:
            raise BetterDisplayError(str(err)) from err

    async def get_brightness(self, tag_id: str) -> float:
        raw = await self._get_text(tagID=tag_id, brightness=None)
        try:
            return float(raw)
        except ValueError as err:
            raise BetterDisplayError(f"unexpected brightness value: {raw!r}") from err

    async def set_brightness(self, tag_id: str, value: float) -> None:
        await self._set(tagID=tag_id, brightness=max(0.0, min(1.0, value)))

    async def get_backlight(self, tag_id: str) -> bool | None:
        """Hardware backlight state, or None if the display has no DDC/smart backlight control."""
        raw = await self._get_optional_text(tagID=tag_id, hardwareBacklight=None)
        if raw not in ("on", "off"):
            return None
        return raw == "on"

    async def set_backlight(self, tag_id: str, value: bool) -> None:
        await self._set(tagID=tag_id, hardwareBacklight="on" if value else "off")

    async def get_volume(self, tag_id: str) -> float | None:
        """DDC volume 0-1, or None if the display has no hardware volume control."""
        raw = await self._get_optional_text(tagID=tag_id, volume=None)
        if raw is None:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    async def set_volume(self, tag_id: str, value: float) -> None:
        await self._set(tagID=tag_id, volume=max(0.0, min(1.0, value)))

    async def get_mute(self, tag_id: str) -> bool | None:
        raw = await self._get_optional_text(tagID=tag_id, mute=None)
        if raw not in ("on", "off"):
            return None
        return raw == "on"

    async def set_mute(self, tag_id: str, value: bool) -> None:
        await self._set(tagID=tag_id, mute="on" if value else "off")

    async def list_input_sources(self, tag_id: str) -> dict[str, str]:
        """Map of input source name -> id, empty if the display can't switch inputs.

        `inputSourceList` returns lines like `3 - HDMI 1 [DDCController]`.
        """
        raw = await self._get_optional_text(tagID=tag_id, inputSourceList=None) or ""
        sources: dict[str, str] = {}
        for line in raw.splitlines():
            source_id, _, rest = line.partition(" - ")
            name = rest.split(" [")[0].strip()
            if source_id.strip().isdigit() and name:
                sources[name] = source_id.strip()
        return sources

    async def set_input_source(self, tag_id: str, source_id: str) -> None:
        # `changeInputSource` is an action: BetterDisplay answers `/set` with `Failed.`
        await self._set("perform", tagID=tag_id, changeInputSource=source_id)

    async def get_connected(self, tag_id: str) -> bool | None:
        """Whether macOS has the display connected, or None if BetterDisplay can't say.

        A display disconnected this way stays listed but answers nothing else.
        """
        raw = await self._get_optional_text(tagID=tag_id, connected=None)
        if raw not in ("on", "off"):
            return None
        return raw == "on"

    async def set_connected(self, tag_id: str, value: bool) -> None:
        # Needs BetterDisplay Pro and a display whose connection it can manage.
        await self._set(tagID=tag_id, connected="on" if value else "off")

    async def get_pro_available(self) -> bool | None:
        """Whether BetterDisplay's Pro features are usable, or None if it won't say."""
        raw = await self._get_optional_text(proAvailable=None)
        return {"on": True, "off": False}.get(raw)

    async def list_ddc_inputs(self, tag_id: str) -> dict[str, str]:
        """Map of input name -> VCP 0x60 value, for the inputs the monitor itself advertises.

        Empty if the display has no readable DDC capabilities string.
        """
        raw = await self._get_optional_text(tagID=tag_id, ddcCapabilitiesString=None) or ""
        return {INPUT_NAMES.get(v, f"Input {v}"): str(v) for v in parse_input_values(raw)}

    async def get_ddc_input(self, tag_id: str) -> str | None:
        """Current VCP 0x60 value, or None if it can't be read (common over some connections)."""
        try:
            raw = await self._get_text(tagID=tag_id, ddc=None, vcp="inputSelect")
            # Some monitors put extra data in the high byte.
            return str(int(raw) & 0xFF)
        except (BetterDisplayError, ValueError):
            return None

    async def set_ddc_input(self, tag_id: str, value: str) -> None:
        await self._set(tagID=tag_id, ddc=value, vcp="inputSelect")
