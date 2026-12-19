"""Stick drift check: measure where both sticks rest and suggest a Steam Input deadzone.

Read-only. The controller's gamepad event device (USB 0b05:1abe or 0b05:1b4c, the one with the four
stick axes) is opened read-only and its axes read with EVIOCGABS a few dozen times over two seconds
while the sticks are left alone. InputPlumber's grab of the device only stops the events from
reaching others; the kernel keeps the current axis values for every reader.

A new calibration is not written: the Linux driver has no calibration interface, and Armoury
Crate's calibration commands are undocumented. A wrong calibration would be stored in the
controller and follow it into Windows. A deadzone in Steam Input hides small drift instead.
"""
from __future__ import annotations

import asyncio
import fcntl
import math
import os
import struct
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import sysfs
from ..log import logger
from ..module import Module

CONTROLLER_IDS = {("0b05", "1abe"), ("0b05", "1b4c")}
AXES = {"left": (0x00, 0x01), "right": (0x03, 0x04)}  # ABS_X, ABS_Y / ABS_RX, ABS_RY
ABSINFO = struct.Struct("6i")  # value, minimum, maximum, fuzz, flat, resolution
SAMPLES = 25
INTERVAL_S = 0.08
FINE_PCT = 3.0
DRIFT_PCT = 8.0


def eviocgabs(code: int) -> int:
    return (2 << 30) | (ABSINFO.size << 16) | (ord("E") << 8) | (0x40 + code)


def has_stick_axes(abs_caps: str) -> bool:
    """capabilities/abs: hex words, most significant first; the stick axes are bits 0, 1, 3, 4."""
    words = abs_caps.split()
    if not words:
        return False
    try:
        low = int(words[-1], 16)
    except ValueError:
        return False
    return all(low & (1 << b) for b in (0, 1, 3, 4))


def find_gamepad() -> Optional[str]:
    for d in sysfs.sorted_glob("sys/class/input/event*"):
        ids = ((sysfs.read_str(os.path.join(d, "device", "id", "vendor")) or "").lower(),
               (sysfs.read_str(os.path.join(d, "device", "id", "product")) or "").lower())
        if ids in CONTROLLER_IDS and has_stick_axes(sysfs.read_str(os.path.join(d, "device", "capabilities", "abs")) or ""):
            return "/dev/input/" + os.path.basename(d)
    return None


def read_absinfo(fd: int, code: int) -> Tuple[int, int, int, int, int, int]:
    buf = bytearray(ABSINFO.size)
    fcntl.ioctl(fd, eviocgabs(code), buf)
    return ABSINFO.unpack(bytes(buf))  # type: ignore[return-value]


def analyse(samples: Dict[int, List[int]], ranges: Dict[int, Tuple[int, int]]) -> Dict[str, Any]:
    """Rest offset and noise of each stick in % of its travel from the centre, and a deadzone that
    covers both."""
    out: Dict[str, Any] = {}
    worst = 0.0
    for stick, (ax, ay) in AXES.items():
        norm = []
        for code in (ax, ay):
            lo, hi = ranges[code]
            centre, half = (lo + hi) / 2.0, max(1.0, (hi - lo) / 2.0)
            norm.append([(v - centre) / half * 100.0 for v in samples[code]])
        mx, my = (sum(v) / len(v) for v in norm)
        offset = math.hypot(mx, my)
        noise = max(max(v) - min(v) for v in norm) / 2.0
        need = offset + noise
        worst = max(worst, need)
        out[stick] = {"x": round(mx, 1), "y": round(my, 1), "offsetPct": round(offset, 1), "noisePct": round(noise, 1),
                      "verdict": "fine" if need < FINE_PCT else "slight" if need < DRIFT_PCT else "drift"}
    out["deadzonePct"] = 0 if worst < FINE_PCT else min(30, int(math.ceil(worst)) + 2)
    out["verdict"] = "fine" if worst < FINE_PCT else "slight" if worst < DRIFT_PCT else "drift"
    return out


def measure(node: str, samples: int = SAMPLES, interval: float = INTERVAL_S) -> Dict[str, Any]:
    fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
    try:
        codes = [c for pair in AXES.values() for c in pair]
        ranges, values = {}, {c: [] for c in codes}  # type: Dict[int, Tuple[int, int]], Dict[int, List[int]]
        for i in range(samples):
            for c in codes:
                v, lo, hi, *_ = read_absinfo(fd, c)
                ranges[c] = (lo, hi)
                values[c].append(v)
            if i + 1 < samples:
                time.sleep(interval)
    finally:
        os.close(fd)
    return analyse(values, ranges)


class Sticks(Module):
    id = "sticks"
    title = "Stick drift check"
    defaults: Dict[str, Any] = {"last": None}

    def __init__(self) -> None:
        super().__init__()
        self._running = False

    def normalize(self, cfg: Dict[str, Any]) -> None:
        last = cfg.get("last")
        ok = isinstance(last, dict) and all(isinstance(last.get(k), dict) for k in ("left", "right")) \
            and isinstance(last.get("deadzonePct"), int) and isinstance(last.get("t"), (int, float))
        cfg["last"] = last if ok else None

    def actions(self):
        return {"check": self.check}

    def supported(self) -> Tuple[bool, str]:
        return (True, "") if find_gamepad() else (False, "the controller's gamepad device was not found")

    def details(self) -> Dict[str, Any]:
        return {"last": self.cfg.get("last"), "running": self._running}

    async def check(self) -> Dict[str, Any]:
        if self._running:
            raise RuntimeError("a check is already running")
        node = find_gamepad()
        if node is None:
            raise RuntimeError("the controller's gamepad device was not found")
        self._running = True
        await self.notify()
        try:
            result = await asyncio.to_thread(measure, node)
            result["t"] = int(time.time())
            self.update_cfg({"last": result})
            logger.info("[sticks] left %s%%, right %s%%, deadzone %s%%", result["left"]["offsetPct"],
                        result["right"]["offsetPct"], result["deadzonePct"])
            return result
        finally:
            self._running = False
            await self.notify()
