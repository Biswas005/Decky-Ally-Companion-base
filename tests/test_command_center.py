"""0.10.0: operating modes with manual TDP, the Armoury Crate button opening the plugin, quick settings, live values."""
import asyncio
import json
import os
import struct

import pytest

from allycompanion import keywatch, live, paths
from allycompanion.module import Context
from allycompanion.modules import back_buttons, operating_mode as om, profiles, quick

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


@pytest.fixture
def no_sm(monkeypatch):
    """No steamos-manager on the session bus."""
    monkeypatch.setattr(om.dbus, "try_get_property", lambda *a, **k: None)


def _module(cls, cfg=None, modules=None):
    m = cls()

    async def emit(e, p):
        m.emitted = getattr(m, "emitted", []) + [(e, p)]

    m.bind({**json.loads(json.dumps(cls.defaults)), **(cfg or {})}, Context(lambda: None, emit))
    if modules:
        m.ctx.modules = modules
    return m


HWMON = "sys/class/hwmon/hwmon3"


def _xbox_ally(root, profile="balanced"):
    """ROG Xbox Ally (RC73YA): asus-wmi platform profiles, TDP through the amdgpu power caps only."""
    _write(root, "sys/class/dmi/id/board_name", "RC73YA")
    _write(root, om.PROFILE_FILE, profile)
    _write(root, om.PROFILE_CHOICES, "quiet balanced performance")
    _write(root, f"{HWMON}/name", "amdgpu")
    for cap, cur in (("power1_cap", 15), ("power2_cap", 20)):
        _write(root, f"{HWMON}/{cap}", cur * MW)
        _write(root, f"{HWMON}/{cap}_default", cur * MW)
        _write(root, f"{HWMON}/{cap}_min", 0)
        _write(root, f"{HWMON}/{cap}_max", 30 * MW)


# ------------------------------------------------------------------ operating mode
def test_mode_values_are_checked():
    assert om.clean_values({"mode": "turbo", "tdp": 99}) == {"mode": "turbo"}
    assert om.clean_values({"mode": "manual", "tdp": 99, "boost": "x", "gpuClock": True}) == \
        {"mode": "manual", "tdp": 60, "boost": 0, "gpuClock": 0}
    assert om.clean_values({"mode": "rm -rf"}) is None and om.clean_values("turbo") is None
    assert profiles.clean_part("mode", {"mode": "silent"}) == {"mode": "silent"}
    assert profiles.clean_part("mode", {"mode": "nope"}) is None


def test_silent_performance_turbo_pick_the_firmware_profile_and_auto_puts_it_back(sysroot, no_sm):
    _xbox_ally(sysroot)
    m = _module(om.OperatingMode, {"mode": "silent"})
    assert m.supported()[0]
    asyncio.run(m.apply())
    assert _read(sysroot, om.PROFILE_FILE) == "quiet" and m.cfg["baseline"] == "balanced"
    m.update_cfg({"mode": "turbo"})
    asyncio.run(m.apply())
    assert _read(sysroot, om.PROFILE_FILE) == "performance" and m.cfg["baseline"] == "balanced"
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(15 * MW)  # the firmware's own limits
    m.update_cfg({"mode": "auto"})
    asyncio.run(m.apply())
    assert _read(sysroot, om.PROFILE_FILE) == "balanced" and m.cfg["baseline"] is None


def test_manual_tdp_on_the_xbox_ally_uses_the_amdgpu_caps_within_the_board_range(sysroot, no_sm, monkeypatch):
    monkeypatch.setattr(om, "PROFILE_SETTLE_S", 0)
    _xbox_ally(sysroot)
    m = _module(om.OperatingMode, {"mode": "manual", "tdp": 12})
    info = om.tdp_info()
    assert info["backend"] == "hwmon" and (info["min"], info["max"]) == (4, 20)  # steamos-manager's RC73YA range
    asyncio.run(m.apply())
    assert _read(sysroot, om.PROFILE_FILE) == "performance"  # the limits only hold there
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(12 * MW) and _read(sysroot, f"{HWMON}/power2_cap") == str(12 * MW)
    assert m.cfg["tdpWritten"]
    m.update_cfg({"tdp": 30, "boost": 0})  # clamped to the board's 20 W
    asyncio.run(m.apply())
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(20 * MW)
    m.update_cfg({"tdp": 10, "boost": 18})
    asyncio.run(m.apply())
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(10 * MW) and _read(sysroot, f"{HWMON}/power2_cap") == str(18 * MW)
    # something else changed it: the watchdog notices
    _write(sysroot, f"{HWMON}/power1_cap", 15 * MW)
    assert m._drifted()
    # back to Steam: default caps and the earlier profile
    m.update_cfg({"mode": "auto"})
    asyncio.run(m.apply())
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(15 * MW) and _read(sysroot, f"{HWMON}/power2_cap") == str(20 * MW)
    assert _read(sysroot, om.PROFILE_FILE) == "balanced" and not m.cfg["tdpWritten"]


def test_leaving_manual_for_silent_restores_the_caps_before_the_profile(sysroot, no_sm, monkeypatch):
    monkeypatch.setattr(om, "PROFILE_SETTLE_S", 0)
    _xbox_ally(sysroot)
    m = _module(om.OperatingMode, {"mode": "manual", "tdp": 8})
    asyncio.run(m.apply())
    m.update_cfg({"mode": "silent"})
    asyncio.run(m.apply())
    assert _read(sysroot, f"{HWMON}/power1_cap") == str(15 * MW) and _read(sysroot, om.PROFILE_FILE) == "quiet"


def test_manual_tdp_through_asus_armoury_writes_fast_slow_sustained_in_range(sysroot, no_sm, monkeypatch):
    monkeypatch.setattr(om, "PROFILE_SETTLE_S", 0)
    _write(sysroot, "sys/class/dmi/id/board_name", "RC72LA")
    _write(sysroot, om.PROFILE_FILE, "balanced")
    _write(sysroot, om.PROFILE_CHOICES, "quiet balanced performance")
    order = []
    real = om.sysfs.write_str

    def rec(path, value):
        order.append(os.path.basename(os.path.dirname(path)))
        real(path, value)
    monkeypatch.setattr(om.sysfs, "write_str", rec)
    for name, lo, hi in (("ppt_pl1_spl", 7, 30), ("ppt_pl2_sppt", 15, 35), ("ppt_pl3_fppt", 15, 35)):
        _write(sysroot, f"{om.ARMOURY}/{name}/current_value", hi)
        _write(sysroot, f"{om.ARMOURY}/{name}/min_value", lo)
        _write(sysroot, f"{om.ARMOURY}/{name}/max_value", hi)
        _write(sysroot, f"{om.ARMOURY}/{name}/default_value", hi)
    m = _module(om.OperatingMode, {"mode": "manual", "tdp": 10})
    asyncio.run(m.apply())
    a = lambda n: _read(sysroot, f"{om.ARMOURY}/{n}/current_value")  # noqa: E731
    assert (a("ppt_pl1_spl"), a("ppt_pl2_sppt"), a("ppt_pl3_fppt")) == ("10", "15", "15")  # SPPT/FPPT minimum 15
    assert [o for o in order if o.startswith("ppt")] == ["ppt_pl3_fppt", "ppt_pl2_sppt", "ppt_pl1_spl"]


def test_steamos_manager_takes_a_single_limit(sysroot, monkeypatch):
    _xbox_ally(sysroot)
    sm = {"TdpLimitMin": 4, "TdpLimitMax": 20, "TdpLimit": 15}
    sets = []
    monkeypatch.setattr(om, "_sm_get", lambda iface, prop: sm.get(prop))
    monkeypatch.setattr(om, "_sm_set", lambda iface, prop, sig, v: sets.append((prop, v)))
    monkeypatch.setattr(om, "PROFILE_SETTLE_S", 0)
    info = om.tdp_info()
    assert info["sm"] and info["backend"] == "hwmon"
    assert om.write_tdp(9, 9, info) == "steamos-manager" and sets[-1] == ("TdpLimit", 9)
    assert om.write_tdp(9, 14, info) == "amdgpu hwmon"  # a separate boost goes to the kernel
    assert _read(sysroot, f"{HWMON}/power2_cap") == str(14 * MW)


def test_a_game_profile_sets_the_mode_while_the_game_runs(sysroot, no_sm, monkeypatch):
    monkeypatch.setattr(om, "PROFILE_SETTLE_S", 0)
    _xbox_ally(sysroot)
    m = _module(om.OperatingMode, {"mode": "performance"})
    asyncio.run(m.apply())
    asyncio.run(m.set_override({"mode": "manual", "tdp": 7}))
    assert m.wanted()["mode"] == "manual" and _read(sysroot, f"{HWMON}/power1_cap") == str(7 * MW)
    st = asyncio.run(m.status_async())
    assert st["message"] == "Manual 7 W (game profile)"
    asyncio.run(m.set_override(None))
    assert _read(sysroot, om.PROFILE_FILE) == "balanced" and _read(sysroot, f"{HWMON}/power1_cap") == str(15 * MW)
    asyncio.run(m.stop())


def test_profiles_hand_the_mode_part_to_the_operating_mode_module(sysroot, no_sm, monkeypatch):
    _xbox_ally(sysroot)
    mode = _module(om.OperatingMode)
    prof = _module(profiles.Profiles, {"apps": {"123": {"mode": {"mode": "silent"}}}}, {"operating_mode": mode})
    prof.normalize(prof.cfg)
    perf = []
    monkeypatch.setattr(profiles, "set_perf_profile", lambda p: perf.append(p))
    asyncio.run(prof.on_app_changed("123"))
    assert _read(sysroot, om.PROFILE_FILE) == "quiet" and perf == []
    asyncio.run(prof.on_app_changed(None))
    assert _read(sysroot, om.PROFILE_FILE) == "balanced"
    asyncio.run(mode.stop())


def test_vram_options_and_write(sysroot):
    _write(sysroot, f"{om.ARMOURY}/apu_mem/current_value", "0")
    _write(sysroot, f"{om.ARMOURY}/apu_mem/possible_values", "0;1;2;3;4;5;6;7;8")
    info = om.vram_info()
    assert info["current"] == 0 and info["options"][0]["label"].startswith("Auto") and info["options"][3]["label"] == "4 GB"
    m = _module(om.OperatingMode)
    asyncio.run(m.set_vram(3))
    assert _read(sysroot, f"{om.ARMOURY}/apu_mem/current_value") == "3"
    with pytest.raises(ValueError):
        asyncio.run(m.set_vram(42))


def test_gpu_clock_through_the_overdrive_table(sysroot, no_sm):
    dev = "sys/class/drm/card0/device"
    _write(sysroot, f"{dev}/power_dpm_force_performance_level", "auto")
    _write(sysroot, f"{dev}/pp_od_clk_voltage", "OD_SCLK:\n0: 200Mhz\n1: 1600Mhz\nOD_RANGE:\nSCLK:     200Mhz       1600Mhz\n")
    g = om.gpu_info()
    assert (g["backend"], g["min"], g["max"]) == ("sysfs", 200, 1600)
    om.write_gpu(1000, g)
    assert _read(sysroot, f"{dev}/power_dpm_force_performance_level") == "manual"
    assert _read(sysroot, f"{dev}/pp_od_clk_voltage") == "c"  # the last line written commits
    om.write_gpu(0, g)
    assert _read(sysroot, f"{dev}/power_dpm_force_performance_level") == "auto"


# ------------------------------------------------------------------ Armoury Crate button
def test_armoury_crate_button_maps_to_the_keys_the_plugin_listens_for():
    base = {"name": "Default", "mapping": [
        {"name": "Keyboard", "source_event": {"gamepad": {"button": "Keyboard"}},
         "target_events": [{"gamepad": {"button": "Guide"}}, {"gamepad": {"button": "North"}}]}]}
    p = back_buttons.build_profile(base, "grip", "grip", "panel", "page")
    by_src = {back_buttons.source_button(x): x["target_events"] for x in p["mapping"]}
    assert by_src["Keyboard"] == [{"keyboard": "KeyF23"}] and by_src["LeftPaddle2"] == [{"keyboard": "KeyF24"}]
    assert sum(1 for x in p["mapping"] if back_buttons.source_button(x) == "Keyboard") == 1
    p = back_buttons.build_profile(base, "grip", "grip", "default", "default")
    assert p["mapping"] == base["mapping"]  # untouched
    assert back_buttons.OPEN_KEYS == {"panel": keywatch.KEY_F23, "page": keywatch.KEY_F24}


def test_armoury_crate_button_options_and_nothing_to_remap():
    m = _module(back_buttons.BackButtons)
    assert back_buttons.nothing_to_remap(m.cfg)
    assert not m.set_options({"acShort": "grip"})  # back grip is not an Armoury Crate button action
    assert m.set_options({"acShort": "panel", "acLong": "page"})
    assert not back_buttons.nothing_to_remap(m.cfg) and not m.opens_plugin()  # module still off
    m.cfg["enabled"] = True
    assert m.opens_plugin()
    m.normalize(m.cfg)
    assert m.cfg["acShort"] == "panel"
    cfg = {"acShort": "bogus"}
    m.normalize(cfg)
    assert cfg["acShort"] == "default" and cfg["left"] == "grip"


def _event(code, value, etype=1):
    return struct.pack("llHHi", 0, 0, etype, code, value)


def test_key_presses_parse_input_events():
    data = _event(keywatch.KEY_F23, 1) + _event(0, 0, 0) + _event(keywatch.KEY_F23, 2) + _event(keywatch.KEY_F24, 0) + _event(30, 1)
    assert keywatch.key_presses(data) == [keywatch.KEY_F23, 30]


def test_keywatch_reads_the_virtual_keyboard_without_grabbing(sysroot, tmp_path, monkeypatch):
    devdir = tmp_path / "dev"
    devdir.mkdir()
    monkeypatch.setattr(keywatch, "DEV_DIR", str(devdir))
    _write(sysroot, "sys/class/input/event7/device/name", keywatch.DEVICE_NAME)
    _write(sysroot, "sys/class/input/event3/device/name", "Some Keyboard")
    assert keywatch.find_devices() == [str(devdir / "event7")]
    fifo = devdir / "event7"
    os.mkfifo(fifo)
    got = []

    async def on_press(action):
        got.append(action)

    async def run():
        w = keywatch.KeyWatch({keywatch.KEY_F23: "panel"}, on_press)
        w.start()
        await asyncio.sleep(0.1)
        assert w.found
        wfd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
        os.write(wfd, _event(keywatch.KEY_F23, 1) + _event(keywatch.KEY_F23, 0))
        await asyncio.sleep(0.1)
        os.write(wfd, _event(keywatch.KEY_F23, 1))  # within the debounce time: ignored
        await asyncio.sleep(0.1)
        os.close(wfd)
        await asyncio.sleep(0.1)  # end of file: the device went away
        assert not w.found
        w.stop()

    asyncio.run(run())
    assert got == ["panel"]


def test_back_buttons_emit_the_press_to_the_frontend():
    m = _module(back_buttons.BackButtons)
    asyncio.run(m._on_open_key("panel"))
    assert m.emitted == [("ac_button", {"action": "panel"})]


# ------------------------------------------------------------------ quick settings
def test_radios_and_airplane_mode(sysroot):
    for i, kind in enumerate(("wlan", "bluetooth")):
        _write(sysroot, f"sys/class/rfkill/rfkill{i}/type", kind)
        _write(sysroot, f"sys/class/rfkill/rfkill{i}/soft", 0)
        _write(sysroot, f"sys/class/rfkill/rfkill{i}/hard", 0)
    assert quick.radio_state("wlan") is True and quick.radio_state("wwan") is None
    m = _module(quick.Quick)
    asyncio.run(m.airplane(True))
    assert quick.radio_state("wlan") is False and quick.radio_state("bluetooth") is False
    asyncio.run(m.radio("bluetooth", True))
    assert quick.radio_state("bluetooth") is True and quick.radio_state("wlan") is False
    with pytest.raises(ValueError):
        asyncio.run(m.radio("nfc", True))


# ------------------------------------------------------------------ live values
def test_live_external_display_backlight_and_cpu_load(sysroot, monkeypatch):
    _write(sysroot, "sys/class/drm/card1-eDP-1/status", "connected")
    _write(sysroot, "sys/class/drm/card1-DP-1/status", "disconnected")
    assert not live.external_display()
    _write(sysroot, "sys/class/drm/card1-DP-1/status", "connected")
    assert live.external_display()
    _write(sysroot, "sys/class/backlight/amdgpu_bl1/brightness", 128)
    _write(sysroot, "sys/class/backlight/amdgpu_bl1/max_brightness", 255)
    assert live.backlight_pct() == 50
    monkeypatch.setattr(live, "_prev_stat", [])
    _write(sysroot, "proc/stat", "cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4\n")
    assert live.cpu_busy() is None
    _write(sysroot, "proc/stat", "cpu  150 0 150 900 0 0 0 0 0 0\ncpu0 1 2 3 4\n")
    assert live.cpu_busy() == 50
