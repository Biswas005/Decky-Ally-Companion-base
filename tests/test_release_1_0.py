"""1.0.0: battery and charger settings, lights off when idle, the refresh rate profile, CPU threads and energy preference."""
import asyncio
import json
import os
import struct

import pytest

from allycompanion import paths
from allycompanion.module import Context
from allycompanion.modules import lighting, operating_mode as om, profiles, screen

MW = 1_000_000


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(str(text))


def _read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return f.read().strip()


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    return str(tmp_path)


def _shown(m):
    return [p for e, p in m.emitted if e == "power_display"]


def _module(cls, cfg=None, modules=None):
    m = cls()
    m.emitted = []

    async def emit(e, p):
        m.emitted.append((e, p))

    m.bind({**json.loads(json.dumps(cls.defaults)), **(cfg or {})}, Context(lambda: None, emit))
    if modules:
        m.ctx.modules = modules
    return m


# ------------------------------------------------------------------ EDID and the gamescope profile
def _edid(vendor="NCP", product=0x1234, vmin=48, vmax=120, native_hz=120, name="ALLY PANEL"):
    e = bytearray(128)
    e[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    raw = sum((ord(c) - 64) << s for c, s in zip(vendor, (10, 5, 0), strict=True))
    e[8], e[9] = raw >> 8, raw & 0xFF
    e[10:12] = struct.pack("<H", product)
    # detailed timing: 1080x1920 portrait-native panel, htotal 1180, vtotal 1960
    hact, hblank, vact, vblank = 1080, 100, 1920, 40
    clock = round(native_hz * (hact + hblank) * (vact + vblank) / 10_000)
    d = bytearray(18)
    d[0:2] = struct.pack("<H", clock)
    d[2], d[3], d[4] = hact & 0xFF, hblank & 0xFF, ((hact >> 8) << 4) | (hblank >> 8)
    d[5], d[6], d[7] = vact & 0xFF, vblank & 0xFF, ((vact >> 8) << 4) | (vblank >> 8)
    e[54:72] = d
    e[72:90] = bytes([0, 0, 0, 0xFD, 0, vmin, vmax, 0, 0]) + bytes(9)
    e[90:108] = bytes([0, 0, 0, 0xFC, 0]) + (name.encode() + b"\n").ljust(13, b" ")
    return bytes(e)


def test_edid_parse_and_range():
    e = screen.parse_edid(_edid())
    assert (e["vendor"], e["product"], e["name"], e["native"]) == ("NCP", 0x1234, "ALLY PANEL", 120)
    assert (e["vmin"], e["vmax"]) == (48, 120)
    assert screen.rate_range(e) == (48, 120)
    # no range descriptor: 48 Hz up to the native rate; above the native rate is never offered
    assert screen.rate_range({"native": 60, "vmin": None, "vmax": None}) == (48, 60)
    assert screen.rate_range({"native": 120, "vmin": 30, "vmax": 144}) == (40, 120)
    assert screen.parse_edid(b"\x00" * 128) is None


def test_lua_profile_matches_only_this_panel_and_lists_the_rates():
    e = screen.parse_edid(_edid())
    lua = screen.lua_profile(e)
    assert 'display.vendor == "NCP" and display.product == 4660' in lua
    assert "for hz = 48, 120 do" in lua and "return 4000" in lua
    assert "gamescope.config.known_displays.allycompanion_panel" in lua
    assert "adjust_front_porch" in lua and "calc_vrefresh" in lua
    with pytest.raises(ValueError):
        screen.lua_profile({**e, "vendor": 'X"]'})


def test_screen_installs_the_profile_as_the_user_and_reports_it(sysroot, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "HOME", str(tmp_path / "home"))
    os.makedirs(os.path.join(sysroot, "sys/class/drm/card1-eDP-1"))
    with open(os.path.join(sysroot, "sys/class/drm/card1-eDP-1/edid"), "wb") as f:
        f.write(_edid())
    written = {}

    def write_text(path, text, mode=0o644):
        written[path] = text
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    monkeypatch.setattr(screen.userfs, "write_text", write_text)
    monkeypatch.setattr(screen.userfs, "remove", lambda *p: [os.remove(x) for x in p])
    m = _module(screen.Screen)
    d = m.details()
    assert d["needsProfile"] and not d["profileInstalled"] and d["range"] == [48, 120] and d["knownToGamescope"] is None
    assert asyncio.run(m.install_refresh_profile()) == {"range": [48, 120]}
    assert list(written) == [os.path.join(str(tmp_path / "home"), ".config", "gamescope", "ally-companion-panel.lua")]
    d = m.details()
    assert d["profileInstalled"] and d["profileCurrent"] and d["restartNeeded"]
    asyncio.run(m.uninstall())
    assert not m.details()["profileInstalled"]


def test_a_panel_gamescope_knows_needs_no_profile(sysroot):
    os.makedirs(os.path.join(sysroot, "sys/class/drm/card0-eDP-1"))
    with open(os.path.join(sysroot, "sys/class/drm/card0-eDP-1/edid"), "wb") as f:
        f.write(_edid(vendor="BOE", product=0x0C33))
    d = _module(screen.Screen).details()
    assert d["knownToGamescope"] and not d["needsProfile"]


def test_panel_overdrive_switch(sysroot):
    _write(sysroot, f"{screen.ARMOURY}/panel_overdrive/current_value", "0")
    m = _module(screen.Screen)
    assert m.details()["overdrive"] is False
    asyncio.run(m.set_overdrive(True))
    assert _read(sysroot, f"{screen.ARMOURY}/panel_overdrive/current_value") == "1"


# ------------------------------------------------------------------ lights off when idle
def test_idle_turns_the_rings_off_only_with_a_timeout():
    assert lighting.clean_values({"idleOff": 60}) == {"idleOff": 60}
    assert lighting.clean_values({"idleOff": 7}) == {} and lighting.clean_values({"idleOff": True}) == {}
    m = _module(lighting.Lighting, {"enabled": True, "mode": "static", "idleOff": 0})
    m._idle = True
    assert m.effective()["mode"] == "static"  # no timeout set: idle means nothing
    m.update_cfg({"idleOff": 30})
    assert m.effective()["mode"] == "off"
    m._idle = False
    assert m.effective()["mode"] == "static"
    m._override = {"idleOff": 0}  # a game or power source without a timeout
    m._idle = True
    assert m.effective()["mode"] == "static"
    d = m.details()
    assert d["global"]["idleOff"] == 30 and d["idleChoices"][0] == 0


def test_set_idle_reapplies(monkeypatch):
    m = _module(lighting.Lighting, {"enabled": True, "idleOff": 15})
    calls = []

    async def reapply(force=False):
        calls.append(m.effective()["mode"])

    monkeypatch.setattr(m, "reapply_if_enabled", reapply)
    asyncio.run(m.set_idle(True))
    asyncio.run(m.set_idle(True))  # no change: nothing sent
    asyncio.run(m.set_idle(False))
    assert calls == ["off", "static"]


# ------------------------------------------------------------------ battery and charger
class Stub:
    def __init__(self):
        self.overrides = []

    def supported(self):
        return True, ""

    async def set_override(self, values):
        self.overrides.append(values)

    async def notify(self):
        pass


def test_power_parts_are_checked():
    p = profiles.clean_power({"ac": {"display": {"refresh": 500, "fps": -3, "vrr": "yes", "brightness": 40.4}},
                              "battery": {"lighting": {"mode": "off", "idleOff": 30}, "nope": {}}, "other": {}})
    assert p == {"ac": {"display": {"refresh": 240, "fps": 0, "brightness": 40}},
                 "battery": {"lighting": {"mode": "off", "idleOff": 30}}}
    assert profiles.clean_part("display", {"vrr": None}) is None


def test_layer_lays_the_game_over_the_power_source_key_by_key():
    base = {"lighting": {"mode": "off", "brightness": 20}, "mode": {"mode": "silent", "smt": False}}
    top = {"lighting": {"mode": "static"}, "mode": {"mode": "manual", "tdp": 9}}
    out = profiles.layer(base, top)
    assert out["lighting"] == {"mode": "static", "brightness": 20}
    assert out["mode"] == {"mode": "manual", "tdp": 9, "boost": 0, "gpuClock": 0, "smt": False}
    assert profiles.layer(None, top) is top and profiles.layer(base, None) == base


def test_power_sources_switch_the_settings_and_send_the_display(monkeypatch):
    light, mode = Stub(), Stub()
    prof = _module(profiles.Profiles, {"powerSplit": True, "power": {
        "battery": {"lighting": {"mode": "off"}, "mode": {"mode": "silent"}, "display": {"refresh": 60, "brightness": 30}},
        "ac": {"mode": {"mode": "turbo"}}}}, {"lighting": light, "operating_mode": mode})
    prof.normalize(prof.cfg)
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: None)
    monkeypatch.setattr(profiles, "get_perf_profile", lambda: None)
    plugged = {"on": True}
    monkeypatch.setattr(profiles, "on_charger", lambda: plugged["on"])
    asyncio.run(prof.start())
    assert prof.source == "ac" and mode.overrides[-1] == {"mode": "turbo"} and light.overrides[-1] is None
    plugged["on"] = False
    asyncio.run(prof._on_power_event({}))
    assert prof.source == "battery" and mode.overrides[-1] == {"mode": "silent"} and light.overrides[-1] == {"mode": "off"}
    assert _shown(prof)[-1] == {"source": "battery", "display": {"refresh": 60, "brightness": 30}}
    # a game's own part wins over the source's
    prof.cfg["apps"] = profiles.clean_apps({"77": {"mode": {"mode": "manual", "tdp": 8}}})
    asyncio.run(prof.on_app_changed("77"))
    assert mode.overrides[-1]["mode"] == "manual" and light.overrides[-1] == {"mode": "off"}
    # editing the current source applies at once; display values are left to the frontend
    n = len(_shown(prof))
    asyncio.run(prof.set_power("battery", "lighting", {"mode": "static", "brightness": 10}))
    assert light.overrides[-1] == {"mode": "static", "brightness": 10}
    asyncio.run(prof.set_power("battery", "display", {"fps": 30}))
    assert len(_shown(prof)) == n and prof.power()["battery"]["display"] == {"fps": 30}
    with pytest.raises(ValueError):
        asyncio.run(prof.set_power("solar", "mode", {"mode": "silent"}))
    # turning the split off goes back to the modules' own settings
    asyncio.run(prof.on_app_changed(None))
    asyncio.run(prof.set_power_split(False))
    assert mode.overrides[-1] is None and light.overrides[-1] is None
    asyncio.run(prof.stop())


def test_without_the_split_nothing_changes_on_power_events(monkeypatch):
    mode = Stub()
    prof = _module(profiles.Profiles, {"power": {"battery": {"mode": {"mode": "silent"}}}}, {"operating_mode": mode})
    prof.normalize(prof.cfg)
    monkeypatch.setattr(profiles, "on_charger", lambda: False)
    asyncio.run(prof._on_power_event({}))
    assert prof.source == "battery" and mode.overrides == [] and _shown(prof) == []
    assert prof.details()["powerSplit"] is False


# ------------------------------------------------------------------ CPU threads and energy preference
def _cpu(root, smt="on", epp="balance_performance"):
    _write(root, "sys/class/dmi/id/board_name", "RC73YA")
    _write(root, om.PROFILE_FILE, "balanced")
    _write(root, om.PROFILE_CHOICES, "quiet balanced performance")
    _write(root, om.SMT_FILE, smt)
    _write(root, om.EPP_AVAILABLE, "default performance balance_performance balance_power power")
    for n in range(2):
        _write(root, f"sys/devices/system/cpu/cpufreq/policy{n}/energy_performance_preference", epp)


def test_smt_and_epp_follow_the_mode_and_come_back(sysroot, monkeypatch):
    monkeypatch.setattr(om.dbus, "try_get_property", lambda *a, **k: None)
    _cpu(sysroot)
    assert om.clean_values({"mode": "auto", "smt": False, "epp": "power"}) == {"mode": "auto", "smt": False, "epp": "power"}
    assert om.clean_values({"mode": "auto", "smt": "no", "epp": "max"}) == {"mode": "auto"}
    m = _module(om.OperatingMode, {"mode": "silent", "smt": False, "epp": "power"})
    asyncio.run(m.apply())
    assert _read(sysroot, om.SMT_FILE) == "off"
    assert _read(sysroot, "sys/devices/system/cpu/cpufreq/policy1/energy_performance_preference") == "power"
    d = m.details()
    assert d["smtState"] == "off" and d["eppNow"] == "power" and "balance_power" in d["eppOptions"]
    # a power source or game profile without them keeps the setting's values
    asyncio.run(m.set_override({"mode": "turbo"}))
    assert m.wanted()["smt"] is False and _read(sysroot, om.SMT_FILE) == "off"
    asyncio.run(m.set_override(None))
    # "leave" puts back what was there before
    m.set_options({"smt": None, "epp": None})
    asyncio.run(m.apply())
    assert _read(sysroot, om.SMT_FILE) == "on"
    assert _read(sysroot, "sys/devices/system/cpu/cpufreq/policy0/energy_performance_preference") == "balance_performance"
    asyncio.run(m.stop())
