"""Graphics: install and report the user-space tools behind the Graphics & Windows features page.

The per-game switches (FSR 4 upgrade, frame generation, sharpening, render resolution, GE-Proton)
are Steam settings of the game (launch options, compatibility tool, resolution override), which
the frontend sets through Steam's own client API. This module installs what those switches need
(lsfg-vk, vkBasalt, GE-Proton) below the user's home through toolinst.py, run as the user, keeps
the sharpening strength and reports the driver features (Mesa version, Anti-Lag).
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

from .. import paths
from ..log import logger
from ..module import Module, spawn
from ..util import run

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toolinst.py")
TOOLS = ("lsfg", "vkbasalt", "geproton")
INSTALL_TIMEOUT_S = 3600
STATUS_TTL_S = 20.0
ANTILAG_MESA = (26, 3)  # VK_AMD_anti_lag in RADV
COLOR_MODES = ("vivid", "warm", "cool", "cinema", "esports")  # toolinst.COLOR_MODES (run by the system Python)
_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def helper(*args: str, timeout: float = 120) -> Dict[str, Any]:
    r = run(["python3", "-I", HELPER, *args], timeout=timeout, as_user=True)
    try:
        out = json.loads(r.out.strip().splitlines()[-1]) if r.out.strip() else {}
    except (ValueError, IndexError):
        out = {}
    if not out.get("ok"):
        raise RuntimeError(out.get("error") or (r.err or r.out).strip()[:200] or f"helper failed (rc={r.rc})")
    return out.get("result") or {}


def mesa_version() -> Optional[str]:
    for cmd in (["pacman", "-Q", "vulkan-radeon"], ["pacman", "-Q", "mesa"],
                ["rpm", "-q", "--qf", "%{VERSION}", "mesa-vulkan-drivers"]):
        r = run(cmd, timeout=10)
        if r.ok:
            m = _VERSION.search(r.out)
            if m:
                return m.group(0)
    return None


def antilag_built_in(version: Optional[str]) -> Optional[bool]:
    m = _VERSION.match(version or "")
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2))) >= ANTILAG_MESA


def vkbasalt_confs(home: str) -> Dict[str, Dict[str, str]]:
    """The vkBasalt config files toolinst.write_vkbasalt_conf writes: per colour mode ("" for none),
    without ("plain") and with sharpening ("cas")."""
    d = os.path.join(home, ".config", "vkBasalt")
    out = {"": {"cas": os.path.join(d, "ally-companion.conf")}}
    for mode in COLOR_MODES:
        out[mode] = {"plain": os.path.join(d, f"ally-companion-{mode}.conf"),
                     "cas": os.path.join(d, f"ally-companion-{mode}-cas.conf")}
    return out


def clean_sharpness(v: Any, fallback: float = 0.4) -> float:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return round(max(0.0, min(1.0, float(v))), 2)
    return fallback


class Graphics(Module):
    id = "graphics"
    title = "Graphics tools"
    defaults: Dict[str, Any] = {"sharpness": 0.4}

    def __init__(self) -> None:
        super().__init__()
        self._status: Dict[str, Any] = {}
        self._status_at = 0.0
        self._busy = ""  # tool being installed or removed
        self._busy_op = ""
        self._mesa: Optional[str] = None
        self._mesa_read = False
        self._conf_path = ""

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["sharpness"] = clean_sharpness(cfg.get("sharpness"))

    def actions(self):
        return {"install": self.install, "remove": self.remove, "set_sharpness": self.set_sharpness,
                "refresh": self.refresh}

    def supported(self) -> Tuple[bool, str]:
        return (True, "") if os.path.isfile(HELPER) else (False, "installer helper missing from the plugin")

    def _tools(self, force: bool = False) -> Dict[str, Any]:
        if force or not self._status or time.monotonic() - self._status_at > STATUS_TTL_S:
            try:
                self._status = helper("status", "all", timeout=30)
            except Exception as e:  # noqa: BLE001
                self._status = {"error": str(e)}
            self._status_at = time.monotonic()
        return self._status

    def details(self) -> Dict[str, Any]:
        if not self._mesa_read:
            self._mesa = mesa_version()
            self._mesa_read = True
        if not self._conf_path:
            self._conf_path = os.path.join(paths.HOME, ".config", "vkBasalt", "ally-companion.conf")
        return {"tools": self._tools(), "busy": self._busy, "busyOp": self._busy_op, "mesa": self._mesa,
                "antiLag": antilag_built_in(self._mesa), "sharpness": self.cfg.get("sharpness", 0.4),
                "vkbasaltConf": self._conf_path, "vkbasaltConfs": vkbasalt_confs(paths.HOME),
                "colorModes": list(COLOR_MODES), "home": paths.HOME}

    async def start(self) -> None:
        # the vkBasalt config file exists before any game is pointed at it
        spawn(self._write_conf())

    async def _write_conf(self) -> None:
        try:
            res = await asyncio.to_thread(helper, "conf", "vkbasalt", str(self.cfg.get("sharpness", 0.4)))
            self._conf_path = str(res.get("path") or self._conf_path)
        except Exception as e:  # noqa: BLE001
            logger.warning("[graphics] vkBasalt config not written: %s", e)

    async def set_sharpness(self, value: float = 0.4) -> None:
        self.update_cfg({"sharpness": clean_sharpness(value, self.cfg.get("sharpness", 0.4))})
        await self._write_conf()

    async def refresh(self) -> None:
        await asyncio.to_thread(self._tools, True)

    async def install(self, tool: str = "") -> None:
        await self._run_op("install", tool)

    async def remove(self, tool: str = "", version: str = "") -> None:
        await self._run_op("remove", tool, version)

    async def _run_op(self, op: str, tool: str, arg: str = "") -> None:
        if tool not in TOOLS:
            raise ValueError(f"unknown tool {tool!r}")
        if arg and not re.fullmatch(r"GE-Proton\d+-\d+", arg):
            raise ValueError("unexpected version")
        if self._busy:
            raise RuntimeError(f"{self._busy} is being {'installed' if self._busy_op == 'install' else 'removed'}")
        self._busy, self._busy_op = tool, op
        await self.notify()
        spawn(self._op_task(op, tool, arg))

    async def _op_task(self, op: str, tool: str, arg: str) -> None:
        try:
            args = [op, tool] + ([arg] if arg else [])
            await asyncio.to_thread(helper, *args, timeout=INSTALL_TIMEOUT_S)
            self.last_error = ""
            logger.info("[graphics] %s %s done", op, tool)
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{op} {tool}: {e}"
            logger.warning("[graphics] %s %s failed: %s", op, tool, e)
        finally:
            self._busy = self._busy_op = ""
            await asyncio.to_thread(self._tools, True)
            await self.notify()
