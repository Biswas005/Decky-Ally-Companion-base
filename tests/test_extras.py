"""0.9.0: back buttons, travel mode, stick drift check, duality lighting, the profile YAML reader."""
import asyncio
import json
import os
import struct

import pytest

from allycompanion import miniyaml, paths
from allycompanion.module import Context
from allycompanion.modules import back_buttons, lighting, sticks, travel

DEFAULT_YAML = os.path.join(os.path.dirname(__file__), "fixtures", "inputplumber_default.yaml")


def _write(root, rel, text):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


def _read(root, rel):
    with open(os.path.join(root, rel)) as f:
        return f.read()


@pytest.fixture
def sysroot(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SYSROOT", str(tmp_path))
    return str(tmp_path)


def _module(cls, cfg=None, modules=None):
    m = cls()

    async def emit(e, p):
        pass

    m.bind({**json.loads(json.dumps(cls.defaults)), **(cfg or {})}, Context(lambda: None, emit))
    if modules:
        m.ctx.modules = modules
    return m


# ------------------------------------------------------------------ YAML reader
SERDE = """version: 1
kind: DeviceProfile
name: Default
target_devices:
- deck-uhid
- keyboard
mapping:
- name: 'Quoted: name'
  source_event:
    gamepad:
      button: QuickAccess2
  target_events:
  - gamepad:
      button: Screenshot
- name: Empty
  source_event:
    gamepad:
      dial:
        name: LeftStickDial
        direction: clockwise
  target_events: []
"""


def test_miniyaml_reads_inputplumbers_default_profile_and_serde_output():
    d = miniyaml.load(open(DEFAULT_YAML).read())
    assert d["name"] == "Default" and len(d["mapping"]) == 8
    assert d["mapping"][2]["target_events"] == [{"gamepad": {"button": "Guide"}}, {"gamepad": {"button": "North"}}]
    s = miniyaml.load(SERDE)
    assert s["target_devices"] == ["deck-uhid", "keyboard"]
    assert s["mapping"][0]["name"] == "Quoted: name" and s["mapping"][1]["target_events"] == []
    assert s["mapping"][1]["source_event"]["gamepad"]["dial"]["direction"] == "clockwise"
    assert miniyaml.load("null\n") is None
    assert miniyaml.load("a: [1, -1, 0]\nb: 0x0b05\nc: 'it''s'\nd: \"x # y\" # comment\n") == \
        {"a": [1, -1, 0], "b": 0x0B05, "c": "it's", "d": "x # y"}


@pytest.mark.parametrize("bad", ["a: &x 1\n", "a: |\n  text\n", "a:\n  b: 1\n    c: 2\n", "a: [1, 2\n"])
def test_miniyaml_refuses_what_it_does_not_know(bad):
    with pytest.raises(miniyaml.YamlError):
        miniyaml.load(bad)


# ------------------------------------------------------------------ back buttons
def test_back_button_profile_keeps_the_other_mappings():
    base = miniyaml.load(SERDE)
    p = back_buttons.build_profile(base, "screenshot", "grip")
    assert p["name"] == back_buttons.PROFILE_NAME and p["target_devices"] == ["deck-uhid", "keyboard"]
    assert p["mapping"][:2] == base["mapping"]
    assert p["mapping"][2]["source_event"] == {"gamepad": {"button": "LeftPaddle1"}}
    assert p["mapping"][2]["target_events"] == [{"gamepad": {"button": "Screenshot"}}]
    assert all(back_buttons.source_button(m) != "RightPaddle1" for m in p["mapping"])  # grip: Steam Input's
    base["mapping"].append({"name": "old", "source_event": {"gamepad": {"button": "RightPaddle1"}},
                            "target_events": [{"keyboard": "KeyA"}]})
    p = back_buttons.build_profile(base, "grip", "keyboard")
    right = [m for m in p["mapping"] if back_buttons.source_button(m) == "RightPaddle1"]
    assert len(right) == 1 and right[0]["target_events"] == [{"gamepad": {"button": "Guide"}}, {"gamepad": {"button": "North"}}]
    p = back_buttons.build_profile(base, "disabled", "volup")
    assert [m["target_events"] for m in p["mapping"] if back_buttons.source_button(m) == "LeftPaddle1"] == [[]]
    json.dumps(p)  # what LoadProfileFromYaml gets


class FakeIP:
    """InputPlumber's CompositeDevice over busctl."""

    def __init__(self):
        self.name, self.path, self.yaml, self.loaded = "Default", "/usr/share/inputplumber/profiles/default.yaml", SERDE, []

    def tree(self, bus):
        return ["/org/shadowblip/InputPlumber", "/org/shadowblip/InputPlumber/CompositeDevice0"]

    def get(self, bus, path, iface, prop, **k):
        return {"Name": "ASUS ROG Xbox Ally", "ProfileName": self.name, "ProfilePath": self.path}.get(prop)

    def call(self, bus, path, iface, method, sig="", *args, **k):
        if method == "GetProfileYaml":
            return self.yaml
        self.loaded.append((method, args[0]))
        if method == "LoadProfileFromYaml":
            p = json.loads(args[0])
            self.name, self.path = p["name"], ""
        elif method == "LoadProfilePath":
            self.name, self.path = "Default", args[0]


@pytest.fixture
def ip(monkeypatch, tmp_path):
    fake = FakeIP()
    default = tmp_path / "default.yaml"
    default.write_text(open(DEFAULT_YAML).read())
    fake.path = str(default)
    monkeypatch.setattr(back_buttons.dbus, "tree", fake.tree)
    monkeypatch.setattr(back_buttons.dbus, "try_get_property", fake.get)
    monkeypatch.setattr(back_buttons.dbus, "call", fake.call)
    monkeypatch.setattr(back_buttons, "DEFAULT_PROFILE", str(default))
    return fake


def test_back_buttons_load_on_top_and_put_the_earlier_profile_back(ip):
    m = _module(back_buttons.BackButtons, {"enabled": True, "left": "screenshot", "right": "qam"})
    asyncio.run(m.apply())
    method, text = ip.loaded[-1]
    p = json.loads(text)
    assert method == "LoadProfileFromYaml" and p["name"] == back_buttons.PROFILE_NAME
    assert m.cfg["base"]["name"] == "Default" and m.cfg["basePath"].endswith("default.yaml")
    assert m.is_applied()
    # a second apply builds on the saved base, not on our own profile
    m.update_cfg({"right": "steam"})
    asyncio.run(m.apply())
    p2 = json.loads(ip.loaded[-1][1])
    assert [x["name"] for x in p2["mapping"]].count(f"{back_buttons.PROFILE_NAME}: left") == 1
    assert len(p2["mapping"]) == len(p["mapping"])
    asyncio.run(m.revert())
    assert ip.loaded[-1] == ("LoadProfilePath", m.cfg["basePath"]) and ip.name == "Default"


def test_back_buttons_watcher_reloads_after_inputplumber_restarts(ip):
    m = _module(back_buttons.BackButtons, {"enabled": True, "left": "screenshot", "right": "qam"})
    m.supported = lambda: (True, "")
    asyncio.run(m.apply())
    n = len(ip.loaded)
    ip.name, ip.path = "Default", "/usr/share/inputplumber/profiles/default.yaml"  # InputPlumber restarted
    m._profile_cache = (0.0, None)
    asyncio.run(m._check())
    assert len(ip.loaded) == n + 1 and ip.name == back_buttons.PROFILE_NAME


def test_back_buttons_both_on_grip_change_nothing(ip):
    m = _module(back_buttons.BackButtons, {"enabled": True, "left": "grip", "right": "grip"})
    asyncio.run(m.apply())
    assert ip.loaded == [] and m.is_applied()
    assert not m.set_options({"left": "rm -rf"}) and m.set_options({"left": "mute"})


# ------------------------------------------------------------------ travel mode
def _usb(root, name, vendor="0b05", product="1b4c", wakeup="enabled"):
    base = f"sys/bus/usb/devices/{name}"
    _write(root, f"{base}/idVendor", vendor)
    _write(root, f"{base}/idProduct", product)
    _write(root, f"{base}/power/wakeup", wakeup)


def test_travel_mode_disables_wakeup_and_restores_everything(sysroot):
    _usb(sysroot, "1-3")
    _usb(sysroot, "1-3:1.0")  # an interface: skipped
    _usb(sysroot, "2-1", vendor="046d", product="c52b")  # a mouse: untouched
    _write(sysroot, "sys/class/firmware-attributes/asus-armoury/attributes/mcu_powersave/current_value", "0")
    _write(sysroot, "sys/class/leds/ally:rgb:joystick_rings/brightness", "200")
    m = _module(travel.Travel, {"enabled": True})
    asyncio.run(m.apply())
    assert _read(sysroot, "sys/bus/usb/devices/1-3/power/wakeup") == "disabled"
    assert _read(sysroot, "sys/bus/usb/devices/2-1/power/wakeup") == "enabled"
    assert _read(sysroot, "sys/class/firmware-attributes/asus-armoury/attributes/mcu_powersave/current_value") == "1"
    assert _read(sysroot, "sys/class/leds/ally:rgb:joystick_rings/brightness") == "0"
    assert m.is_applied() and m.cfg["saved"]["wakeup"] == {"1-3": "enabled"}
    # the controller re-enumerated after sleep: wakeup is back on, travel mode turns it off again
    _write(sysroot, "sys/bus/usb/devices/1-3/power/wakeup", "enabled")
    assert not m.is_applied()
    asyncio.run(m.apply())
    assert m.cfg["saved"]["wakeup"] == {"1-3": "enabled"}  # the original value is kept
    asyncio.run(m.revert())
    assert _read(sysroot, "sys/bus/usb/devices/1-3/power/wakeup") == "enabled"
    assert _read(sysroot, "sys/class/firmware-attributes/asus-armoury/attributes/mcu_powersave/current_value") == "0"
    assert _read(sysroot, "sys/class/leds/ally:rgb:joystick_rings/brightness") == "200"
    assert m.cfg["saved"] is None


def test_travel_mode_suppresses_the_lighting_module(sysroot, monkeypatch):
    _usb(sysroot, "1-3")
    base = "sys/class/leds/ally:rgb:joystick_rings"
    _write(sysroot, f"{base}/brightness", "0")
    _write(sysroot, f"{base}/multi_intensity", "0 0 0 0")
    light = _module(lighting.Lighting, {"enabled": True, "mode": "static", "color": "#ff0000", "brightness": 100})
    m = _module(travel.Travel, {"enabled": True}, modules={"lighting": light})
    asyncio.run(m.apply())
    assert light.effective()["mode"] == "off" and light.details()["suppressed"]
    assert _read(sysroot, f"{base}/brightness") == "0"
    asyncio.run(m.revert())
    assert light.effective()["mode"] == "static"
    assert _read(sysroot, f"{base}/multi_intensity") == " ".join([str(0xFF0000)] * 4)


# ------------------------------------------------------------------ stick drift check
def test_stick_axes_bitmap():
    assert sticks.has_stick_axes("3003f")  # X Y Z RX RY RZ + hats
    assert sticks.has_stick_axes("0 0 1b")
    assert not sticks.has_stick_axes("3")  # X Y only
    assert not sticks.has_stick_axes("")


def test_stick_analysis():
    rng = {c: (-32768, 32767) for c in (0, 1, 3, 4)}
    centre = [0] * 10
    r = sticks.analyse({0: centre, 1: centre, 3: centre, 4: centre}, rng)
    assert r["verdict"] == "fine" and r["deadzonePct"] == 0
    drift = [3277] * 10  # 10 % right
    r = sticks.analyse({0: centre, 1: centre, 3: drift, 4: [0, 300] * 5}, rng)
    assert r["left"]["verdict"] == "fine" and r["right"]["verdict"] == "drift"
    assert r["right"]["offsetPct"] == pytest.approx(10.0, abs=0.2) and r["deadzonePct"] >= 12


def test_stick_measure_reads_absinfo(monkeypatch):
    values = {0: 100, 1: -100, 3: 0, 4: 0}

    def ioctl(fd, req, buf):
        code = (req & 0xFF) - 0x40
        buf[:] = struct.pack("6i", values[code], -32768, 32767, 16, 128, 0)
    monkeypatch.setattr(sticks.fcntl, "ioctl", ioctl)
    monkeypatch.setattr(sticks.os, "open", lambda *a: 99)
    monkeypatch.setattr(sticks.os, "close", lambda fd: None)
    r = sticks.measure("/dev/input/event9", samples=3, interval=0)
    assert r["left"]["x"] == pytest.approx(0.3, abs=0.05) and r["verdict"] == "fine"


def test_find_gamepad(sysroot):
    _write(sysroot, "sys/class/input/event3/device/id/vendor", "0b05")
    _write(sysroot, "sys/class/input/event3/device/id/product", "1b4c")
    _write(sysroot, "sys/class/input/event3/device/capabilities/abs", "0")  # the keyboard interface
    _write(sysroot, "sys/class/input/event4/device/id/vendor", "0b05")
    _write(sysroot, "sys/class/input/event4/device/id/product", "1b4c")
    _write(sysroot, "sys/class/input/event4/device/capabilities/abs", "3003f")
    assert sticks.find_gamepad() == "/dev/input/event4"


# ------------------------------------------------------------------ duality
def test_duality_sends_one_colour_per_stick(sysroot, monkeypatch):
    base = "sys/class/leds/ally:rgb:joystick_rings"
    _write(sysroot, f"{base}/brightness", "255")
    _write(sysroot, f"{base}/multi_intensity", " ".join([str(0xFFFFFF)] * 4))
    sent = []
    monkeypatch.setattr(lighting.ally_hid, "send_raw", lambda packet: sent.append(bytes(packet)))
    m = _module(lighting.Lighting, {"enabled": True, "mode": "duality", "color": "#ff0000", "color2": "#0000ff",
                                    "brightness": 50})
    asyncio.run(m.apply())
    zones = {p[2]: tuple(p[4:7]) for p in sent if p[1] == 0xB3}
    assert zones == {1: (128, 0, 0), 2: (128, 0, 0), 3: (0, 0, 128), 4: (0, 0, 128)}
    assert sent[-2][1] == 0xB4 and sent[-1][1] == 0xB5
    assert _read(sysroot, f"{base}/multi_intensity") == "0 0 0 0"
    assert lighting.clean_values({"mode": "duality"}) == {"mode": "duality"}


def test_no_module_shadows_a_method_of_the_base_class():
    """0.9.0 on the device: BackButtons kept a cache in self._state, which hid Module._state()
    and broke its status ("'tuple' object is not callable")."""
    from allycompanion.module import Module
    from allycompanion.modules import MODULES
    base = {n for n in dir(Module) if callable(getattr(Module, n, None)) or isinstance(getattr(Module, n, None), property)}
    for cls in MODULES:
        clashes = set(vars(cls()).keys()) & base
        assert not clashes, f"{cls.__name__} shadows {sorted(clashes)}"


def test_back_buttons_status_reports(ip):
    m = _module(back_buttons.BackButtons, {"enabled": True, "left": "screenshot", "right": "qam"})
    m.supported = lambda: (True, "")
    asyncio.run(m.apply())
    st = asyncio.run(m.status_async())
    assert st["state"] == "applied" and st["details"]["profile"] == back_buttons.PROFILE_NAME
    assert st["details"]["left"] == "screenshot" and st["details"]["found"]
