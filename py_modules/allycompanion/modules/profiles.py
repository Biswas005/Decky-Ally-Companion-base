"""Game profiles: per-game operating mode, lighting, vibration strength, performance profile, CPU boost and fan curve.

Each entry holds optional parts. When the game starts, the parts go to the matching modules as
overrides (operating_mode, lighting, vibration, cpu_boost, fan); when it ends, the overrides are
cleared, like Armoury Crate's game profiles switch the operating mode per game. The
performance profile is set through steamos-manager: Steam keeps a single global platform profile,
so the one active at game start is restored when the game ends. Per-game speaker presets stay
with the audio module (its perApp list), which the UI shows next to these. Every part is checked
like the module's own setting when it is stored, whether it comes from the UI or a file.

"Battery saver" fills a game's profile in one step: Silent mode (or else the most frugal performance
profile that steamos-manager offers), CPU boost off, the rings off and grip vibration at 50 %. Frame
limit and refresh rate stay with Steam's own per-game settings, which the panel sets.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional

from .. import dbus
from ..constants import STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH
from ..log import logger
from ..module import Module
from .fan import sanitize as sanitize_curve
from .lighting import clean_values as clean_light
from .operating_mode import clean_values as clean_mode
from .vibration import clamp

# part name -> module that takes it as an override
OVERRIDES = {"mode": "operating_mode", "lighting": "lighting", "vibration": "vibration", "cpuBoost": "cpu_boost",
             "fan": "fan"}
PARTS = (*OVERRIDES, "performance")
PERF_IFACE = f"{STEAMOS_MANAGER_BUS}.PerformanceProfile1"
APP_ID = re.compile(r"^\d{1,20}$")
PERF_PROFILE = re.compile(r"^[a-z0-9_-]{1,32}$")
SAVER_PROFILES = ("low-power", "power-saver", "powersave", "quiet", "silent", "battery")  # most frugal first


def saver_profile(available: Any) -> Optional[str]:
    names = [str(x) for x in available] if isinstance(available, list) else []
    for want in SAVER_PROFILES:
        if want in names:
            return want
    return None


def clean_part(part: str, values: Any) -> Optional[Dict[str, Any]]:
    """One part of a game profile, checked like the module's own setting; None: not usable."""
    if not isinstance(values, dict):
        return None
    if part == "mode":
        return clean_mode(values)
    if part == "lighting":
        return clean_light(values) or None
    if part == "vibration":
        left = clamp(values.get("left", 50))
        return {"left": left, "right": clamp(values.get("right", left))}
    if part == "cpuBoost":
        return {"boost": values["boost"]} if isinstance(values.get("boost"), bool) else None
    if part == "fan":
        try:
            return {"curve": sanitize_curve(values.get("curve"))}
        except (TypeError, ValueError):
            return None
    if part == "performance":
        p = values.get("profile")
        return {"profile": p} if isinstance(p, str) and PERF_PROFILE.match(p) else None
    return None


def clean_apps(apps: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for app_id, entry in (apps.items() if isinstance(apps, dict) else []):
        if not isinstance(app_id, str) or not APP_ID.match(app_id) or not isinstance(entry, dict):
            continue
        clean = {p: v for p in PARTS if (v := clean_part(p, entry.get(p))) is not None}
        if clean:
            if isinstance(entry.get("name"), str):
                clean["name"] = entry["name"][:80]
            out[app_id] = clean
    return out


def get_perf_profile() -> Optional[str]:
    v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", user_bus=True)
    return str(v) if v else None


def set_perf_profile(profile: str) -> None:
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", "s", profile, True)


class Profiles(Module):
    id = "profiles"
    title = "Game profiles"
    defaults = {"apps": {}, "perfBaseline": None}

    def __init__(self) -> None:
        super().__init__()
        self.running_app: Optional[str] = None
        self._perf_profiles: Optional[list] = None

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["apps"] = clean_apps(cfg.get("apps"))
        b = cfg.get("perfBaseline")
        cfg["perfBaseline"] = b if isinstance(b, str) and PERF_PROFILE.match(b) else None

    def actions(self):
        return {"set_app": self.set_app, "remove_app": self.remove_app, "battery_saver": self.battery_saver}

    def apps(self) -> Dict[str, Any]:
        a = self.cfg.get("apps")
        return dict(a) if isinstance(a, dict) else {}

    def details(self) -> Dict[str, Any]:
        if not self._perf_profiles:  # steamos-manager may not be up yet: ask again next time
            v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                                      "AvailablePerformanceProfiles", user_bus=True)
            self._perf_profiles = [str(x) for x in v] if isinstance(v, list) else []
        return {"apps": self.apps(), "runningApp": self.running_app, "performanceProfiles": self._perf_profiles,
                "performanceProfile": get_perf_profile()}

    async def start(self) -> None:
        # a game's profile may still be active from before a restart of the plugin
        if self.cfg.get("perfBaseline"):
            await self._performance(None)

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        self.running_app = app_id
        await self._push(self.apps().get(app_id) if app_id else None)

    async def _push(self, entry: Optional[Dict[str, Any]]) -> None:
        mods = self.ctx.modules if self.ctx else {}
        blocked = self.ctx.blocked if self.ctx else {}
        for part, mid in OVERRIDES.items():
            m = mods.get(mid)
            if m is None or mid in blocked or not m.supported()[0]:
                continue
            values = (entry or {}).get(part)
            try:
                await m.set_override(values if values else None)  # type: ignore[attr-defined]
                await m.notify()  # the pages show the values in force; a profile edit changes them too
            except Exception:  # noqa: BLE001
                logger.exception("[profiles] %s override failed", part)
        try:
            # an operating mode in the profile picks the platform profile itself
            await self._performance(None if (entry or {}).get("mode") else (entry or {}).get("performance"))
        except Exception:  # noqa: BLE001
            logger.exception("[profiles] performance profile failed")

    async def _performance(self, values: Optional[Dict[str, Any]]) -> None:
        """Set the game's platform profile, remembering the one to go back to."""
        wanted = (values or {}).get("profile")
        baseline = self.cfg.get("perfBaseline")
        if wanted:
            current = await asyncio.to_thread(get_perf_profile)
            if baseline is None:
                self.update_cfg({"perfBaseline": current})
            if current != wanted:
                await asyncio.to_thread(set_perf_profile, wanted)
                logger.info("[profiles] performance profile %s", wanted)
        elif baseline:
            await asyncio.to_thread(set_perf_profile, baseline)
            self.update_cfg({"perfBaseline": None})
            logger.info("[profiles] performance profile back to %s", baseline)

    async def set_app(self, appId: str, part: str, values: Optional[Dict[str, Any]] = None, name: str = "") -> None:  # noqa: N803
        """Set (values) or clear (None) one part of a game's profile."""
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        if part not in PARTS:
            raise ValueError(f"unknown part {part!r}")
        apps = self.apps()
        entry = dict(apps.get(app_id) or {})
        if name:
            entry["name"] = str(name)[:80]
        if values:
            clean = clean_part(part, values)
            if clean is None:
                raise ValueError(f"invalid {part} settings")
            entry[part] = clean
        else:
            entry.pop(part, None)
        if any(p in entry for p in PARTS):
            apps[app_id] = entry
        else:
            apps.pop(app_id, None)
        self.update_cfg({"apps": apps})
        if app_id == self.running_app:
            await self._push(apps.get(app_id))

    async def battery_saver(self, appId: str, name: str = "") -> Dict[str, Any]:  # noqa: N803
        """Fill the game's profile with the battery saving values; returns what was set."""
        app_id = str(appId)
        if not APP_ID.match(app_id):
            raise ValueError(f"unexpected app id {appId!r}")
        mods = self.ctx.modules if self.ctx else {}
        blocked = self.ctx.blocked if self.ctx else {}

        def usable(mid: str) -> bool:
            m = mods.get(mid)
            return m is not None and mid not in blocked and m.supported()[0]

        await asyncio.to_thread(self.details)  # fills the list of performance profiles
        parts: Dict[str, Any] = {}
        om = mods.get("operating_mode")
        silent = usable("operating_mode") and any(
            m["id"] == "silent" and m["available"] for m in (await asyncio.to_thread(om.details)).get("modes", []))  # type: ignore[union-attr]
        prof = saver_profile(self._perf_profiles)
        if silent:
            parts["mode"] = {"mode": "silent"}
        elif prof:
            parts["performance"] = {"profile": prof}
        if usable("cpu_boost"):
            parts["cpuBoost"] = {"boost": False}
        if usable("lighting"):
            parts["lighting"] = {"mode": "off"}
        if usable("vibration"):
            parts["vibration"] = {"left": 50, "right": 50}
        if not parts:
            raise RuntimeError("nothing on this device to save battery with")
        apps = self.apps()
        entry = dict(apps.get(app_id) or {})
        entry.update({k: clean_part(k, v) for k, v in parts.items()})
        if name:
            entry["name"] = str(name)[:80]
        apps[app_id] = entry
        self.update_cfg({"apps": apps})
        logger.info("[profiles] battery saver for %s: %s", app_id, ", ".join(parts))
        if app_id == self.running_app:
            await self._push(entry)
        return {"parts": list(parts)}

    async def remove_app(self, appId: str) -> None:  # noqa: N803
        apps = self.apps()
        apps.pop(str(appId), None)
        self.update_cfg({"apps": apps})
        if str(appId) == self.running_app:
            await self._push(None)

    async def uninstall(self) -> None:
        if self.cfg.get("perfBaseline"):
            await self._performance(None)
