"""Screen: the refresh rate range for gamescope, and the panel's firmware switch.

gamescope only changes the built-in panel's refresh rate, and Steam only offers a refresh rate and
the frame limits that go with it, for panels it knows: a display profile in Lua with the rates and
a way to build a mode for each. gamescope itself knows the ROG Ally and Ally X panels (TMX
TL070FVXS01-0, BOE TS070FHM-LU0); any other panel runs at a fixed rate. For such a panel this module
writes a profile for the panel that is actually built in, into the user's gamescope folder
(~/.config/gamescope, which gamescope reads after its own scripts), made from the panel's EDID:
vendor and product code to match it, the range from its range limits (or 48 Hz up to its native
rate), and modes built like gamescope's own Ally profile: the same pixel clock with a longer vertical
front porch for lower rates (a VRR panel takes that), a scaled pixel clock only where the native
mode is slower than the rate asked for. The profile matches with a lower priority than gamescope's
own, so a profile gamescope ships for this panel later wins. gamescope reads it when the gaming
session starts (after a restart of the handheld).

Panel overdrive is asus-armoury's panel_overdrive where the firmware has it (a firmware setting that
stays, like the boot sound).
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .. import paths, sysfs, userfs
from ..log import logger
from ..module import Module

EDID_GLOB = "sys/class/drm/card[0-9]*-eDP-*/edid"
ARMOURY = "sys/class/firmware-attributes/asus-armoury/attributes"
PROFILE_NAME = "ally-companion-panel.lua"
# panels gamescope matches itself (scripts/00-gamescope/displays/*.lua)
KNOWN = {("TMX", 0x0002): "ROG Ally / Ally X LCD", ("BOE", 0x0C33): "ROG Ally / Ally X LCD"}
MIN_RATE = 40
DEFAULT_MIN = 48
MAX_RATE = 240


def profile_path() -> str:
    return os.path.join(paths.HOME, ".config", "gamescope", PROFILE_NAME)


def _text(block: bytes) -> str:
    return block[5:18].split(b"\n", 1)[0].decode("ascii", "replace").strip()


def parse_edid(data: bytes) -> Optional[Dict[str, Any]]:
    """Vendor, product code, name, text and refresh range of an EDID base block; None if it is not one."""
    if len(data) < 128 or data[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    raw = (data[8] << 8) | data[9]
    vendor = "".join(chr(((raw >> s) & 0x1F) + 64) for s in (10, 5, 0))
    product = data[10] | (data[11] << 8)
    out: Dict[str, Any] = {"vendor": vendor, "product": product, "name": "", "text": "", "vmin": None, "vmax": None,
                           "native": None}
    for off in (54, 72, 90, 108):
        b = data[off:off + 18]
        if b[0] or b[1]:  # a detailed timing: the first one is the native mode
            clock = (b[0] | (b[1] << 8)) * 10_000
            htotal = (b[2] | ((b[4] >> 4) << 8)) + (b[3] | ((b[4] & 0xF) << 8))
            vtotal = (b[5] | ((b[7] >> 4) << 8)) + (b[6] | ((b[7] & 0xF) << 8))
            if out["native"] is None and htotal and vtotal:
                out["native"] = round(clock / (htotal * vtotal))
            continue
        tag = b[3]
        if tag == 0xFC:
            out["name"] = _text(b)
        elif tag == 0xFE:
            out["text"] = _text(b)
        elif tag == 0xFD:
            out["vmin"] = b[5] + (255 if b[4] & 0x02 else 0)
            out["vmax"] = b[6] + (255 if b[4] & 0x01 else 0)
    return out


def rate_range(e: Dict[str, Any]) -> Tuple[int, int]:
    native = e.get("native") or 60
    hi = min(e["vmax"], native) if e.get("vmax") else native
    lo = e["vmin"] if e.get("vmin") else DEFAULT_MIN
    hi = max(MIN_RATE, min(MAX_RATE, int(hi)))
    lo = max(MIN_RATE, min(hi, int(lo)))
    return lo, hi


def panel() -> Optional[Dict[str, Any]]:
    for path in sysfs.sorted_glob(EDID_GLOB):
        try:
            with open(path, "rb") as f:
                e = parse_edid(f.read(256))
        except OSError:
            continue
        if e:
            e["connector"] = os.path.basename(os.path.dirname(path))
            return e
    return None


def lua_profile(e: Dict[str, Any]) -> str:
    vendor, product = str(e["vendor"]), int(e["product"])
    if not re.fullmatch(r"[A-Z@\[\\\]^_]{3}", vendor) or not 0 <= product <= 0xFFFF:
        raise ValueError("unexpected EDID vendor or product")
    lo, hi = rate_range(e)
    label = re.sub(r"[^A-Za-z0-9 ._()/-]", "", e.get("name") or e.get("text") or f"{vendor} {product:04X}")[:40]
    return f"""-- Written by Ally Companion for the built-in panel ({vendor}, product 0x{product:04X}).
-- Lets gamescope and Steam change its refresh rate ({lo}-{hi} Hz). Remove it in Ally Companion
-- (Quick Access, Display) or delete this file; gamescope reads it when the gaming session starts.
local allycompanion_rates = {{}}
for hz = {lo}, {hi} do
    allycompanion_rates[#allycompanion_rates + 1] = hz
end

gamescope.config.known_displays.allycompanion_panel = {{
    pretty_name = "{label} (Ally Companion)",
    hdr = {{
        supported = false,
        force_enabled = false,
        eotf = gamescope.eotf.gamma22,
        max_content_light_level = 500,
        max_frame_average_luminance = 500,
        min_content_light_level = 0.5
    }},
    dynamic_refresh_rates = allycompanion_rates,
    -- Same pixel clock, longer vertical front porch for a lower rate (as gamescope's ROG Ally profile);
    -- a faster pixel clock only above the native mode's rate.
    dynamic_modegen = function(base_mode, refresh)
        local mode = base_mode
        local vsync = mode.vsync_end - mode.vsync_start
        local vbp = mode.vtotal - mode.vsync_end
        local vtotal = math.floor((mode.clock * 1000) / (mode.htotal * refresh) + 0.5)
        local vfp = vtotal - mode.vdisplay - vsync - vbp
        if vfp >= 1 then
            gamescope.modegen.adjust_front_porch(mode, vfp)
        else
            mode.clock = gamescope.modegen.calc_max_clock(mode, refresh)
        end
        mode.vrefresh = gamescope.modegen.calc_vrefresh(mode)
        return mode
    end,
    matches = function(display)
        if display.vendor == "{vendor}" and display.product == {product} then
            return 4000
        end
        return -1
    end
}}
"""


def _armoury(name: str) -> Optional[str]:
    return sysfs.read_str(sysfs.p(f"{ARMOURY}/{name}/current_value"))


class Screen(Module):
    id = "screen"
    title = "Screen"
    defaults: Dict[str, Any] = {}

    def __init__(self) -> None:
        super().__init__()
        self._written_now = False  # takes effect after the next start of the gaming session

    def supported(self) -> Tuple[bool, str]:
        return True, ""

    def actions(self):
        return {"install_refresh_profile": self.install_refresh_profile,
                "remove_refresh_profile": self.remove_refresh_profile, "set_overdrive": self.set_overdrive}

    def _profile_text(self) -> Optional[str]:
        try:
            with open(profile_path(), encoding="utf-8") as f:
                return f.read(64 * 1024)
        except OSError:
            return None

    def details(self) -> Dict[str, Any]:
        e = panel()
        known = KNOWN.get((e["vendor"], e["product"])) if e else None
        text = self._profile_text()
        installed = text is not None
        current = bool(e) and installed and text == lua_profile(e)
        lo, hi = rate_range(e) if e else (None, None)
        od = _armoury("panel_overdrive")
        return {"panel": {k: e[k] for k in ("vendor", "product", "name", "text", "native", "connector")} if e else None,
                "range": [lo, hi] if e else None, "knownToGamescope": known, "profileInstalled": installed,
                "profileCurrent": current, "restartNeeded": self._written_now,
                "needsProfile": bool(e) and not known and (hi or 0) > (lo or 0),
                "overdrive": None if od is None else od == "1", "profilePath": profile_path()}

    async def install_refresh_profile(self) -> Dict[str, Any]:
        e = await asyncio.to_thread(panel)
        if e is None:
            raise RuntimeError("the built-in panel's EDID was not found")
        text = lua_profile(e)
        await asyncio.to_thread(userfs.write_text, profile_path(), text)
        self._written_now = True
        lo, hi = rate_range(e)
        logger.info("[screen] gamescope profile for %s %04X written (%d-%d Hz)", e["vendor"], e["product"], lo, hi)
        return {"range": [lo, hi]}

    async def remove_refresh_profile(self) -> None:
        if os.path.lexists(profile_path()):
            await asyncio.to_thread(userfs.remove, profile_path())
            self._written_now = True
            logger.info("[screen] gamescope profile removed")

    async def set_overdrive(self, on: bool) -> None:
        if _armoury("panel_overdrive") is None:
            raise RuntimeError("the firmware has no panel overdrive switch")
        await asyncio.to_thread(sysfs.write_str, sysfs.p(f"{ARMOURY}/panel_overdrive/current_value"), "1" if on else "0")
        logger.info("[screen] panel overdrive %s", "on" if on else "off")

    async def uninstall(self) -> None:
        try:
            await self.remove_refresh_profile()
        except OSError as e:
            logger.warning("[screen] profile not removed: %s", e)


def rates(e: Dict[str, Any]) -> List[int]:
    lo, hi = rate_range(e)
    return list(range(lo, hi + 1))
