"""Back buttons: put shortcuts on the two rear buttons, like Armoury Crate's M1/M2.

InputPlumber reads the rear buttons of the ROG Xbox Ally family as LeftPaddle1 and RightPaddle1 (its
aly2 capability map) and hands them to Steam as L4 and R4. A device profile remaps them before Steam
sees them, for every game and the Steam UI alike. InputPlumber keeps profiles in memory only: the
profile is loaded over D-Bus (CompositeDevice.LoadProfileFromYaml, which takes JSON as well), on top
of the profile that was loaded before, whose other mappings stay. Nothing is written to disk, and
turning this off loads the earlier profile again. InputPlumber starts every controller with its
default profile, so a watcher loads ours again after a restart of InputPlumber or a re-enumeration
of the controller (sleep with MCU power saving, the gyro module's Deck emulation).

"Back grip" leaves a button to Steam Input (L4/R4), where each game can map it on its own.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import dbus, device, miniyaml
from ..constants import INPUTPLUMBER_BUS
from ..log import logger
from ..module import Module, cancel_task

COMPOSITE_IFACE = "org.shadowblip.Input.CompositeDevice"
COMPOSITE_PATH = re.compile(r"/org/shadowblip/InputPlumber/CompositeDevice\d+")
DEFAULT_PROFILE = "/usr/share/inputplumber/profiles/default.yaml"
PROFILE_NAME = "Ally Companion back buttons"
BOARDS = ("RC73YA", "RC73XA", "RC72LA")
SOURCES = {"left": "LeftPaddle1", "right": "RightPaddle1"}
WATCH_S = 30.0
RESUME_DELAYS_S = (3.0, 8.0)
PATH_CACHE_S = 60.0
STATE_CACHE_S = 5.0


def _btn(name: str) -> Dict[str, Any]:
    return {"gamepad": {"button": name}}


def _key(name: str) -> Dict[str, Any]:
    return {"keyboard": name}


# action -> (label, target events); None leaves the button to Steam Input. Chords are what Steam
# itself listens for on the Deck controller InputPlumber presents: Steam + X opens the keyboard and
# InputPlumber turns Screenshot into Steam + R1.
ACTIONS: Dict[str, Tuple[str, Optional[List[Dict[str, Any]]]]] = {
    "grip": ("Back grip (L4/R4 in Steam Input)", None),
    "screenshot": ("Screenshot", [_btn("Screenshot")]),
    "qam": ("Quick Access menu", [_btn("QuickAccess")]),
    "steam": ("Steam menu", [_btn("Guide")]),
    "keyboard": ("On-screen keyboard", [_btn("Guide"), _btn("North")]),
    "view": ("View button", [_btn("Select")]),
    "menu": ("Menu button", [_btn("Start")]),
    "volup": ("Volume up", [_key("KeyVolumeUp")]),
    "voldown": ("Volume down", [_key("KeyVolumeDown")]),
    "mute": ("Mute", [_key("KeyMute")]),
    "disabled": ("Nothing (ignore presses)", []),
}

# InputPlumber's own default profile, for when neither the loaded profile nor the file can be read
BUILTIN_DEFAULT: Dict[str, Any] = {
    "version": 1, "kind": "DeviceProfile", "name": "Default",
    "mapping": [
        {"name": "LeftTop", "source_event": _btn("LeftTop"), "target_events": [_btn("LeftPaddle1")]},
        {"name": "RightTop", "source_event": _btn("RightTop"), "target_events": [_btn("RightPaddle1")]},
        {"name": "Keyboard", "source_event": _btn("Keyboard"), "target_events": [_btn("Guide"), _btn("North")]},
        {"name": "QuickAccess2", "source_event": _btn("QuickAccess2"), "target_events": [_btn("Screenshot")]},
        {"name": "Left Dial Counter-clockwise", "target_events": [_key("KeyVolumeDown")],
         "source_event": {"gamepad": {"dial": {"name": "LeftStickDial", "direction": "counter-clockwise"}}}},
        {"name": "Left Dial Clockwise", "target_events": [_key("KeyVolumeUp")],
         "source_event": {"gamepad": {"dial": {"name": "LeftStickDial", "direction": "clockwise"}}}},
        {"name": "Right Dial Counter-clockwise", "target_events": [_key("KeyBrightnessDown")],
         "source_event": {"gamepad": {"dial": {"name": "RightStickDial", "direction": "counter-clockwise"}}}},
        {"name": "Right Dial Clockwise", "target_events": [_key("KeyBrightnessUp")],
         "source_event": {"gamepad": {"dial": {"name": "RightStickDial", "direction": "clockwise"}}}},
    ],
}


def valid_profile(p: Any) -> bool:
    return isinstance(p, dict) and isinstance(p.get("mapping"), list) and all(
        isinstance(m, dict) and isinstance(m.get("source_event"), dict) and isinstance(m.get("target_events"), list)
        for m in p["mapping"])


def default_profile() -> Dict[str, Any]:
    try:
        with open(DEFAULT_PROFILE, encoding="utf-8") as f:
            p = miniyaml.load(f.read(512 * 1024))
        if valid_profile(p):
            return p
    except (OSError, miniyaml.YamlError) as e:
        logger.warning("[back_buttons] default profile not readable: %s", e)
    return json.loads(json.dumps(BUILTIN_DEFAULT))


def source_button(mapping: Dict[str, Any]) -> Optional[str]:
    gp = (mapping.get("source_event") or {}).get("gamepad")
    return gp.get("button") if isinstance(gp, dict) and isinstance(gp.get("button"), str) else None


def build_profile(base: Dict[str, Any], left: str, right: str) -> Dict[str, Any]:
    """The base profile with our mappings for the rear buttons in place of any it had."""
    ours = {side: ACTIONS[action][1] for side, action in (("left", left), ("right", right))}
    taken = {SOURCES[side] for side, targets in ours.items() if targets is not None}
    mapping = [m for m in base.get("mapping") or [] if source_button(m) not in taken]
    for side, targets in ours.items():
        if targets is not None:
            mapping.append({"name": f"{PROFILE_NAME}: {side}", "source_event": _btn(SOURCES[side]),
                            "target_events": targets})
    out: Dict[str, Any] = {"version": 1, "kind": "DeviceProfile", "name": PROFILE_NAME,
                           "description": f"Rear buttons by Ally Companion on top of {base.get('name') or 'the default profile'}",
                           "mapping": mapping}
    if isinstance(base.get("target_devices"), list):
        out["target_devices"] = base["target_devices"]
    return out


def clean_action(v: Any, fallback: str) -> str:
    return v if isinstance(v, str) and v in ACTIONS else fallback


class BackButtons(Module):
    id = "back_buttons"
    title = "Back buttons"
    toggle = True
    defaults: Dict[str, Any] = {"enabled": False, "left": "screenshot", "right": "qam", "base": None, "basePath": ""}

    def __init__(self) -> None:
        super().__init__()
        self._path: Tuple[float, Optional[str]] = (0.0, None)
        self._profile_cache: Tuple[float, Optional[str]] = (0.0, None)
        self._watch_task: Optional[asyncio.Task] = None
        self._resume_task: Optional[asyncio.Task] = None

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["left"] = clean_action(cfg.get("left"), self.defaults["left"])
        cfg["right"] = clean_action(cfg.get("right"), self.defaults["right"])
        cfg["base"] = cfg.get("base") if valid_profile(cfg.get("base")) else None
        cfg["basePath"] = cfg.get("basePath") if isinstance(cfg.get("basePath"), str) else ""

    def set_options(self, opts: Dict[str, Any]) -> bool:
        values = {k: opts[k] for k in ("left", "right") if k in opts and clean_action(opts[k], "") == opts[k]}
        if values:
            self.update_cfg(values)
        return bool(values)

    def supported(self) -> Tuple[bool, str]:
        if device.board() not in BOARDS:
            return False, f"needs a ROG Xbox Ally, ROG Xbox Ally X or ROG Ally X (board {device.board() or 'unknown'})"
        if not os.path.isdir("/usr/share/inputplumber"):
            return False, "InputPlumber not installed"
        return True, ""

    # ------------------------------------------------------------- InputPlumber
    def composite(self, fresh: bool = False) -> Optional[str]:
        ts, path = self._path
        if fresh or path is None or time.monotonic() - ts > PATH_CACHE_S:
            path = None
            try:
                paths = [p for p in dbus.tree(INPUTPLUMBER_BUS) if COMPOSITE_PATH.fullmatch(p)]
            except dbus.DBusError:
                paths = []
            for p in paths:
                if "ally" in str(dbus.try_get_property(INPUTPLUMBER_BUS, p, COMPOSITE_IFACE, "Name") or "").lower():
                    path = p
                    break
            self._path = (time.monotonic(), path)
        return path

    def _get(self, prop: str) -> Optional[Any]:
        path = self.composite()
        value = dbus.try_get_property(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, prop) if path else None
        if value is None and path:
            path = self.composite(fresh=True)  # the device may have been re-created
            value = dbus.try_get_property(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, prop) if path else None
        return value

    def profile_name(self, fresh: bool = False) -> Optional[str]:
        ts, name = self._profile_cache
        if fresh or time.monotonic() - ts > STATE_CACHE_S:
            v = self._get("ProfileName")
            name = str(v) if v is not None else None
            self._profile_cache = (time.monotonic(), name)
        return name

    def _call(self, method: str, arg: str) -> None:
        path = self.composite()
        if path is None:
            raise RuntimeError("InputPlumber's controller device not found")
        dbus.call(INPUTPLUMBER_BUS, path, COMPOSITE_IFACE, method, "s", arg)
        self._profile_cache = (0.0, None)

    def _base(self) -> Tuple[Dict[str, Any], str]:
        """The profile ours goes on top of, and its file if it came from one."""
        if self.profile_name(fresh=True) == PROFILE_NAME:
            base = self.cfg.get("base")
            return (base if valid_profile(base) else default_profile()), self.cfg.get("basePath") or ""
        path = str(self._get("ProfilePath") or "")
        base: Any = None
        try:
            text = dbus.call(INPUTPLUMBER_BUS, self.composite(), COMPOSITE_IFACE, "GetProfileYaml")
            base = miniyaml.load(text) if isinstance(text, str) else None
        except (dbus.DBusError, miniyaml.YamlError, TypeError) as e:
            logger.warning("[back_buttons] loaded profile not readable: %s", e)
        if not valid_profile(base):
            base = default_profile()
        return base, path

    def _apply_sync(self) -> None:
        if self.composite() is None:
            raise RuntimeError("InputPlumber's controller device not found")
        left, right = self.cfg.get("left", "grip"), self.cfg.get("right", "grip")
        base, base_path = self._base()
        self.update_cfg({"base": base, "basePath": base_path})
        if left == "grip" and right == "grip":
            self._revert_sync()
            return
        self._call("LoadProfileFromYaml", json.dumps(build_profile(base, left, right)))
        logger.info("[back_buttons] left: %s, right: %s", left, right)

    def _revert_sync(self) -> None:
        if self.composite() is None or self.profile_name(fresh=True) != PROFILE_NAME:
            return
        base, base_path = self.cfg.get("base"), self.cfg.get("basePath") or ""
        if base_path and os.path.isfile(base_path):
            self._call("LoadProfilePath", base_path)
        elif valid_profile(base):
            self._call("LoadProfileFromYaml", json.dumps(base))
        else:
            self._call("LoadProfilePath", DEFAULT_PROFILE)
        logger.info("[back_buttons] earlier profile loaded again")

    # ------------------------------------------------------------- module interface
    def is_applied(self) -> bool:
        both_grip = self.cfg.get("left") == "grip" and self.cfg.get("right") == "grip"
        return both_grip or self.profile_name() == PROFILE_NAME

    async def apply(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._apply_sync)

    async def revert(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._revert_sync)

    def details(self) -> Dict[str, Any]:
        return {"left": self.cfg.get("left"), "right": self.cfg.get("right"),
                "actions": [{"id": k, "label": v[0]} for k, v in ACTIONS.items()],
                "profile": self.profile_name(), "found": self.composite() is not None}

    async def start(self) -> None:
        await self.reapply_if_enabled()
        self._watch_task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        await cancel_task(self._watch_task)
        await cancel_task(self._resume_task)

    async def _check(self) -> None:
        if not self.enabled or not self.supported()[0]:
            return
        if self.cfg.get("left") == "grip" and self.cfg.get("right") == "grip":
            return
        name = await asyncio.to_thread(self.profile_name, True)
        if name is not None and name != PROFILE_NAME:
            logger.info("[back_buttons] profile %r loaded by someone else or a new device: loading ours again", name)
            await self.reapply_if_enabled()

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(WATCH_S)
            try:
                await self._check()
            except Exception as e:  # noqa: BLE001
                logger.warning("[back_buttons] check failed: %s", e)

    async def on_resume(self, slept_s: float) -> None:
        if self.enabled and (self._resume_task is None or self._resume_task.done()):
            self._resume_task = asyncio.get_running_loop().create_task(self._after_resume())

    async def _after_resume(self) -> None:
        for delay in RESUME_DELAYS_S:
            await asyncio.sleep(delay)
            self._path = (0.0, None)
            await self._check()
