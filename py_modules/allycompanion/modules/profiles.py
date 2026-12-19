"""Game profiles: per-game operating mode, lighting, vibration strength, performance profile, CPU boost and fan curve.

Each entry holds optional parts. When the game starts, the parts go to the matching modules as
overrides (operating_mode, lighting, vibration, cpu_boost, fan); when it ends, the overrides are
cleared, like Armoury Crate's game profiles switch the operating mode per game. The
performance profile is set through steamos-manager: Steam keeps a single global platform profile,
so the one active at game start is restored when the game ends. Per-game speaker presets stay
with the audio module (its perApp list), which the UI shows next to these. Every part is checked
like the module's own setting when it is stored, whether it comes from the UI or a file.

Battery and charger: with "powerSplit" on, every part can also be set per power source
(power.ac, power.battery). The current source's parts apply when no game part covers them; a
game's part is laid over the source's one key by key. A "display" part (brightness, refresh rate,
frame limit, VRR) goes to the frontend as a "power_display" event when the source changes, since
those are Steam's settings. The source follows power_supply uevents.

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
from .lighting import on_charger
from .operating_mode import clean_values as clean_mode
from .vibration import clamp

# part name -> module that takes it as an override
OVERRIDES = {"mode": "operating_mode", "lighting": "lighting", "vibration": "vibration", "cpuBoost": "cpu_boost",
             "fan": "fan"}
PARTS = (*OVERRIDES, "performance")
POWER_PARTS = (*PARTS, "display")
SOURCES = ("ac", "battery")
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


def _num(v: Any, lo: int, hi: int) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return max(lo, min(hi, int(round(v))))


def clean_display(values: Any) -> Optional[Dict[str, Any]]:
    """Steam display settings of a power source: brightness %, refresh Hz, frame limit (0: off), VRR."""
    if not isinstance(values, dict):
        return None
    out: Dict[str, Any] = {}
    for key, lo, hi in (("brightness", 0, 100), ("refresh", 30, 240), ("fps", 0, 240)):
        n = _num(values.get(key), lo, hi)
        if n is not None:
            out[key] = n
    if isinstance(values.get("vrr"), bool):
        out["vrr"] = values["vrr"]
    return out or None


def clean_part(part: str, values: Any) -> Optional[Dict[str, Any]]:
    """One part of a game profile, checked like the module's own setting; None: not usable."""
    if not isinstance(values, dict):
        return None
    if part == "display":
        return clean_display(values)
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


def clean_power(power: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {src: {} for src in SOURCES}
    for src in SOURCES:
        entry = power.get(src) if isinstance(power, dict) else None
        for p in POWER_PARTS:
            v = clean_part(p, entry.get(p)) if isinstance(entry, dict) else None
            if v is not None:
                out[src][p] = v
    return out


def layer(base: Optional[Dict[str, Any]], top: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """A game entry laid over a power source's parts, part by part and key by key."""
    if not base:
        return top
    out: Dict[str, Any] = {}
    for p in PARTS:
        b, t = (base or {}).get(p), (top or {}).get(p)
        if b and t:
            merged = clean_part(p, {**b, **t})
            out[p] = merged if merged is not None else t
        elif b or t:
            out[p] = t or b
    return out or None


def get_perf_profile() -> Optional[str]:
    v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", user_bus=True)
    return str(v) if v else None


def set_perf_profile(profile: str) -> None:
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE, "PerformanceProfile", "s", profile, True)


class Profiles(Module):
    id = "profiles"
    title = "Game profiles"
    defaults = {"apps": {}, "perfBaseline": None, "power": {"ac": {}, "battery": {}}, "powerSplit": False}

    def __init__(self) -> None:
        super().__init__()
        self.running_app: Optional[str] = None
        self._perf_profiles: Optional[list] = None
        self.source = "ac"  # current power source: ac or battery

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["apps"] = clean_apps(cfg.get("apps"))
        cfg["power"] = clean_power(cfg.get("power"))
        cfg["powerSplit"] = cfg.get("powerSplit") is True
        b = cfg.get("perfBaseline")
        cfg["perfBaseline"] = b if isinstance(b, str) and PERF_PROFILE.match(b) else None

    def actions(self):
        return {"set_app": self.set_app, "remove_app": self.remove_app, "battery_saver": self.battery_saver,
                "set_power": self.set_power, "set_power_split": self.set_power_split}

    def power(self) -> Dict[str, Dict[str, Any]]:
        return clean_power(self.cfg.get("power"))

    def split(self) -> bool:
        return self.cfg.get("powerSplit") is True

    def merged(self, app_id: Optional[str]) -> Optional[Dict[str, Any]]:
        """What applies now: the game's parts over the current power source's parts."""
        entry = self.apps().get(app_id) if app_id else None
        base = self.power().get(self.source) if self.split() else None
        return layer(base, entry)

    def display(self) -> Optional[Dict[str, Any]]:
        return self.power().get(self.source, {}).get("display") if self.split() else None

    def apps(self) -> Dict[str, Any]:
        a = self.cfg.get("apps")
        return dict(a) if isinstance(a, dict) else {}

    def details(self) -> Dict[str, Any]:
        if not self._perf_profiles:  # steamos-manager may not be up yet: ask again next time
            v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, PERF_IFACE,
                                      "AvailablePerformanceProfiles", user_bus=True)
            self._perf_profiles = [str(x) for x in v] if isinstance(v, list) else []
        return {"apps": self.apps(), "runningApp": self.running_app, "performanceProfiles": self._perf_profiles,
                "performanceProfile": get_perf_profile(), "power": self.power(), "powerSplit": self.split(),
                "powerSource": self.source}

    async def start(self) -> None:
        self.source = "ac" if await asyncio.to_thread(on_charger) else "battery"
        # a game's profile may still be active from before a restart of the plugin
        if self.cfg.get("perfBaseline"):
            await self._performance(None)
        if self.split():
            await self._push(self.merged(self.running_app))
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power_event)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power_event)

    async def on_resume(self, slept_s: float) -> None:
        await self._on_power_event({})  # plugged in or out while asleep

    async def _on_power_event(self, _event: Dict[str, Any]) -> None:
        source = "ac" if await asyncio.to_thread(on_charger) else "battery"
        if source == self.source:
            return
        self.source = source
        logger.info("[profiles] power source %s", source)
        if self.split():
            await self._push(self.merged(self.running_app))
            await self._emit_display()
        await self.notify()

    async def _emit_display(self) -> None:
        if self.ctx:
            await self.ctx.emit("power_display", {"source": self.source, "display": self.display()})

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        self.running_app = app_id
        await self._push(self.merged(app_id))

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
            await self._push(self.merged(app_id))

    async def set_power(self, source: str, part: str, values: Optional[Dict[str, Any]] = None) -> None:
        """Set (values) or clear (None) one part of a power source's settings."""
        if source not in SOURCES:
            raise ValueError(f"unknown power source {source!r}")
        if part not in POWER_PARTS:
            raise ValueError(f"unknown part {part!r}")
        power = self.power()
        if values:
            clean = clean_part(part, values)
            if clean is None:
                raise ValueError(f"invalid {part} settings")
            power[source][part] = clean
        else:
            power[source].pop(part, None)
        self.update_cfg({"power": power})
        # a display value is Steam's: the frontend that changed it applies it itself
        if source == self.source and self.split() and part != "display":
            await self._push(self.merged(self.running_app))

    async def set_power_split(self, on: bool) -> None:
        """Separate settings for battery and charger. Turning it on starts both from nothing set."""
        if bool(on) == self.split():
            return
        self.update_cfg({"powerSplit": bool(on)})
        await self._push(self.merged(self.running_app))
        if on:
            await self._emit_display()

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
            await self._push(self.merged(app_id))
        return {"parts": list(parts)}

    async def remove_app(self, appId: str) -> None:  # noqa: N803
        apps = self.apps()
        apps.pop(str(appId), None)
        self.update_cfg({"apps": apps})
        if str(appId) == self.running_app:
            await self._push(self.merged(None))

    async def uninstall(self) -> None:
        if self.cfg.get("perfBaseline"):
            await self._performance(None)
