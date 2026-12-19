"""CPU boost: keep boost off and keep the frequency cap applied.

Ported from the CPU Boost Fix of Ally Fix (https://github.com/lonsdaleite/Ally-Fix, MIT).

On the ROG Xbox Ally X (amd-pstate) every charger plug/unplug makes the firmware drop the
scaling_max_freq cap on all cores although boost is off. Re-writing scaling_max_freq on every
policy re-sends the cap. The slip can come back ~10 s after the event, so the cores are watched
for a while and kicked again when they go over the cap.

On the ROG Ally X (Z1 Extreme) the cap survives charger events (measured with four loaded cores:
cap, CPPC max_perf and core clocks unchanged across unplug and replug), so there the module only
keeps boost off; the cap refresh is not offered.

On the ROG Xbox Ally (RC73YA, Ryzen Z2 A) the cpufreq driver may only offer boost per policy
(amd-pstate since Linux 6.11 has policyN/boost and no global switch), so the module falls back to
writing every policy's boost file when the global one is missing. Whether the cap slips on charger
events there is not measured yet; it is treated like the Xbox Ally X until the built-in
measurement ("Test the cap on charger events") has run: with boost off and a game loading the CPU,
the next charger plug is watched for MEASURE_WINDOW_S without re-sending the cap. Cores above the
cap mean it slips; cores that reached the cap without passing it mean it holds; cores that never
came near the cap leave the result open (no load). The result is stored per board.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import device, sysfs
from ..log import logger
from ..module import Module, cancel_task

BOOST = "sys/devices/system/cpu/cpufreq/boost"
POLICY_BOOST_GLOB = "sys/devices/system/cpu/cpufreq/policy[0-9]*/boost"
POLICY_GLOB = "sys/devices/system/cpu/cpu[0-9]*/cpufreq"
COOLING_GLOB = "sys/class/thermal/cooling_device*"
KICK_STEP_KHZ = 30_000
OVER_CAP_TOLERANCE_KHZ = 50_000
DEBOUNCE_S = 1.0
WATCH_WINDOW_S = 30.0
WATCH_POLL_S = 2.0
MEASURE_ARM_S = 600.0  # how long the test waits for a charger event
MEASURE_WINDOW_S = 40.0
MEASURE_POLL_S = 1.0
LOADED_SHARE = 0.9  # a core at 90 % of the cap counts as loaded
_CPU_RE = re.compile(r"/cpu(\d+)/cpufreq$")


def policies() -> List[str]:
    found = [(int(m.group(1)), p) for p in sysfs.sorted_glob(POLICY_GLOB) if (m := _CPU_RE.search(p))]
    return [p for _, p in sorted(found)]


def policy_boost_files() -> List[str]:
    return sysfs.sorted_glob(POLICY_BOOST_GLOB)


def boost_available() -> bool:
    return os.path.exists(sysfs.p(BOOST)) or bool(policy_boost_files())


def read_boost() -> Optional[str]:
    """"0" when boost is off everywhere, "1" when it is on anywhere, None when not readable."""
    if os.path.exists(sysfs.p(BOOST)):
        return sysfs.read_str(sysfs.p(BOOST))
    values = [sysfs.read_str(f) for f in policy_boost_files()]
    values = [v for v in values if v is not None]
    if not values:
        return None
    return "1" if any(v != "0" for v in values) else "0"


def write_boost(value: str) -> None:
    if os.path.exists(sysfs.p(BOOST)):
        sysfs.write_str(sysfs.p(BOOST), value)
        return
    files = policy_boost_files()
    if not files:
        raise RuntimeError("cpufreq boost control not available")
    for f in files:
        sysfs.write_str(f, value)


def refresh_processor_cooling() -> int:
    """Have the ACPI processor cooling devices recompute their frequency limit; returns how many.

    The kernel keeps that limit as a share of cpuinfo_max_freq taken when the cooling state was last
    set, and boost does not update it. Set while boost was off, it holds every core at the base clock
    once boost is back on (RC73XA, Linux 7.2: 2.0 instead of 5.1 GHz). Writing the current state
    again recomputes it; the throttling level stays the same."""
    done = 0
    for d in sysfs.sorted_glob(COOLING_GLOB):
        if sysfs.read_str(os.path.join(d, "type")) != "Processor":
            continue
        state = sysfs.read_str(os.path.join(d, "cur_state"))
        if state is not None and sysfs.try_write(os.path.join(d, "cur_state"), state, "[cpu_boost]"):
            done += 1
    return done


class CpuBoost(Module):
    id = "cpu_boost"
    title = "CPU boost off"
    toggle = True
    defaults: Dict[str, Any] = {"enabled": False, "refreshOnCharger": True, "capTest": None}

    def __init__(self) -> None:
        super().__init__()
        self._watch_task: Optional[asyncio.Task] = None
        self._watch_until = 0.0
        self._kick_requested = False
        self._kicks = 0
        self._last_kick = ""
        self._override: Optional[bool] = None  # game profile: True = keep boost off, False = boost on
        self._measure_until = 0.0  # loop time until which a charger event starts the cap test
        self._measure_task: Optional[asyncio.Task] = None
        self._measure_state = ""  # "", "armed", "running"

    @property
    def active(self) -> bool:
        """Whether boost is kept off right now: the setting, unless a game profile says otherwise."""
        return self.enabled if self._override is None else self._override

    async def reapply_if_enabled(self, force: bool = False) -> None:
        if not self.active or not self.supported()[0]:
            return
        try:
            await self.apply()
            self.last_error = ""
        except Exception as e:  # noqa: BLE001
            logger.exception("[cpu_boost] apply failed")
            self.last_error = str(e)

    async def set_enabled(self, on: bool) -> None:
        """The switch on the page; a running game's profile still decides while it runs."""
        self.update_cfg({"enabled": bool(on)})
        self.last_error = ""
        try:
            await (self.apply() if self.active else self.revert())
        except Exception as e:  # noqa: BLE001
            logger.exception("[%s] %s failed", self.id, "apply" if self.active else "revert")
            self.last_error = str(e)

    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        """Game profile {"boost": bool}; None goes back to the setting."""
        new = None if not isinstance(values, dict) or "boost" not in values else not bool(values["boost"])
        if new == self._override:
            return
        before = self.active
        self._override = new
        if self.active:
            await self.reapply_if_enabled()
        elif before:
            await self.revert()

    def set_options(self, opts: Dict[str, Any]) -> bool:
        if "refreshOnCharger" in opts:
            self.update_cfg({"refreshOnCharger": bool(opts["refreshOnCharger"])})
        return False

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["capTest"] = clean_cap_test(cfg.get("capTest"))

    def actions(self):
        return {"refresh_now": self.refresh_now, "start_cap_test": self.start_cap_test,
                "cancel_cap_test": self.cancel_cap_test, "forget_cap_test": self.forget_cap_test}

    def measured(self) -> Optional[Dict[str, Any]]:
        """The stored cap test result for this board, if conclusive."""
        r = self.cfg.get("capTest")
        if isinstance(r, dict) and r.get("board") == device.board() and r.get("result") in ("slips", "holds"):
            return r
        return None

    def cap_slips(self) -> bool:
        """Whether the firmware may drop the cap on charger events: the measured result for this
        board, else the known value per board (unknown boards: assume so)."""
        r = self.measured()
        if r is not None:
            return r["result"] == "slips"
        return not device.cap_holds_on_charger()

    def supported(self) -> Tuple[bool, str]:
        if not boost_available():
            return False, "cpufreq boost control not available"
        if "asus" not in sysfs.dmi("sys_vendor").lower():
            return False, "only for ASUS devices"
        return True, ""

    def is_applied(self) -> bool:
        return read_boost() == "0"

    async def apply(self) -> None:
        write_boost("0")
        logger.info("[cpu_boost] boost disabled")
        if self.cap_slips():
            await self.kick_cap("apply")

    async def revert(self) -> None:
        # A kick in flight puts the old cap back when it ends: let it end before the cap is lifted.
        await cancel_task(self._watch_task)
        self._watch_task = None
        async with self._lock:
            write_boost("1")
            # The re-sent cap is a frequency-QoS request that survives boost=1; lift it explicitly.
            lifted = 0
            for pol in policies():
                hw_max = sysfs.read_int(os.path.join(pol, "cpuinfo_max_freq"))
                if hw_max is not None and sysfs.try_write(os.path.join(pol, "scaling_max_freq"), str(hw_max), "[cpu_boost]"):
                    lifted += 1
            cooling = refresh_processor_cooling()
        logger.info("[cpu_boost] boost enabled, cap lifted on %d policies, %d processor cooling limits refreshed",
                    lifted, cooling)

    def details(self) -> Dict[str, Any]:
        return {"boost": read_boost(), "capSlips": self.cap_slips(), "capTest": self.cfg.get("capTest"),
                "capTestState": self._measure_state, "capMeasured": self.measured() is not None,
                "refreshOnCharger": bool(self.cfg.get("refreshOnCharger", True)),
                "overCapCores": self.over_cap_count(), "policies": len(policies()), "kicks": self._kicks,
                "lastKick": self._last_kick, "override": self._override,
                "watching": self._watch_task is not None and not self._watch_task.done()}

    async def start(self) -> None:
        await self.reapply_if_enabled()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power_event)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power_event)
        await cancel_task(self._watch_task)
        self._watch_task = None
        await cancel_task(self._measure_task)
        self._measure_task = None
        self._measure_state = ""

    async def on_resume(self, slept_s: float) -> None:
        await self.reapply_if_enabled()

    async def refresh_now(self) -> None:
        if not self.active:
            raise RuntimeError("CPU boost off is not enabled")
        if not self.cap_slips():
            raise RuntimeError("Not needed on this device: the cap survives charger events")
        self.schedule_refresh("manual")

    # ------------------------------------------------------------- cap refresh
    def over_cap_count(self) -> int:
        n = 0
        for pol in policies():
            cur = sysfs.read_int(os.path.join(pol, "scaling_cur_freq"))
            mx = sysfs.read_int(os.path.join(pol, "scaling_max_freq"))
            if cur is not None and mx is not None and cur > mx + OVER_CAP_TOLERANCE_KHZ:
                n += 1
        return n

    def _cap_slipped(self) -> bool:
        return read_boost() != "0" or self.over_cap_count() > 0

    async def kick_cap(self, reason: str) -> None:
        """Re-send scaling_max_freq on every policy."""
        async with self._lock:
            if read_boost() != "0":
                write_boost("0")
            saved = []
            try:
                for pol in policies():
                    path = os.path.join(pol, "scaling_max_freq")
                    mx = sysfs.read_int(path)
                    if mx is not None and sysfs.try_write(path, str(mx - KICK_STEP_KHZ), "[cpu_boost]"):
                        saved.append((path, mx))
                await asyncio.sleep(0.2)
            finally:
                for path, mx in saved:  # restore even when cancelled mid-kick
                    sysfs.try_write(path, str(mx), "[cpu_boost]")
            self._kicks += 1
            self._last_kick = reason
            logger.info("[cpu_boost] cap kicked on %d policies (%s)", len(saved), reason)

    async def _on_power_event(self, event: Dict[str, str]) -> None:
        if event.get("ACTION") == "change" and event.get("POWER_SUPPLY_TYPE") == "Mains" and self._measure_armed():
            self._measure_state = "running"
            self._measure_task = asyncio.get_running_loop().create_task(self._measure())
            return  # no kick: the test watches what the firmware does on its own
        if not self.active or not self.cap_slips() or not self.cfg.get("refreshOnCharger", True):
            return
        if event.get("ACTION") != "change" or event.get("POWER_SUPPLY_TYPE") != "Mains":
            return
        self.schedule_refresh("charger")

    def schedule_refresh(self, reason: str) -> None:
        loop = asyncio.get_running_loop()
        self._watch_until = loop.time() + WATCH_WINDOW_S
        if self._watch_task is None or self._watch_task.done():
            self._watch_task = loop.create_task(self._watch(reason))
        else:
            self._kick_requested = True  # every event gets its own kick

    async def _watch(self, reason: str) -> None:
        loop = asyncio.get_running_loop()
        await asyncio.sleep(DEBOUNCE_S)
        self._kick_requested = False
        await self.kick_cap(reason)
        await self.notify()
        while loop.time() < self._watch_until:
            await asyncio.sleep(WATCH_POLL_S)
            if not self.active:
                return
            if self._kick_requested:
                self._kick_requested = False
                await self.kick_cap(f"{reason}:event")
            elif self._cap_slipped():
                await self.kick_cap(f"{reason}:recheck")
                self._watch_until = loop.time() + WATCH_WINDOW_S  # the firmware is still settling
        await self.notify()

    # ------------------------------------------------------------- cap test
    def _measure_armed(self) -> bool:
        if self._measure_state != "armed":
            return False
        if asyncio.get_running_loop().time() > self._measure_until:
            self._measure_state = ""
            return False
        return True

    async def start_cap_test(self) -> None:
        """Wait for the next charger plug or unplug and watch the cap without re-sending it."""
        if not self.active:
            raise RuntimeError("Switch on \"Keep CPU boost off\" first")
        if self._measure_state == "running":
            return
        self._measure_until = asyncio.get_running_loop().time() + MEASURE_ARM_S
        self._measure_state = "armed"
        logger.info("[cpu_boost] cap test armed for %ds", int(MEASURE_ARM_S))

    async def cancel_cap_test(self) -> None:
        await cancel_task(self._measure_task)
        self._measure_task = None
        self._measure_state = ""

    async def forget_cap_test(self) -> None:
        await self.cancel_cap_test()
        self.update_cfg({"capTest": None})

    def _sample(self) -> Tuple[int, int, bool]:
        """(cores above the cap, cores at 90 % of the cap or more, boost on)."""
        over = loaded = 0
        for pol in policies():
            cur = sysfs.read_int(os.path.join(pol, "scaling_cur_freq"))
            mx = sysfs.read_int(os.path.join(pol, "scaling_max_freq"))
            if cur is None or mx is None:
                continue
            if cur > mx + OVER_CAP_TOLERANCE_KHZ:
                over += 1
            if cur >= mx * LOADED_SHARE:
                loaded += 1
        return over, loaded, read_boost() != "0"

    async def _measure(self) -> None:
        loop = asyncio.get_running_loop()
        end = loop.time() + MEASURE_WINDOW_S
        max_over = max_loaded = 0
        boost_flipped = False
        try:
            while loop.time() < end:
                over, loaded, boost_on = await asyncio.to_thread(self._sample)
                max_over, max_loaded = max(max_over, over), max(max_loaded, loaded)
                boost_flipped = boost_flipped or boost_on
                await asyncio.sleep(MEASURE_POLL_S)
            result = cap_test_result(max_over, max_loaded, boost_flipped)
            self.update_cfg({"capTest": {"board": device.board(), "result": result, "date": time.strftime("%Y-%m-%d"),
                                         "overCores": max_over, "loadedCores": max_loaded}})
            logger.info("[cpu_boost] cap test: %s (over %d, loaded %d, boost flipped %s)",
                        result, max_over, max_loaded, boost_flipped)
        finally:
            self._measure_state = ""
            self._measure_task = None
        if self.active and self.cap_slips():
            await self.kick_cap("after test")  # put the cap back if the firmware dropped it
        await self.notify()


def cap_test_result(max_over: int, max_loaded: int, boost_flipped: bool) -> str:
    if max_over > 0 or boost_flipped:
        return "slips"
    return "holds" if max_loaded > 0 else "no_load"


def clean_cap_test(v: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(v, dict) or v.get("result") not in ("slips", "holds", "no_load") or not isinstance(v.get("board"), str):
        return None
    def num(x: Any) -> int:
        return x if isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 1024 else 0
    date = v.get("date") if isinstance(v.get("date"), str) and re.match(r"^\d{4}-\d{2}-\d{2}$", v["date"]) else ""
    return {"board": v["board"][:32], "result": v["result"], "date": date,
            "overCores": num(v.get("overCores")), "loadedCores": num(v.get("loadedCores"))}
