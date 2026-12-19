"""Features added in the base Xbox Ally fork: battery use, cap test, charge display, battery saver, hardware check."""
import asyncio
import os
import time

import pytest

from allycompanion import hwcheck, paths
from allycompanion.module import Context
from allycompanion.modules import battery, cpu_boost, lighting, profiles


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    return str(tmp_path)


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


async def _emit(event, payload):
    pass


def _module(cls, cfg=None, modules=None):
    m = cls()
    ctx = Context(lambda: None, _emit)
    if modules:
        ctx.modules = modules
    m.bind({**cls.defaults, **(cfg or {})}, ctx)
    m.normalize(m.cfg)
    return m


# ------------------------------------------------------------------ battery use
def test_add_usage_keeps_the_most_recent_games():
    games = {}
    for i in range(battery.GAMES_MAX + 5):
        games = battery.add_usage(games, str(i), 1.0, 60)
    assert len(games) == battery.GAMES_MAX and "0" not in games
    games = battery.add_usage(games, "10", 0.5, 30)
    assert list(games)[-1] == "10" and games["10"] == {"wh": 1.5, "s": 90.0}


def test_game_estimate_needs_ten_minutes():
    assert battery.game_estimate({"wh": 1.0, "s": 300}, 40.0) is None
    est = battery.game_estimate({"wh": 3.0, "s": 1200}, 45.0)  # 9 W
    assert est == {"watts": 9.0, "hours": 0.3, "leftH": 5.0}


def test_sleep_entry():
    before = (50.0, 0.0, True)
    assert battery.sleep_entry(before, 49.0, 100, 0) is None  # too short
    assert battery.sleep_entry((50.0, 0.0, False), 49.0, 3600, 0) is None  # was charging
    assert battery.sleep_entry(before, 51.0, 3600, 0) is None  # charged during the sleep
    e = battery.sleep_entry(before, 48.0, 7200, 0)
    assert (e["h"], e["wh"], e["w"]) == (2.0, 2.0, 1.0)


def test_weekly_due():
    now = time.strptime("2026-12-19", "%Y-%m-%d")  # a Saturday
    assert battery.weekly_due(5, None, now)
    assert not battery.weekly_due(5, "2026-12-19", now)
    assert not battery.weekly_due(0, None, now)
    assert not battery.weekly_due(None, None, now)


def test_battery_settings_are_cleaned():
    m = _module(battery.Battery, {"games": {"12": {"wh": 1, "s": 60}, "x": {}, "13": {"wh": "a"}},
                                  "sleeps": [{"t": "2026-12-19 10:00", "h": 1, "wh": 1, "w": 1}, {"t": 5}],
                                  "fullWeekday": 9, "fullWeeklyLast": "yesterday"})
    assert list(m.cfg["games"]) == ["12"] and len(m.cfg["sleeps"]) == 1
    assert m.cfg["fullWeekday"] is None and m.cfg["fullWeeklyLast"] is None


def test_usage_goes_to_the_running_game_and_sleep_is_recorded(sysroot, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(battery.time, "time", lambda: clock[0])
    _write(sysroot, "sys/class/power_supply/BAT0/status", "Discharging\n")
    _write(sysroot, "sys/class/power_supply/BAT0/energy_now", "50000000\n")
    m = _module(battery.Battery)
    asyncio.run(m.on_app_changed("570"))
    clock[0] += 60
    _write(sysroot, "sys/class/power_supply/BAT0/energy_now", "49850000\n")  # 0.15 Wh in a minute: 9 W
    m._take_sample()
    assert m.cfg["games"]["570"] == {"wh": 0.15, "s": 60.0}
    # sleep: the loop wakes first and sees a gap, then the resume hook runs
    clock[0] += 3 * 3600
    _write(sysroot, "sys/class/power_supply/BAT0/energy_now", "47850000\n")
    m._take_sample()
    assert m.cfg["games"]["570"]["s"] == 60.0  # the sleep is not game time
    asyncio.run(m.on_resume(3 * 3600))
    assert m.cfg["sleeps"][-1]["wh"] == 2.0 and m.cfg["sleeps"][-1]["h"] == 3.0


def test_weekly_full_charge_starts_once(sysroot, monkeypatch):
    m = _module(battery.Battery, {"fullWeekday": time.localtime().tm_wday})
    started = []

    async def full_once():
        started.append(1)
    monkeypatch.setattr(m, "_read_limit", lambda: 80)
    monkeypatch.setattr(m, "charge_full_once", full_once)
    asyncio.run(m._weekly_check())
    asyncio.run(m._weekly_check())
    assert started == [1] and m.cfg["fullWeeklyLast"] == time.strftime("%Y-%m-%d")


# ------------------------------------------------------------------ cap test
def test_cap_test_result():
    assert cpu_boost.cap_test_result(2, 4, False) == "slips"
    assert cpu_boost.cap_test_result(0, 0, True) == "slips"
    assert cpu_boost.cap_test_result(0, 3, False) == "holds"
    assert cpu_boost.cap_test_result(0, 0, False) == "no_load"


def test_measured_result_overrides_the_board_default(sysroot):
    _write(sysroot, "sys/class/dmi/id/board_name", "RC73YA\n")
    m = _module(cpu_boost.CpuBoost)
    assert m.cap_slips()  # unmeasured RC73YA: like the Xbox Ally X
    m.cfg["capTest"] = cpu_boost.clean_cap_test({"board": "RC73YA", "result": "holds", "date": "2026-12-19"})
    assert not m.cap_slips()
    m.cfg["capTest"]["board"] = "RC73XA"  # measured on another board: ignored
    assert m.cap_slips()
    m.cfg["capTest"] = cpu_boost.clean_cap_test({"board": "RC73YA", "result": "no_load"})
    assert m.cap_slips() and m.measured() is None
    assert cpu_boost.clean_cap_test({"board": "x", "result": "maybe"}) is None


def test_cap_test_measures_without_kicking(sysroot, monkeypatch):
    _write(sysroot, "sys/class/dmi/id/board_name", "RC73YA\n")
    _write(sysroot, "sys/class/dmi/id/sys_vendor", "ASUSTeK COMPUTER INC.\n")
    _write(sysroot, "sys/devices/system/cpu/cpufreq/boost", "0\n")
    for n in range(2):
        _write(sysroot, f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_max_freq", "2000000\n")
        _write(sysroot, f"sys/devices/system/cpu/cpu{n}/cpufreq/scaling_cur_freq", "1990000\n")
    monkeypatch.setattr(cpu_boost, "MEASURE_WINDOW_S", 0.05)
    monkeypatch.setattr(cpu_boost, "MEASURE_POLL_S", 0.01)
    m = _module(cpu_boost.CpuBoost, {"enabled": True})

    async def scenario():
        await m.start_cap_test()
        await m._on_power_event({"ACTION": "change", "POWER_SUPPLY_TYPE": "Mains"})
        assert m._measure_state == "running"
        await m._measure_task
    asyncio.run(scenario())
    assert m.cfg["capTest"]["result"] == "holds" and m._kicks == 0 and not m.cap_slips()


def test_cap_test_needs_boost_off():
    m = _module(cpu_boost.CpuBoost, {"enabled": False})
    with pytest.raises(RuntimeError):
        asyncio.run(m.start_cap_test())


# ------------------------------------------------------------------ charge display
def test_charge_overlay_follows_the_charger(sysroot):
    _write(sysroot, "sys/class/power_supply/AC0/type", "Mains\n")
    _write(sysroot, "sys/class/power_supply/AC0/online", "0\n")
    m = _module(lighting.Lighting, {"enabled": True, "mode": "static", "chargeOverlay": True})
    assert not m.battery_display()
    _write(sysroot, "sys/class/power_supply/AC0/online", "1\n")
    assert lighting.on_charger() and m.battery_display()
    m.cfg["mode"] = "off"
    assert not m.battery_display()  # off stays off
    m.cfg.update({"mode": "static", "chargeOverlay": False})
    assert not m.battery_display()
    assert m.set_options({"chargeOverlay": True}) and m.cfg["chargeOverlay"] is True


def test_charge_overlay_is_cleaned():
    m = _module(lighting.Lighting, {"chargeOverlay": "yes"})
    assert m.cfg["chargeOverlay"] is False


# ------------------------------------------------------------------ battery saver
def test_saver_profile_picks_the_most_frugal():
    assert profiles.saver_profile(["performance", "balanced", "low-power"]) == "low-power"
    assert profiles.saver_profile(["performance", "power-saver"]) == "power-saver"
    assert profiles.saver_profile(["performance"]) is None
    assert profiles.saver_profile(None) is None


class _Fake:
    def __init__(self, ok=True):
        self.ok = ok

    def supported(self):
        return self.ok, ""


def test_battery_saver_fills_the_game_profile(monkeypatch):
    mods = {"cpu_boost": _Fake(), "lighting": _Fake(), "vibration": _Fake(False)}
    m = _module(profiles.Profiles, modules=mods)
    monkeypatch.setattr(m, "details", lambda: setattr(m, "_perf_profiles", ["performance", "low-power"]) or {})
    res = asyncio.run(m.battery_saver("570", "Dota 2"))
    entry = m.cfg["apps"]["570"]
    assert set(res["parts"]) == {"performance", "cpuBoost", "lighting"}
    assert entry["performance"] == {"profile": "low-power"} and entry["cpuBoost"] == {"boost": False}
    assert entry["lighting"] == {"mode": "off"} and "vibration" not in entry and entry["name"] == "Dota 2"
    with pytest.raises(ValueError):
        asyncio.run(m.battery_saver("../x"))


# ------------------------------------------------------------------ hardware check
def test_hardware_check_on_a_base_xbox_ally(sysroot):
    _write(sysroot, "sys/class/dmi/id/board_name", "RC73YA\n")
    _write(sysroot, "sys/devices/system/cpu/cpufreq/policy0/boost", "1\n")
    _write(sysroot, "sys/devices/system/cpu/cpufreq/policy0/scaling_driver", "amd-pstate-epp\n")
    _write(sysroot, "sys/class/power_supply/BAT0/energy_full_design", "60000000\n")
    _write(sysroot, "sys/class/power_supply/BAT0/energy_now", "30000000\n")
    items = {i["id"]: i for i in hwcheck.run_all()}
    assert len(items) == len(hwcheck.CHECKS)
    assert items["board"]["status"] == "ok" and "ROG Xbox Ally" in items["board"]["detail"]
    assert items["boost"]["status"] == "ok" and "per policy" in items["boost"]["detail"]
    assert items["battery"]["status"] == "ok" and "60 Wh" in items["battery"]["detail"]
    assert items["triggers"]["status"] == "info" and "not on this board" in items["triggers"]["detail"]
    assert items["leds"]["status"] == "missing"
    text = hwcheck.render_text(list(items.values()))
    assert text.startswith("Ally Companion hardware check") and "[missing] Stick LED rings" in text
