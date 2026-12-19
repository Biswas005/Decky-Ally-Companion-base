"""Battery and firmware power settings.

The charge limit goes through steamos-manager (BatteryChargeLimit1 on the session bus), the same
interface Steam's own setting uses, so both always agree. asus-armoury adds the MCU power saving
switch (with it on, the controller MCU loses its settings in sleep, which the vibration and
lighting modules re-send) and the POST boot sound.

"Charge to 100 % once" lifts the limit until the battery reports full, then puts it back. The
health history keeps one sample per day (full and design energy), read from sysfs once an hour.

Usage tracking samples the battery energy every minute. While a game runs on battery, the energy
used and the time are added to that game's totals, which give its average draw and the time left
at the current charge. Across a sleep, the drop between the last sample before and the first after
it is kept as the sleep drain (last SLEEP_MAX sleeps). "Full charge every week" starts the
"charge to 100 % once" on the chosen weekday, which keeps the battery gauge calibrated.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import dbus, sysfs
from ..constants import STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH
from ..log import logger
from ..module import Module, cancel_task

BAT = "sys/class/power_supply/BAT0"
ARMOURY = "sys/class/firmware-attributes/asus-armoury/attributes"
CHARGE_IFACE = f"{STEAMOS_MANAGER_BUS}.BatteryChargeLimit1"
HISTORY_CHECK_S = 3600
HISTORY_MAX = 400
FULL_ONCE_POLL_S = 120
MIN_LIMIT = 10  # sanity bound for stored values
DEFAULT_MIN_LIMIT = 50  # when steamos-manager suggests none
USAGE_POLL_S = 60
SAVE_EVERY = 10
GAMES_MAX = 100
SLEEP_MAX = 20
MIN_SLEEP_S = 300  # shorter sleeps say nothing about the drain
MIN_GAME_S = 600  # a game's estimate needs this much time on battery
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def armoury(name: str) -> Optional[str]:
    return sysfs.read_str(sysfs.p(f"{ARMOURY}/{name}/current_value"))


def set_armoury(name: str, value: str) -> None:
    path = sysfs.p(f"{ARMOURY}/{name}/current_value")
    if not os.path.exists(path):
        raise OSError(f"asus-armoury attribute {name} not available")
    sysfs.write_str(path, value)


def battery_info() -> Dict[str, Any]:
    def rd(name: str) -> Optional[int]:
        return sysfs.read_int(sysfs.p(f"{BAT}/{name}"))

    full, design = rd("energy_full"), rd("energy_full_design")
    cycles = rd("cycle_count")
    return {
        "capacity": rd("capacity"),
        "status": sysfs.read_str(sysfs.p(f"{BAT}/status")),
        "healthPct": round(100.0 * full / design, 1) if full and design else None,
        "energyFullWh": round(full / 1e6, 1) if full else None,
        "energyDesignWh": round(design / 1e6, 1) if design else None,
        "cycles": cycles if cycles else None,  # the firmware reports 0
        "powerW": round((rd("power_now") or 0) / 1e6, 1),
    }


def energy_now() -> Optional[Tuple[float, bool]]:
    """(Wh in the battery, discharging) or None."""
    e = sysfs.read_int(sysfs.p(f"{BAT}/energy_now"))
    if e is None:
        return None
    return e / 1e6, sysfs.read_str(sysfs.p(f"{BAT}/status")) == "Discharging"


def add_usage(games: Dict[str, Dict[str, float]], app: str, wh: float, seconds: float) -> Dict[str, Dict[str, float]]:
    """games with wh/seconds added to app; the least recently used ones go beyond GAMES_MAX."""
    out = {k: dict(v) for k, v in games.items()}
    g = out.pop(app, {"wh": 0.0, "s": 0.0})
    g = {"wh": round(g["wh"] + max(0.0, wh), 4), "s": round(g["s"] + max(0.0, seconds), 1)}
    out[app] = g  # last = most recent
    while len(out) > GAMES_MAX:
        out.pop(next(iter(out)))
    return out


def game_estimate(g: Optional[Dict[str, float]], energy_wh: Optional[float]) -> Optional[Dict[str, float]]:
    """Average watts and hours left at energy_wh, once the game has MIN_GAME_S on battery."""
    if not g or g.get("s", 0) < MIN_GAME_S or g.get("wh", 0) <= 0:
        return None
    watts = g["wh"] / (g["s"] / 3600)
    out = {"watts": round(watts, 1), "hours": round(g["s"] / 3600, 1)}
    if energy_wh:
        out["leftH"] = round(energy_wh / watts, 2)
    return out


def sleep_entry(before: Tuple[float, float, bool], after_wh: float, slept_s: float, now: float) -> Optional[Dict[str, Any]]:
    """before: (Wh, time, discharging) from the last sample before the sleep."""
    wh, _, discharging = before
    if slept_s < MIN_SLEEP_S or not discharging or after_wh > wh:
        return None  # short, or charged during the sleep
    drop = wh - after_wh
    return {"t": time.strftime("%Y-%m-%d %H:%M", time.localtime(now)), "h": round(slept_s / 3600, 2),
            "wh": round(drop, 2), "w": round(drop / (slept_s / 3600), 2)}


def clean_games(v: Any) -> Dict[str, Dict[str, float]]:
    out: Dict[str, Dict[str, float]] = {}
    for k, g in (v.items() if isinstance(v, dict) else []):
        if isinstance(k, str) and k.isdigit() and len(k) <= 20 and isinstance(g, dict):
            wh, s = _number(g.get("wh")), _number(g.get("s"))
            if wh is not None and s is not None and wh >= 0 and s >= 0:
                out[k] = {"wh": wh, "s": s}
    return dict(list(out.items())[-GAMES_MAX:])


def clean_sleeps(v: Any) -> List[Dict[str, Any]]:
    out = []
    for e in v if isinstance(v, list) else []:
        if isinstance(e, dict) and isinstance(e.get("t"), str) and len(e["t"]) <= 20 \
                and all(_number(e.get(k)) is not None for k in ("h", "wh", "w")):
            out.append({"t": e["t"], "h": _number(e["h"]), "wh": _number(e["wh"]), "w": _number(e["w"])})
    return out[-SLEEP_MAX:]


def weekly_due(weekday: Optional[int], last: Optional[str], now: time.struct_time) -> bool:
    if weekday is None or now.tm_wday != weekday:
        return False
    return last != time.strftime("%Y-%m-%d", now)


def history_sample(info: Dict[str, Any], day: str) -> Optional[Dict[str, Any]]:
    if info.get("healthPct") is None:
        return None
    return {"d": day, "h": info["healthPct"], "e": info["energyFullWh"], "c": info.get("cycles")}


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def clean_history(history: Any) -> List[Dict[str, Any]]:
    """Samples as history_sample writes them; anything else is dropped."""
    out = []
    for s in history if isinstance(history, list) else []:
        if not isinstance(s, dict) or not isinstance(s.get("d"), str) or not _DAY.match(s["d"]) or _number(s.get("h")) is None:
            continue
        c = s.get("c")
        out.append({"d": s["d"], "h": _number(s["h"]), "e": _number(s.get("e")),
                    "c": c if isinstance(c, int) and not isinstance(c, bool) and c >= 0 else None})
    return out[-HISTORY_MAX:]


def add_sample(history: List[Dict[str, Any]], sample: Optional[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    """The history with today's sample appended, or None when today is already in it."""
    if sample is None or (history and history[-1].get("d") == sample["d"]):
        return None
    return (list(history) + [sample])[-HISTORY_MAX:]


class Battery(Module):
    id = "battery"
    title = "Battery"
    defaults: Dict[str, Any] = {"fullOnce": None, "history": [], "games": {}, "sleeps": [], "fullWeekday": None,
                                "fullWeeklyLast": None}

    def __init__(self) -> None:
        super().__init__()
        self._history_task: Optional[asyncio.Task] = None
        self._full_task: Optional[asyncio.Task] = None
        self._usage_task: Optional[asyncio.Task] = None
        self._last: Optional[Tuple[float, float, bool]] = None  # (Wh, time, discharging) of the last sample
        self._app: Optional[str] = None
        self._unsaved = 0
        self._gap_before: Optional[Tuple[float, float, bool]] = None  # last sample before a gap (sleep)

    def normalize(self, cfg: Dict[str, Any]) -> None:
        full = cfg.get("fullOnce")
        ok = isinstance(full, int) and not isinstance(full, bool) and MIN_LIMIT <= full < 100
        cfg["fullOnce"] = full if ok else None
        cfg["history"] = clean_history(cfg.get("history"))
        cfg["games"] = clean_games(cfg.get("games"))
        cfg["sleeps"] = clean_sleeps(cfg.get("sleeps"))
        wd = cfg.get("fullWeekday")
        cfg["fullWeekday"] = wd if isinstance(wd, int) and not isinstance(wd, bool) and 0 <= wd <= 6 else None
        last = cfg.get("fullWeeklyLast")
        cfg["fullWeeklyLast"] = last if isinstance(last, str) and _DAY.match(last) else None

    def actions(self):
        return {"set_charge_limit": self.set_charge_limit, "set_mcu_powersave": self.set_mcu_powersave,
                "set_boot_sound": self.set_boot_sound, "charge_full_once": self.charge_full_once,
                "cancel_full_once": self.cancel_full_once, "set_full_weekday": self.set_full_weekday,
                "clear_usage": self.clear_usage}

    def supported(self) -> Tuple[bool, str]:
        if not os.path.isdir(sysfs.p(BAT)):
            return False, "no battery"
        return True, ""

    def details(self) -> Dict[str, Any]:
        limit = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, CHARGE_IFACE, "MaxChargeLevel", user_bus=True)
        minimum = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, CHARGE_IFACE,
                                        "SuggestedMinimumLimit", user_bus=True)
        mcu, sound = armoury("mcu_powersave"), armoury("boot_sound")
        return {
            **battery_info(),
            "chargeLimit": limit if isinstance(limit, int) and limit > 0 else None,
            "chargeLimitSupported": limit is not None,
            "chargeLimitMin": minimum if isinstance(minimum, int) else 50,
            "mcuPowersave": None if mcu is None else mcu == "1",
            "bootSound": None if sound is None else sound == "1",
            "pendingReboot": armoury("pending_reboot") == "1",
            "fullOnce": self.cfg.get("fullOnce") is not None,
            "history": self.cfg.get("history") or [],
            "fullWeekday": self.cfg.get("fullWeekday"),
            "sleeps": self.cfg.get("sleeps") or [],
            "runningApp": self._app,
            "runningEstimate": game_estimate((self.cfg.get("games") or {}).get(self._app or ""),
                                             (energy_now() or (None, False))[0]),
            "games": self.game_list(),
        }

    def game_list(self) -> List[Dict[str, Any]]:
        energy = (energy_now() or (None, False))[0]
        out = []
        for app, g in reversed(list((self.cfg.get("games") or {}).items())):
            est = game_estimate(g, energy)
            if est:
                out.append({"appId": app, **est})
        return out[:20]

    async def start(self) -> None:
        self._history_task = asyncio.get_running_loop().create_task(self._history_loop())
        self._usage_task = asyncio.get_running_loop().create_task(self._usage_loop())
        if self.cfg.get("fullOnce") is not None:
            self._watch_full()

    async def stop(self) -> None:
        await cancel_task(self._history_task)
        await cancel_task(self._full_task)
        await cancel_task(self._usage_task)
        self.flush()

    # ------------------------------------------------------------- usage and sleep drain
    def _take_sample(self) -> None:
        """Add the energy used since the last sample to the running game, then remember this one."""
        cur = energy_now()
        now = time.time()
        if cur is None:
            self._last = None
            return
        wh, discharging = cur
        if self._last is not None:
            lwh, lt, ldis = self._last
            dt = now - lt
            if dt > 3 * USAGE_POLL_S:
                self._gap_before = self._last  # the loop woke up before the resume hook ran
            elif self._app is not None and ldis and discharging and 0 < dt and wh <= lwh:
                self.cfg["games"] = add_usage(self.cfg.get("games") or {}, self._app, lwh - wh, dt)
                self._unsaved += 1
                if self._unsaved >= SAVE_EVERY:  # settings.json is not rewritten every minute
                    self.flush()
        self._last = (wh, now, discharging)

    def flush(self) -> None:
        if self._unsaved:
            self._unsaved = 0
            self.save()

    def unload(self) -> None:
        self.flush()

    async def _usage_loop(self) -> None:
        while True:
            await asyncio.to_thread(self._take_sample)
            await asyncio.sleep(USAGE_POLL_S)

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        await asyncio.to_thread(self._take_sample)  # the minute so far belongs to the previous game
        await asyncio.to_thread(self.flush)
        self._app = app_id

    async def on_resume(self, slept_s: float) -> None:
        before = self._gap_before or self._last
        self._gap_before = None
        cur = await asyncio.to_thread(energy_now)
        self._last = None  # the gap is the sleep, not game time
        if before is not None and cur is not None:
            entry = sleep_entry(before, cur[0], slept_s, time.time())
            if entry:
                self.update_cfg({"sleeps": (list(self.cfg.get("sleeps") or []) + [entry])[-SLEEP_MAX:]})
                logger.info("[battery] sleep of %.1f h used %.2f Wh", entry["h"], entry["wh"])
        await asyncio.to_thread(self._take_sample)

    async def clear_usage(self) -> None:
        self.update_cfg({"games": {}, "sleeps": []})

    async def set_full_weekday(self, weekday: Optional[int] = None) -> None:
        ok = isinstance(weekday, int) and not isinstance(weekday, bool) and 0 <= weekday <= 6
        self.update_cfg({"fullWeekday": weekday if ok else None})
        await self._weekly_check()

    async def _weekly_check(self) -> None:
        if not weekly_due(self.cfg.get("fullWeekday"), self.cfg.get("fullWeeklyLast"), time.localtime()):
            return
        if self.cfg.get("fullOnce") is not None:
            return
        limit = await asyncio.to_thread(self._read_limit)
        if not isinstance(limit, int) or limit <= 0:
            return  # no limit set: it charges to 100 % anyway
        self.update_cfg({"fullWeeklyLast": time.strftime("%Y-%m-%d")})
        try:
            await self.charge_full_once()
            logger.info("[battery] weekly full charge started")
        except Exception as e:  # noqa: BLE001
            logger.warning("[battery] weekly full charge failed: %s", e)

    async def _history_loop(self) -> None:
        while True:
            new = add_sample(self.cfg.get("history") or [],
                             history_sample(await asyncio.to_thread(battery_info), time.strftime("%Y-%m-%d")))
            if new is not None:
                self.update_cfg({"history": new})
            await self._weekly_check()
            await asyncio.sleep(HISTORY_CHECK_S)

    @staticmethod
    def _read_limit() -> Optional[int]:
        v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, CHARGE_IFACE, "MaxChargeLevel", user_bus=True)
        return v if isinstance(v, int) else None

    async def charge_full_once(self) -> None:
        if self.cfg.get("fullOnce") is not None:
            return
        limit = await asyncio.to_thread(self._read_limit)
        if not isinstance(limit, int) or limit <= 0:
            raise RuntimeError("no charge limit is set")
        await self._write_limit(None)
        self.update_cfg({"fullOnce": limit})  # only once the limit is really lifted
        logger.info("[battery] charging to 100 %% once, then back to %d %%", limit)
        self._watch_full()

    async def cancel_full_once(self) -> None:
        prev = self.cfg.get("fullOnce")
        await cancel_task(self._full_task)
        if prev is not None:
            await self._write_limit(int(prev))
            self.update_cfg({"fullOnce": None})

    def _watch_full(self) -> None:
        if self._full_task is None or self._full_task.done():
            self._full_task = asyncio.get_running_loop().create_task(self._full_loop())

    async def _full_loop(self) -> None:
        while self.cfg.get("fullOnce") is not None:
            if (await asyncio.to_thread(self._read_limit) or -1) > 0:
                # someone set a limit meanwhile (Steam's own setting): theirs stays
                self.update_cfg({"fullOnce": None})
                await self.notify()
                return
            info = await asyncio.to_thread(battery_info)
            if info.get("status") == "Full" or (info.get("capacity") or 0) >= 100:
                prev = int(self.cfg["fullOnce"])
                await self._write_limit(prev)
                self.update_cfg({"fullOnce": None})
                logger.info("[battery] full; charge limit back to %d %%", prev)
                await self.notify()
                return
            await asyncio.sleep(FULL_ONCE_POLL_S)

    async def set_charge_limit(self, level: Optional[int] = None) -> None:
        """The slider: a limit chosen by hand ends a running "charge to 100 % once"."""
        if self.cfg.get("fullOnce") is not None:
            await cancel_task(self._full_task)
            self.update_cfg({"fullOnce": None})
        await self._write_limit(level)

    @staticmethod
    def _min_limit() -> int:
        v = dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, CHARGE_IFACE, "SuggestedMinimumLimit",
                                  user_bus=True)
        return v if isinstance(v, int) and 0 < v < 100 else DEFAULT_MIN_LIMIT

    async def _write_limit(self, level: Optional[int]) -> None:
        """level None or 100: no limit; never below steamos-manager's suggested minimum."""
        if level is None or int(level) >= 100:
            value = -1
        else:
            value = max(await asyncio.to_thread(self._min_limit), int(level))
        await asyncio.to_thread(dbus.set_property, STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, CHARGE_IFACE,
                                "MaxChargeLevel", "i", value, True)
        logger.info("[battery] charge limit %s", "off" if value < 0 else f"{value}%")

    async def set_mcu_powersave(self, on: bool) -> None:
        set_armoury("mcu_powersave", "1" if on else "0")
        logger.info("[battery] MCU power saving %s", "on" if on else "off")

    async def set_boot_sound(self, on: bool) -> None:
        set_armoury("boot_sound", "1" if on else "0")
