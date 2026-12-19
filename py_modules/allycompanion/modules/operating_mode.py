"""Operating mode: Armoury Crate's Silent / Performance / Turbo / Manual, with manual TDP and GPU clock.

Silent, Performance and Turbo pick the firmware's platform profile (quiet, balanced, performance);
the firmware then applies its own power limits and fan behaviour for that profile, as on Windows.
Manual uses the performance profile and sets the power limits itself:

- steamos-manager's TdpLimit1 when it is there and one value is asked for (sustained = boost), so
  Steam's own TDP slider shows the same number;
- otherwise straight to the kernel, which is where steamos-manager writes too: the asus-armoury
  firmware attributes ppt_pl1_spl / ppt_pl2_sppt / ppt_pl3_fppt (ROG Ally X, ROG Xbox Ally X), or the
  amdgpu hwmon power1_cap (sustained) and power2_cap (boost) in microwatts (ROG Xbox Ally, Ryzen Z2 A:
  its board is missing from asus-armoury's power table, steamos-manager uses amdgpu_hwmon for it).

The limits only hold in the performance profile: steamos-manager refuses them in the others and the
firmware puts its own values back when the profile changes. So Manual sets the profile first, writes
the limits a moment later, and a watchdog writes them again when something else changed them (Steam's
own slider, a charger event, resume). The range is what steamos-manager or the kernel reports, and
never more than the board's own range (ROG Xbox Ally: 4 to 20 W, from steamos-manager's device file).

"Steam decides" (auto) changes nothing; switching to it from another mode puts back the profile that
was active before and the default limits. Everything is runtime state: a reboot is back to stock.

The GPU clock (Manual only, 0 = automatic) goes through steamos-manager's GpuPerformanceLevel1, or the
amdgpu overdrive table (pp_od_clk_voltage) where steamos-manager does not offer it. VRAM (the UMA frame
buffer) is the asus-armoury apu_mem attribute and needs a reboot.

CPU threads (SMT on or off, /sys/devices/system/cpu/smt/control) and the CPU energy preference
(amd-pstate's energy_performance_preference on every policy) go with any mode; "leave" (None) keeps
what the system set, and the value from before comes back when they are set to leave again.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import dbus, device, sysfs
from ..constants import STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH
from ..log import logger
from ..module import Module, cancel_task

MODES = ("auto", "silent", "performance", "turbo", "manual")
MODE_LABELS = {"auto": "Steam decides", "silent": "Silent", "performance": "Performance", "turbo": "Turbo",
               "manual": "Manual"}
# platform profile names per mode, first match wins (asus-wmi: quiet/balanced/performance)
PROFILE_FOR = {
    "silent": ("quiet", "low-power", "power-saver", "cool"),
    "performance": ("balanced", "balanced-performance"),
    "turbo": ("performance",),
    "manual": ("performance",),
}
PROFILE_FILE = "sys/firmware/acpi/platform_profile"
PROFILE_CHOICES = "sys/firmware/acpi/platform_profile_choices"
ARMOURY = "sys/class/firmware-attributes/asus-armoury/attributes"
PPT = ("ppt_pl1_spl", "ppt_pl2_sppt", "ppt_pl3_fppt")
DRM_GLOB = "sys/class/drm/card[0-9]/device"
SMT_FILE = "sys/devices/system/cpu/smt/control"
EPP_GLOB = "sys/devices/system/cpu/cpufreq/policy[0-9]*/energy_performance_preference"
EPP_AVAILABLE = "sys/devices/system/cpu/cpufreq/policy0/energy_performance_available_preferences"
EPP_VALUES = ("default", "performance", "balance_performance", "balance_power", "power")
TDP_IFACE = f"{STEAMOS_MANAGER_BUS}.TdpLimit1"
PERF_IFACE = f"{STEAMOS_MANAGER_BUS}.PerformanceProfile1"
GPU_IFACE = f"{STEAMOS_MANAGER_BUS}.GpuPerformanceLevel1"
# board -> (min W, max W) when only the hwmon caps are there; steamos-manager's device files
BOARD_TDP = {"RC73YA": (4, 20)}
FALLBACK_TDP = (5, 25)
PROFILE_SETTLE_S = 0.4  # the firmware applies the profile's own limits first
WATCHDOG_S = 10.0
EVENT_SETTLE_S = 2.0
APP_SETTLE_S = 3.0  # Steam applies its per-game settings when a game starts
RESUME_SETTLE_S = 3.0
TOLERANCE_W = 1


# ------------------------------------------------------------------ values
def _int(v: Any, lo: int, hi: int, fallback: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return fallback
    return max(lo, min(hi, int(v)))


def clean_values(values: Any) -> Optional[Dict[str, Any]]:
    """A mode setting from the UI, a game profile or settings.json; None: not usable."""
    if not isinstance(values, dict) or values.get("mode") not in MODES:
        return None
    out: Dict[str, Any] = {"mode": values["mode"]}
    if values["mode"] == "manual":
        out["tdp"] = _int(values.get("tdp"), 1, 60, 15)
        out["boost"] = _int(values.get("boost"), 0, 80, 0)  # 0: same as the sustained limit
        out["gpuClock"] = _int(values.get("gpuClock"), 0, 4000, 0)  # 0: automatic
    if isinstance(values.get("smt"), bool):
        out["smt"] = values["smt"]
    if values.get("epp") in EPP_VALUES:
        out["epp"] = values["epp"]
    return out


# ------------------------------------------------------------------ CPU threads and energy preference
def smt_state() -> Optional[str]:
    """on, off, forceoff, notsupported, notimplemented; None: no SMT control."""
    return sysfs.read_str(sysfs.p(SMT_FILE))


def epp_options() -> List[str]:
    raw = sysfs.read_str(sysfs.p(EPP_AVAILABLE)) or ""
    return [v for v in raw.split() if v in EPP_VALUES]


def epp_current() -> Optional[str]:
    files = sysfs.sorted_glob(EPP_GLOB)
    return sysfs.read_str(files[0]) if files else None


def write_epp(value: str) -> int:
    n = 0
    for f in sysfs.sorted_glob(EPP_GLOB):
        if sysfs.try_write(f, value, "[operating_mode]"):
            n += 1
    return n


# ------------------------------------------------------------------ platform profile
def _sm_get(iface: str, prop: str) -> Any:
    return dbus.try_get_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, iface, prop, user_bus=True)


def _sm_set(iface: str, prop: str, sig: str, value: Any) -> None:
    dbus.set_property(STEAMOS_MANAGER_BUS, STEAMOS_MANAGER_PATH, iface, prop, sig, value, True)


def profiles_available() -> Tuple[List[str], str]:
    """(profile names, "steamos-manager" | "sysfs" | "")."""
    v = _sm_get(PERF_IFACE, "AvailablePerformanceProfiles")
    if isinstance(v, list) and v:
        return [str(x) for x in v], "steamos-manager"
    choices = sysfs.read_str(sysfs.p(PROFILE_CHOICES))
    if choices:
        return choices.split(), "sysfs"
    return [], ""


def get_profile() -> Optional[str]:
    v = _sm_get(PERF_IFACE, "PerformanceProfile")
    if v:
        return str(v)
    return sysfs.read_str(sysfs.p(PROFILE_FILE))


def set_profile(name: str, via: str) -> None:
    if via == "steamos-manager":
        try:
            _sm_set(PERF_IFACE, "PerformanceProfile", "s", name)
            return
        except dbus.DBusError as e:
            logger.warning("[operating_mode] steamos-manager refused profile %s (%s), writing sysfs", name, e)
    sysfs.write_str(sysfs.p(PROFILE_FILE), name)


def profile_for(mode: str, available: List[str]) -> Optional[str]:
    for want in PROFILE_FOR.get(mode, ()):
        if want in available:
            return want
    return None


# ------------------------------------------------------------------ power limits
def _armoury(name: str, field: str = "current_value") -> Optional[int]:
    return sysfs.read_int(sysfs.p(f"{ARMOURY}/{name}/{field}"))


def _hwmon() -> Optional[str]:
    d = sysfs.find_hwmon("amdgpu")
    return d if d and os.path.exists(os.path.join(d, "power1_cap")) else None


def _uw(d: str, name: str) -> Optional[int]:
    v = sysfs.read_int(os.path.join(d, name))
    return round(v / 1_000_000) if v is not None else None


def tdp_info() -> Dict[str, Any]:
    """Where the limits go and their range: {"backend", "min", "max", "boostMax", "now", "boostNow", "sm"}."""
    board = device.board()
    sm_max = _sm_get(TDP_IFACE, "TdpLimitMax")
    sm = isinstance(sm_max, int) and sm_max > 0
    if _armoury("ppt_pl1_spl") is not None:
        lo, hi = _armoury("ppt_pl1_spl", "min_value"), _armoury("ppt_pl1_spl", "max_value")
        bmax = _armoury("ppt_pl3_fppt", "max_value") or _armoury("ppt_pl2_sppt", "max_value") or hi
        info = {"backend": "armoury", "min": lo or 5, "max": hi or 30, "boostMax": bmax or hi or 30,
                "now": _armoury("ppt_pl1_spl"), "boostNow": _armoury("ppt_pl3_fppt") or _armoury("ppt_pl2_sppt")}
    elif (d := _hwmon()) is not None:
        blo, bhi = BOARD_TDP.get(board, FALLBACK_TDP)
        lo = max(blo, _uw(d, "power1_cap_min") or blo)
        hi = min(bhi, _uw(d, "power1_cap_max") or bhi)
        bmax = min(bhi, _uw(d, "power2_cap_max") or hi) if os.path.exists(os.path.join(d, "power2_cap")) else hi
        info = {"backend": "hwmon", "min": lo, "max": max(lo, hi), "boostMax": max(lo, bmax),
                "now": _uw(d, "power1_cap"), "boostNow": _uw(d, "power2_cap")}
    elif sm:
        info = {"backend": "steamos-manager", "min": 0, "max": 0, "boostMax": 0, "now": None, "boostNow": None}
    else:
        return {"backend": "", "min": 0, "max": 0, "boostMax": 0, "now": None, "boostNow": None, "sm": False}
    if sm:
        sm_min = _sm_get(TDP_IFACE, "TdpLimitMin")
        if isinstance(sm_min, int) and sm_min > 0:
            info["min"] = max(info["min"], sm_min) if info["min"] else sm_min
        info["max"] = min(info["max"], sm_max) if info["max"] else sm_max
        info["boostMax"] = max(info["boostMax"] or 0, info["max"])
        if info["now"] is None:
            v = _sm_get(TDP_IFACE, "TdpLimit")
            info["now"] = v if isinstance(v, int) else None
    info["sm"] = sm
    return info


def write_tdp(tdp: int, boost: int, info: Dict[str, Any]) -> str:
    """Write the limits (watts, already clamped); returns how."""
    same = boost <= tdp
    if info.get("sm") and same:
        try:
            _sm_set(TDP_IFACE, "TdpLimit", "u", tdp)
            return "steamos-manager"
        except dbus.DBusError as e:
            logger.warning("[operating_mode] steamos-manager refused %d W (%s), writing sysfs", tdp, e)
    fast = max(tdp, boost)
    if info["backend"] == "armoury":
        # fast first, then slow, then sustained (SimpleDeckyTDP's order), each within its own range
        for name, value in (("ppt_pl3_fppt", fast), ("ppt_pl2_sppt", fast), ("ppt_pl1_spl", tdp)):
            path = sysfs.p(f"{ARMOURY}/{name}/current_value")
            if not os.path.exists(path):
                continue
            lo, hi = _armoury(name, "min_value"), _armoury(name, "max_value")
            v = max(lo or 0, min(hi or value, value))
            sysfs.write_str(path, str(v))
        return "asus-armoury"
    d = _hwmon()
    if info["backend"] == "hwmon" and d:
        sysfs.write_str(os.path.join(d, "power1_cap"), str(tdp * 1_000_000))
        if os.path.exists(os.path.join(d, "power2_cap")):
            sysfs.try_write(os.path.join(d, "power2_cap"), str(fast * 1_000_000), "[operating_mode]")
        return "amdgpu hwmon"
    raise RuntimeError("no way to set the power limit on this device")


def restore_tdp(info: Dict[str, Any]) -> None:
    """Default limits back, where the kernel says what they are."""
    if info["backend"] == "armoury":
        for name in reversed(PPT):
            dv = _armoury(name, "default_value")
            if dv:
                sysfs.try_write(sysfs.p(f"{ARMOURY}/{name}/current_value"), str(dv), "[operating_mode]")
    elif info["backend"] == "hwmon" and (d := _hwmon()):
        for cap in ("power1_cap", "power2_cap"):
            dv = sysfs.read_int(os.path.join(d, f"{cap}_default"))
            if dv:
                sysfs.try_write(os.path.join(d, cap), str(dv), "[operating_mode]")
    elif info.get("sm") and info.get("max"):
        try:
            _sm_set(TDP_IFACE, "TdpLimit", "u", info["max"])
        except dbus.DBusError:
            pass


# ------------------------------------------------------------------ GPU clock
_OD_RANGE = re.compile(r"^\s*SCLK:\s*(\d+)\s*MHz\s+(\d+)\s*MHz", re.I | re.M)


def _drm_dev() -> Optional[str]:
    for d in sysfs.sorted_glob(DRM_GLOB):
        if os.path.exists(os.path.join(d, "power_dpm_force_performance_level")):
            return d
    return None


def gpu_info() -> Dict[str, Any]:
    levels = _sm_get(GPU_IFACE, "AvailableGpuPerformanceLevels")
    if isinstance(levels, list) and "manual" in levels:
        lo, hi = _sm_get(GPU_IFACE, "ManualGpuClockMin"), _sm_get(GPU_IFACE, "ManualGpuClockMax")
        if isinstance(lo, int) and isinstance(hi, int) and hi > lo:
            level = _sm_get(GPU_IFACE, "GpuPerformanceLevel")
            now = _sm_get(GPU_IFACE, "ManualGpuClock") if level == "manual" else None
            return {"backend": "steamos-manager", "min": lo, "max": hi, "level": level, "now": now}
    d = _drm_dev()
    od = sysfs.read_str(os.path.join(d, "pp_od_clk_voltage")) if d else None
    m = _OD_RANGE.search(od or "")
    if d and m:
        return {"backend": "sysfs", "min": int(m.group(1)), "max": int(m.group(2)),
                "level": sysfs.read_str(os.path.join(d, "power_dpm_force_performance_level")), "now": None}
    return {"backend": "", "min": 0, "max": 0, "level": None, "now": None}


def write_gpu(mhz: int, info: Dict[str, Any]) -> None:
    """mhz 0: automatic."""
    if info["backend"] == "steamos-manager":
        if mhz:
            _sm_set(GPU_IFACE, "GpuPerformanceLevel", "s", "manual")
            _sm_set(GPU_IFACE, "ManualGpuClock", "u", mhz)
        else:
            _sm_set(GPU_IFACE, "GpuPerformanceLevel", "s", "auto")
        return
    d = _drm_dev()
    if info["backend"] != "sysfs" or not d:
        if mhz:
            raise RuntimeError("no way to set the GPU clock on this device")
        return
    level = os.path.join(d, "power_dpm_force_performance_level")
    od = os.path.join(d, "pp_od_clk_voltage")
    if mhz:
        sysfs.write_str(level, "manual")
        for line in (f"s 0 {mhz}", f"s 1 {mhz}", "c"):
            sysfs.write_str(od, line)
    else:
        sysfs.try_write(od, "r", "[operating_mode]")
        sysfs.try_write(od, "c", "[operating_mode]")
        sysfs.write_str(level, "auto")


# ------------------------------------------------------------------ VRAM
def vram_info() -> Optional[Dict[str, Any]]:
    cur = _armoury("apu_mem")
    if cur is None:
        return None
    raw = sysfs.read_str(sysfs.p(f"{ARMOURY}/apu_mem/possible_values")) or ""
    values = sorted({int(x) for x in re.split(r"[;,\s]+", raw) if x.isdigit()}) or list(range(9))
    # asus-armoury: 0 is the firmware's automatic (smallest) size, n is n + 1 GB (its own log message)
    options = [{"value": v, "label": "Auto (firmware default)" if v == 0 else f"{v + 1} GB"} for v in values]
    return {"current": cur, "options": options,
            "pendingReboot": sysfs.read_str(sysfs.p(f"{ARMOURY}/pending_reboot/current_value")) == "1"}


class OperatingMode(Module):
    id = "operating_mode"
    title = "Operating mode"
    defaults: Dict[str, Any] = {"mode": "auto", "tdp": 15, "boost": 0, "gpuClock": 0, "smt": None, "epp": None,
                                "baseline": None, "tdpWritten": False, "gpuWritten": False,
                                "smtBaseline": None, "eppBaseline": None}

    def __init__(self) -> None:
        super().__init__()
        self._override: Optional[Dict[str, Any]] = None  # game profile
        self._watch_task: Optional[asyncio.Task] = None
        self._later_task: Optional[asyncio.Task] = None
        self._last_how = ""
        self._rewrites = 0

    # ------------------------------------------------------------- settings
    def normalize(self, cfg: Dict[str, Any]) -> None:
        if cfg.get("mode") not in MODES:
            cfg["mode"] = "auto"
        cfg["tdp"] = _int(cfg.get("tdp"), 1, 60, 15)
        cfg["boost"] = _int(cfg.get("boost"), 0, 80, 0)
        cfg["gpuClock"] = _int(cfg.get("gpuClock"), 0, 4000, 0)
        b = cfg.get("baseline")
        cfg["baseline"] = b if isinstance(b, str) and re.match(r"^[a-z0-9_-]{1,32}$", b) else None
        for key in ("smt", "smtBaseline"):
            v = cfg.get(key)
            cfg[key] = v if isinstance(v, bool) or (key == "smtBaseline" and v in ("on", "off")) else None
        for key in ("epp", "eppBaseline"):
            cfg[key] = cfg.get(key) if cfg.get(key) in EPP_VALUES else None

    def wanted(self) -> Dict[str, Any]:
        """The mode in force: a profile (game or power source), else the setting. CPU threads and the
        energy preference come from the setting when the profile leaves them out."""
        base = clean_values({"mode": self.cfg.get("mode", "auto"), "tdp": self.cfg.get("tdp"),
                             "boost": self.cfg.get("boost"), "gpuClock": self.cfg.get("gpuClock"),
                             "smt": self.cfg.get("smt"), "epp": self.cfg.get("epp")}) or {"mode": "auto"}
        if not self._override:
            return base
        out = dict(self._override)
        for key in ("smt", "epp"):
            if key not in out and key in base:
                out[key] = base[key]
        return out

    def set_options(self, opts: Dict[str, Any]) -> bool:
        values: Dict[str, Any] = {}
        if opts.get("mode") in MODES:
            values["mode"] = opts["mode"]
        for key, (lo, hi) in (("tdp", (1, 60)), ("boost", (0, 80)), ("gpuClock", (0, 4000))):
            if key in opts:
                values[key] = _int(opts[key], lo, hi, self.cfg.get(key, 0))
        if "smt" in opts and (opts["smt"] is None or isinstance(opts["smt"], bool)):
            values["smt"] = opts["smt"]
        if "epp" in opts and (opts["epp"] is None or opts["epp"] in EPP_VALUES):
            values["epp"] = opts["epp"]
        if values:
            self.update_cfg(values)
        return bool(values) and self._override is None

    async def change_options(self, opts: Dict[str, Any]) -> None:
        if self.set_options(opts or {}):
            await self.apply_now()

    def actions(self):
        return {"set_vram": self.set_vram, "reapply": self.apply_now}

    def supported(self) -> Tuple[bool, str]:
        if not device.supported():
            return False, f"unsupported device (board {device.board() or 'unknown'})"
        # cheap checks only: this runs on the event loop
        if not (os.path.exists(sysfs.p(PROFILE_FILE)) or _armoury("ppt_pl1_spl") is not None or _hwmon()):
            return False, "neither platform profiles nor power limits are available"
        return True, ""

    # ------------------------------------------------------------- applying
    async def set_override(self, values: Optional[Dict[str, Any]]) -> None:
        new = clean_values(values) if values else None
        if new == self._override:
            return
        self._override = new
        await self.apply_now()

    async def apply_now(self) -> None:
        try:
            await self.apply()
            self.last_error = ""
        except Exception as e:  # noqa: BLE001
            logger.exception("[operating_mode] apply failed")
            self.last_error = str(e)

    async def apply(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._apply_sync, self.wanted())
        self._sync_watchdog()

    def _limits(self, w: Dict[str, Any], info: Dict[str, Any]) -> Tuple[int, int]:
        lo, hi = info["min"] or 1, info["max"] or 60
        tdp = max(lo, min(hi, int(w.get("tdp", 15))))
        boost = int(w.get("boost", 0))
        boost = max(tdp, min(info["boostMax"] or hi, boost)) if boost else tdp
        return tdp, boost

    def _apply_sync(self, w: Dict[str, Any]) -> None:
        mode = w["mode"]
        available, via = profiles_available()
        if mode == "auto":
            self._restore_sync()
            self._cpu_sync(w)
            return
        if self.cfg.get("baseline") is None:
            self.update_cfg({"baseline": get_profile()})
        info = tdp_info()
        if mode != "manual" and self.cfg.get("tdpWritten"):
            restore_tdp(info)  # before the profile, which then applies the firmware's own limits
            self.update_cfg({"tdpWritten": False})
        if self.cfg.get("gpuWritten") and (mode != "manual" or not w.get("gpuClock")):
            write_gpu(0, gpu_info())
            self.update_cfg({"gpuWritten": False})
        target = profile_for(mode, available)
        if target and get_profile() != target:
            set_profile(target, via)
            logger.info("[operating_mode] %s: platform profile %s", mode, target)
            if mode == "manual":
                time.sleep(PROFILE_SETTLE_S)
        elif not target and mode != "manual":
            raise RuntimeError(f"the firmware offers no profile for {MODE_LABELS[mode]} ({', '.join(available) or 'none'})")
        if mode == "manual":
            if not info["backend"]:
                raise RuntimeError("power limits cannot be set on this device")
            tdp, boost = self._limits(w, info)
            self._last_how = write_tdp(tdp, boost, info)
            self.update_cfg({"tdpWritten": True})
            logger.info("[operating_mode] manual: %d W sustained, %d W boost via %s", tdp, boost, self._last_how)
            gpu = int(w.get("gpuClock") or 0)
            if gpu:
                g = gpu_info()
                if not g["backend"]:
                    raise RuntimeError("the GPU clock cannot be set on this device")
                write_gpu(max(g["min"], min(g["max"], gpu)), g)
                self.update_cfg({"gpuWritten": True})
        self._cpu_sync(w)

    def _cpu_sync(self, w: Dict[str, Any]) -> None:
        """SMT and energy preference as wanted; "leave" puts back the value from before."""
        smt, state = w.get("smt"), smt_state()
        if smt is not None and state in ("on", "off"):
            if self.cfg.get("smtBaseline") is None:
                self.update_cfg({"smtBaseline": state})
            want = "on" if smt else "off"
            if state != want:
                sysfs.write_str(sysfs.p(SMT_FILE), want)
                logger.info("[operating_mode] SMT %s", want)
        elif smt is None and self.cfg.get("smtBaseline") in ("on", "off"):
            if state in ("on", "off") and state != self.cfg["smtBaseline"]:
                sysfs.try_write(sysfs.p(SMT_FILE), self.cfg["smtBaseline"], "[operating_mode]")
            self.update_cfg({"smtBaseline": None})
        epp, now = w.get("epp"), epp_current()
        if epp is not None and now is not None:
            if self.cfg.get("eppBaseline") is None and now in EPP_VALUES:
                self.update_cfg({"eppBaseline": now})
            if now != epp and write_epp(epp):
                logger.info("[operating_mode] energy preference %s", epp)
        elif epp is None and self.cfg.get("eppBaseline"):
            if now is not None and now != self.cfg["eppBaseline"]:
                write_epp(self.cfg["eppBaseline"])
            self.update_cfg({"eppBaseline": None})

    def _restore_sync(self) -> None:
        if self.cfg.get("tdpWritten"):
            restore_tdp(tdp_info())
        if self.cfg.get("gpuWritten"):
            write_gpu(0, gpu_info())
        baseline = self.cfg.get("baseline")
        if baseline:
            available, via = profiles_available()
            if baseline in available and get_profile() != baseline:
                set_profile(baseline, via)
                logger.info("[operating_mode] platform profile back to %s", baseline)
        if self.cfg.get("tdpWritten") or self.cfg.get("gpuWritten") or baseline:
            self.update_cfg({"baseline": None, "tdpWritten": False, "gpuWritten": False})

    async def revert(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._restore_sync)
            await asyncio.to_thread(self._cpu_sync, {"mode": "auto"})

    # ------------------------------------------------------------- keeping it applied
    def _sync_watchdog(self) -> None:
        manual = self.wanted()["mode"] == "manual"
        running = self._watch_task is not None and not self._watch_task.done()
        if manual and not running:
            self._watch_task = asyncio.get_running_loop().create_task(self._watch())
        elif not manual and running:
            self._watch_task.cancel()  # type: ignore[union-attr]
            self._watch_task = None

    def _drifted(self) -> bool:
        w = self.wanted()
        if w["mode"] != "manual":
            return False
        info = tdp_info()
        if not info["backend"] or info["now"] is None:
            return False
        tdp, _ = self._limits(w, info)
        available, _via = profiles_available()
        target = profile_for("manual", available)
        return abs(int(info["now"]) - tdp) > TOLERANCE_W or bool(target and get_profile() != target)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(WATCHDOG_S)
            try:
                if await asyncio.to_thread(self._drifted):
                    self._rewrites += 1
                    logger.info("[operating_mode] power limit changed by something else: writing it again")
                    await self.apply_now()
            except Exception as e:  # noqa: BLE001
                logger.warning("[operating_mode] check failed: %s", e)

    def _later(self, delay: float) -> None:
        w = self.wanted()
        if w["mode"] == "auto" and "smt" not in w and "epp" not in w:
            return
        if self._later_task is not None and not self._later_task.done():
            self._later_task.cancel()

        async def run() -> None:
            await asyncio.sleep(delay)
            await self.apply_now()
            await self.notify()
        self._later_task = asyncio.get_running_loop().create_task(run())

    async def _on_power_event(self, event: Dict[str, str]) -> None:
        if event.get("ACTION") == "change" and event.get("POWER_SUPPLY_TYPE") == "Mains":
            self._later(EVENT_SETTLE_S)

    async def start(self) -> None:
        w = self.wanted()
        if w["mode"] != "auto" or self.cfg.get("baseline") or self.cfg.get("tdpWritten") or "smt" in w or "epp" in w \
                or self.cfg.get("smtBaseline") or self.cfg.get("eppBaseline"):
            await self.apply_now()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("power_supply", self._on_power_event)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("power_supply", self._on_power_event)
        await cancel_task(self._watch_task)
        await cancel_task(self._later_task)
        self._watch_task = self._later_task = None

    async def on_resume(self, slept_s: float) -> None:
        self._later(RESUME_SETTLE_S)

    async def on_app_changed(self, app_id: Optional[str]) -> None:
        self._later(APP_SETTLE_S)  # after the game profile's override, which applies at once

    async def uninstall(self) -> None:
        await self.revert()

    # ------------------------------------------------------------- VRAM
    async def set_vram(self, value: int) -> Dict[str, Any]:
        info = await asyncio.to_thread(vram_info)
        if info is None:
            raise RuntimeError("the firmware does not offer the VRAM size here")
        if not isinstance(value, int) or isinstance(value, bool) or value not in [o["value"] for o in info["options"]]:
            raise ValueError(f"unexpected VRAM value {value!r}")
        await asyncio.to_thread(sysfs.write_str, sysfs.p(f"{ARMOURY}/apu_mem/current_value"), str(value))
        logger.info("[operating_mode] VRAM set to option %d, takes effect after a reboot", value)
        return {"pendingReboot": True}

    # ------------------------------------------------------------- status
    def details(self) -> Dict[str, Any]:
        available, via = profiles_available()
        w = self.wanted()
        return {
            "mode": self.cfg.get("mode"), "tdp": self.cfg.get("tdp"), "boost": self.cfg.get("boost"),
            "gpuClock": self.cfg.get("gpuClock"), "effective": w, "override": self._override is not None,
            "modes": [{"id": m, "label": MODE_LABELS[m], "available": m in ("auto", "manual") or bool(profile_for(m, available))}
                      for m in MODES],
            "profile": get_profile(), "profiles": available, "profileVia": via,
            "tdpInfo": tdp_info(), "gpu": gpu_info(), "vram": vram_info(), "how": self._last_how,
            "rewrites": self._rewrites, "smt": self.cfg.get("smt"), "epp": self.cfg.get("epp"),
            "smtState": smt_state(), "eppNow": epp_current(), "eppOptions": epp_options(),
        }

    def refine(self, state: str, message: str, details: Dict[str, Any]) -> Tuple[str, str]:
        if state == "error":
            return state, message
        w = details.get("effective") or {}
        label = MODE_LABELS.get(w.get("mode", "auto"), "")
        if w.get("mode") == "manual":
            label += f" {w.get('tdp')} W"
        if details.get("override"):
            label += " (profile)"
        return state, label
