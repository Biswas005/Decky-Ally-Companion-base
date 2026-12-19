"""Quick settings of Armoury Crate's Command Center that are not a module of their own: airplane mode,
Wi-Fi, Bluetooth and the microphone mute.

Radios go through the kernel's rfkill soft switch (/sys/class/rfkill), the same switch NetworkManager,
BlueZ and Steam's own airplane mode use, so they all show the change. The microphone is muted on the
default source with WirePlumber (wpctl, as the user). Nothing is kept: these are runtime switches
that the next boot or another tool may change again.
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import sysfs
from ..log import logger
from ..module import Module
from ..util import run

RFKILL_GLOB = "sys/class/rfkill/rfkill[0-9]*"
KINDS = ("wlan", "bluetooth")
SOURCE = "@DEFAULT_AUDIO_SOURCE@"
MIC_CACHE_S = 2.0  # one wpctl call serves a whole status round
_mic_cache: Tuple[float, Optional[bool]] = (0.0, None)


def radios() -> List[Dict[str, Any]]:
    out = []
    for d in sysfs.sorted_glob(RFKILL_GLOB):
        kind = sysfs.read_str(os.path.join(d, "type"))
        if not kind:
            continue
        out.append({"dir": d, "type": kind, "name": sysfs.read_str(os.path.join(d, "name")) or "",
                    "soft": sysfs.read_str(os.path.join(d, "soft")) == "1",
                    "hard": sysfs.read_str(os.path.join(d, "hard")) == "1"})
    return out


def radio_state(kind: Optional[str] = None) -> Optional[bool]:
    """True: on (not blocked); None: no such radio."""
    rs = [r for r in radios() if kind is None or r["type"] == kind]
    if not rs:
        return None
    return any(not r["soft"] and not r["hard"] for r in rs)


def set_radio(kind: Optional[str], on: bool) -> int:
    n = 0
    for r in radios():
        if kind is None or r["type"] == kind:
            if sysfs.try_write(os.path.join(r["dir"], "soft"), "0" if on else "1", "[quick]"):
                n += 1
    return n


def mic_muted(fresh: bool = False) -> Optional[bool]:
    global _mic_cache
    ts, value = _mic_cache
    if fresh or time.monotonic() - ts > MIC_CACHE_S:
        r = run(["wpctl", "get-volume", SOURCE], timeout=5, as_user=True)
        value = ("[MUTED]" in r.out) if r.ok else None
        _mic_cache = (time.monotonic(), value)
    return value


def set_mic_muted(muted: bool) -> None:
    global _mic_cache
    r = run(["wpctl", "set-mute", SOURCE, "1" if muted else "0"], timeout=5, as_user=True)
    if not r.ok:
        raise RuntimeError((r.err or r.out).strip()[:200] or "wpctl failed")
    _mic_cache = (0.0, None)


class Quick(Module):
    id = "quick"
    title = "Quick settings"
    defaults: Dict[str, Any] = {}

    def actions(self):
        return {"airplane": self.airplane, "radio": self.radio, "mic_mute": self.mic_mute}

    def supported(self) -> Tuple[bool, str]:
        return True, ""

    def details(self) -> Dict[str, Any]:
        rs = radios()
        present = {r["type"] for r in rs}
        return {
            "airplane": bool(rs) and all(r["soft"] or r["hard"] for r in rs),
            "wifi": radio_state("wlan") if "wlan" in present else None,
            "bluetooth": radio_state("bluetooth") if "bluetooth" in present else None,
            "hardBlocked": any(r["hard"] for r in rs),
            "micMuted": mic_muted(),
        }

    async def airplane(self, on: bool) -> Dict[str, Any]:
        n = await asyncio.to_thread(set_radio, None, not bool(on))
        if not n:
            raise RuntimeError("no radio switch found")
        logger.info("[quick] airplane mode %s (%d radios)", "on" if on else "off", n)
        return {"radios": n}

    async def radio(self, kind: str, on: bool) -> Dict[str, Any]:
        if kind not in KINDS:
            raise ValueError(f"unknown radio {kind!r}")
        n = await asyncio.to_thread(set_radio, kind, bool(on))
        if not n:
            raise RuntimeError(f"no {kind} switch found")
        logger.info("[quick] %s %s", kind, "on" if on else "off")
        return {"radios": n}

    async def mic_mute(self, muted: bool) -> None:
        await asyncio.to_thread(set_mic_muted, bool(muted))
        logger.info("[quick] microphone %s", "muted" if muted else "unmuted")

