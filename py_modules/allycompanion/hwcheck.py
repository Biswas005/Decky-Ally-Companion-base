"""Hardware check: what this handheld offers, item by item, for the Overview page and the CLI.

Read-only. Each check says whether the interface a feature needs is there, so a new board (the
base ROG Xbox Ally, RC73YA) can be judged from one screen instead of a diagnostics dump.
Statuses: ok, missing (a feature will be greyed out), info (a value, nothing to judge).
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from . import ally_hid, device, sysfs
from .constants import BOARDS

FAN_HWMON = "asus_custom_fan_curve"
TTP = "sys/devices/platform/asus-nb-wmi/throttle_thermal_policy"
BOOST = "sys/devices/system/cpu/cpufreq/boost"
POLICY0 = "sys/devices/system/cpu/cpufreq/policy0"
BAT = "sys/class/power_supply/BAT0"
ARMOURY = "sys/class/firmware-attributes/asus-armoury/attributes"
INPUTPLUMBER_DEVICES = "/usr/share/inputplumber/devices"
RNNOISE = "/usr/lib/ladspa/rnnoise_ladspa.so"


def _item(cid: str, label: str, ok: Optional[bool], detail: str = "", feature: str = "") -> Dict[str, Any]:
    return {"id": cid, "label": label, "status": "info" if ok is None else ("ok" if ok else "missing"),
            "detail": detail, "feature": feature}


def _safe(fn: Callable[[], Dict[str, Any]], cid: str, label: str) -> Dict[str, Any]:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return _item(cid, label, False, f"check failed: {e}")


def check_board() -> Dict[str, Any]:
    b = device.board()
    return _item("board", "Board", b in BOARDS, f"{BOARDS.get(b, 'not a supported model')} ({b or 'unknown'})",
                 "every page")


def check_driver() -> Dict[str, Any]:
    cfg = device.ally_config_dir()
    mcu = device.mcu_version(cfg)
    return _item("driver", "Controller driver (hid_asus_ally)", cfg is not None,
                 f"MCU firmware {mcu}" if mcu else ("bound, MCU version not reported" if cfg else "not bound"),
                 "vibration, Enhanced Vibration, lighting")


def check_mcu_interface() -> Dict[str, Any]:
    node = ally_hid.hidraw_node()
    return _item("mcu", "Controller config interface", node is not None, node or "no hidraw node",
                 "lighting effects, Enhanced Vibration")


def check_leds() -> Dict[str, Any]:
    d = sysfs.p(device.LED_DIR)
    ok = os.path.isdir(d)
    detail = "not found"
    if ok:
        mx = sysfs.read_str(os.path.join(d, "multi_max_intensity"))
        detail = f"max intensity {mx}" if mx else "no intensity cap"
    return _item("leds", "Stick LED rings", ok, detail, "lighting")


def check_triggers() -> Dict[str, Any]:
    has = device.has_impulse_triggers()
    return _item("triggers", "Impulse trigger motors", None,
                 "expected on this board" if has else "not on this board (trigger rumble stays off)", "trigger rumble")


def check_fan() -> Dict[str, Any]:
    d = sysfs.find_hwmon(FAN_HWMON)
    ttp = sysfs.read_int(sysfs.p(TTP))
    ok = d is not None and ttp is not None
    parts = [f"hwmon {os.path.basename(d)}" if d else "no asus_custom_fan_curve hwmon",
             f"thermal policy {ttp}" if ttp is not None else "no throttle_thermal_policy"]
    return _item("fan", "Fan curve control", ok, ", ".join(parts), "fan pinning, custom fan curves")


def check_boost() -> Dict[str, Any]:
    driver = sysfs.read_str(sysfs.p(f"{POLICY0}/scaling_driver")) or "unknown"
    if os.path.exists(sysfs.p(BOOST)):
        return _item("boost", "CPU boost switch", True, f"global switch, driver {driver}", "CPU boost off")
    per_policy = sysfs.sorted_glob("sys/devices/system/cpu/cpufreq/policy[0-9]*/boost")
    if per_policy:
        return _item("boost", "CPU boost switch", True, f"per policy ({len(per_policy)}), driver {driver}",
                     "CPU boost off")
    return _item("boost", "CPU boost switch", False, f"none, driver {driver}", "CPU boost off")


def check_cpu_max() -> Dict[str, Any]:
    hw = sysfs.read_int(sysfs.p(f"{POLICY0}/cpuinfo_max_freq"))
    base = sysfs.read_int(sysfs.p(f"{POLICY0}/base_frequency"))
    parts = []
    if hw:
        parts.append(f"max {hw / 1e6:.2f} GHz")
    if base:
        parts.append(f"base {base / 1e6:.2f} GHz")
    return _item("cpufreq", "CPU clocks", None, ", ".join(parts) or "not reported")


def check_battery() -> Dict[str, Any]:
    if not os.path.isdir(sysfs.p(BAT)):
        return _item("battery", "Battery", False, "no BAT0", "battery page")
    design = sysfs.read_int(sysfs.p(f"{BAT}/energy_full_design"))
    has_energy = sysfs.read_int(sysfs.p(f"{BAT}/energy_now")) is not None
    detail = f"design {design / 1e6:.0f} Wh" if design else "design capacity not reported"
    if not has_energy:
        detail += ", no energy_now (per-game estimates off)"
    return _item("battery", "Battery", True, detail, "battery page, per-game battery time")


def check_armoury() -> Dict[str, Any]:
    d = sysfs.p(ARMOURY)
    names = sorted(os.listdir(d)) if os.path.isdir(d) else []
    wanted = [n for n in ("mcu_powersave", "boot_sound") if n in names]
    return _item("armoury", "ASUS firmware settings (asus-armoury)", bool(names),
                 ", ".join(wanted) + (f" (+{len(names) - len(wanted)} more)" if len(names) > len(wanted) else "")
                 if names else "not loaded", "controller power saving, boot sound")


def check_inputplumber() -> Dict[str, Any]:
    from .modules import gyro  # late: gyro imports dbus and steam helpers
    name = gyro.config_file()
    ok = name is not None and os.path.exists(gyro.stock_path())
    return _item("inputplumber", "InputPlumber device config", ok,
                 name if ok else (f"{name} not found" if name else "no config known for this board"),
                 "gyro fix, back buttons, Armoury Crate button")


def check_gamepad() -> Dict[str, Any]:
    from .modules import sticks  # late: module imports
    node = sticks.find_gamepad()
    return _item("gamepad", "Controller gamepad device", node is not None, node or "no event device with stick axes",
                 "stick drift check")


def check_wakeup() -> Dict[str, Any]:
    from .modules import travel  # late: module imports
    states = travel.wakeup_states()
    return _item("wakeup", "Controller USB wakeup switch", bool(states),
                 ", ".join(f"{k}: {v}" for k, v in states.items()) or "controller USB device not found", "travel mode")


def check_platform_profile() -> Dict[str, Any]:
    from .modules import operating_mode as om  # late: module imports
    choices = sysfs.read_str(sysfs.p(om.PROFILE_CHOICES))
    return _item("profile", "Platform profiles", bool(choices), choices or "not offered by the firmware",
                 "Silent / Performance / Turbo modes")


def check_tdp() -> Dict[str, Any]:
    from .modules import operating_mode as om  # late: module imports
    info = om.tdp_info()
    where = {"armoury": "asus-armoury SPL/SPPT/FPPT", "hwmon": "amdgpu power1_cap / power2_cap",
             "steamos-manager": "steamos-manager TdpLimit1"}.get(info["backend"], "")
    detail = f"{where}, {info['min']}–{info['max']} W" + (", Steam's slider in sync" if info.get("sm") else "") if where else "no power limit interface"
    return _item("tdp", "Power limit (TDP)", bool(where), detail, "Manual mode")


def check_ac_keyboard() -> Dict[str, Any]:
    from . import keywatch
    devs = keywatch.find_devices()
    return _item("ackeys", "InputPlumber virtual keyboard", bool(devs), ", ".join(devs) or "not found (is InputPlumber running?)",
                 "Armoury Crate button opens Ally Companion")


def check_refresh() -> Dict[str, Any]:
    from .modules import screen  # late: module imports
    e = screen.panel()
    if not e:
        return _item("refresh", "Panel refresh rates", None, "built-in panel EDID not found", "Refresh rate and frame limits")
    lo, hi = screen.rate_range(e)
    name = f"{e['vendor']} {e['product']:04X} {e.get('name') or ''}".strip()
    known = screen.KNOWN.get((e["vendor"], e["product"]))
    installed = os.path.exists(screen.profile_path())
    ok = bool(known) or installed or hi <= lo
    how = "gamescope knows it" if known else "Ally Companion profile installed" if installed else "unlock it in the panel's Display section"
    return _item("refresh", "Panel refresh rates", ok, f"{name}, {lo}–{hi} Hz: {how}", "Refresh rate and frame limits")


def check_audio() -> Dict[str, Any]:
    from allydsp import hardware  # vendored speaker DSP
    c = hardware.codec_info()
    if not c:
        return _item("audio", "Speaker codec", False, "no Realtek HDA codec", "speaker DSP")
    ssid = c.get("ssid") or "?"
    return _item("audio", "Speaker codec", bool(c.get("supported")),
                 f"{c.get('codec')}, subsystem {ssid}: {c['model']}" if c.get("supported")
                 else f"{c.get('codec')}, subsystem {ssid} has no Dolby tuning source", "speaker DSP")


def check_rnnoise() -> Dict[str, Any]:
    return _item("rnnoise", "Noise suppression plugin", os.path.exists(RNNOISE), "installed" if os.path.exists(RNNOISE) else "librnnoise_ladspa not installed", "microphone noise suppression")


CHECKS = [
    (check_board, "board", "Board"),
    (check_driver, "driver", "Controller driver (hid_asus_ally)"),
    (check_mcu_interface, "mcu", "Controller config interface"),
    (check_leds, "leds", "Stick LED rings"),
    (check_triggers, "triggers", "Impulse trigger motors"),
    (check_fan, "fan", "Fan curve control"),
    (check_boost, "boost", "CPU boost switch"),
    (check_cpu_max, "cpufreq", "CPU clocks"),
    (check_battery, "battery", "Battery"),
    (check_armoury, "armoury", "ASUS firmware settings (asus-armoury)"),
    (check_inputplumber, "inputplumber", "InputPlumber device config"),
    (check_gamepad, "gamepad", "Controller gamepad device"),
    (check_wakeup, "wakeup", "Controller USB wakeup switch"),
    (check_platform_profile, "profile", "Platform profiles"),
    (check_tdp, "tdp", "Power limit (TDP)"),
    (check_ac_keyboard, "ackeys", "InputPlumber virtual keyboard"),
    (check_refresh, "refresh", "Panel refresh rates"),
    (check_audio, "audio", "Speaker codec"),
    (check_rnnoise, "rnnoise", "Noise suppression plugin"),
]


def run_all() -> List[Dict[str, Any]]:
    return [_safe(fn, cid, label) for fn, cid, label in CHECKS]


def render_text(items: List[Dict[str, Any]]) -> str:
    mark = {"ok": "[ok]     ", "missing": "[missing]", "info": "[info]   "}
    lines = ["Ally Companion hardware check"]
    for it in items:
        lines.append(f"{mark[it['status']]} {it['label']}: {it['detail']}"
                     + (f"  -> {it['feature']}" if it["status"] == "missing" and it["feature"] else ""))
    return "\n".join(lines)
