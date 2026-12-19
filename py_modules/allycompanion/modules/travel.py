"""Travel mode: keep the handheld asleep in a bag.

- The controller can no longer wake the system: its USB device's power/wakeup goes to "disabled"
  (the power button still wakes it). The kernel forgets that when the controller re-enumerates,
  which it does after a sleep with MCU power saving, so it is set again after resume and on every
  new controller device.
- MCU power saving (asus-armoury mcu_powersave) on: the controller is powered off in sleep, which
  costs less battery. Its earlier value comes back when travel mode ends.
- The rings go dark: the lighting module is suppressed, or, with lighting control off, the LED
  class brightness goes to 0 and back.

Everything is runtime state or a firmware switch the module puts back; nothing is installed.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional, Tuple

from .. import sysfs
from ..log import logger
from ..module import Module, cancel_task
from .battery import armoury, set_armoury

USB_GLOB = "sys/bus/usb/devices/*"
CONTROLLER_IDS = {("0b05", "1abe"), ("0b05", "1b4c")}  # ROG Ally; ROG Ally X and ROG Xbox Ally family
LED_BRIGHTNESS = "sys/class/leds/ally:rgb:joystick_rings/brightness"
RESUME_DELAYS_S = (3.0, 8.0)


def controller_usb_devices() -> List[str]:
    """sysfs directories of the controller's USB device(s) that have a wakeup switch."""
    out = []
    for d in sysfs.sorted_glob(USB_GLOB):
        if ":" in os.path.basename(d):
            continue  # an interface, not a device
        ids = ((sysfs.read_str(os.path.join(d, "idVendor")) or "").lower(),
               (sysfs.read_str(os.path.join(d, "idProduct")) or "").lower())
        if ids in CONTROLLER_IDS and os.path.exists(os.path.join(d, "power", "wakeup")):
            out.append(d)
    return out


def wakeup_states() -> Dict[str, str]:
    return {os.path.basename(d): sysfs.read_str(os.path.join(d, "power", "wakeup")) or "" for d in controller_usb_devices()}


class Travel(Module):
    id = "travel"
    title = "Travel mode"
    toggle = True
    defaults: Dict[str, Any] = {"enabled": False, "lightsOff": True, "saved": None}

    def __init__(self) -> None:
        super().__init__()
        self._resume_task: Optional[asyncio.Task] = None

    def normalize(self, cfg: Dict[str, Any]) -> None:
        cfg["lightsOff"] = cfg.get("lightsOff") is not False
        saved = cfg.get("saved")
        if not isinstance(saved, dict):
            cfg["saved"] = None
            return
        wake = saved.get("wakeup") if isinstance(saved.get("wakeup"), dict) else {}
        cfg["saved"] = {
            "wakeup": {str(k): v for k, v in wake.items() if v in ("enabled", "disabled")},
            "mcuPowersave": saved.get("mcuPowersave") if saved.get("mcuPowersave") in ("0", "1") else None,
            "ledBrightness": saved.get("ledBrightness") if isinstance(saved.get("ledBrightness"), int)
            and not isinstance(saved.get("ledBrightness"), bool) and 0 <= saved["ledBrightness"] <= 255 else None,
        }

    def set_options(self, opts: Dict[str, Any]) -> bool:
        if isinstance(opts.get("lightsOff"), bool) and opts["lightsOff"] != self.cfg.get("lightsOff"):
            self.update_cfg({"lightsOff": opts["lightsOff"]})
            return True
        return False

    def supported(self) -> Tuple[bool, str]:
        if not controller_usb_devices() and armoury("mcu_powersave") is None:
            return False, "neither the controller's USB wakeup nor MCU power saving found"
        return True, ""

    def _saved(self) -> Dict[str, Any]:
        s = self.cfg.get("saved")
        return dict(s) if isinstance(s, dict) else {"wakeup": {}, "mcuPowersave": None, "ledBrightness": None}

    # ------------------------------------------------------------- pieces
    def _wake_off(self) -> None:
        saved = self._saved()
        wake = dict(saved.get("wakeup") or {})
        for d in controller_usb_devices():
            path = os.path.join(d, "power", "wakeup")
            cur = sysfs.read_str(path) or ""
            wake.setdefault(os.path.basename(d), cur if cur in ("enabled", "disabled") else "enabled")
            if cur != "disabled":
                sysfs.write_str(path, "disabled")
        saved["wakeup"] = wake
        self.update_cfg({"saved": saved})

    def _mcu_on(self) -> None:
        cur = armoury("mcu_powersave")
        if cur is None:
            return
        saved = self._saved()
        if saved.get("mcuPowersave") is None:
            saved["mcuPowersave"] = cur
            self.update_cfg({"saved": saved})
        if cur != "1":
            set_armoury("mcu_powersave", "1")

    async def _lights(self, off: bool) -> None:
        lighting = (self.ctx.modules.get("lighting") if self.ctx else None)
        if lighting is not None and lighting.enabled and hasattr(lighting, "set_suppressed"):
            await lighting.set_suppressed(off)
            return
        path = sysfs.p(LED_BRIGHTNESS)
        if not os.path.exists(path):
            return
        saved = self._saved()
        if off:
            cur = sysfs.read_int(path)
            if saved.get("ledBrightness") is None and cur is not None:
                saved["ledBrightness"] = cur
                self.update_cfg({"saved": saved})
            await asyncio.to_thread(sysfs.try_write, path, "0", "[travel]")
        elif saved.get("ledBrightness") is not None:
            await asyncio.to_thread(sysfs.try_write, path, str(saved["ledBrightness"]), "[travel]")
            saved["ledBrightness"] = None
            self.update_cfg({"saved": saved})
        if lighting is not None and hasattr(lighting, "set_suppressed"):
            await lighting.set_suppressed(False)

    # ------------------------------------------------------------- module interface
    def is_applied(self) -> bool:
        wake_ok = all(v == "disabled" for v in wakeup_states().values())
        mcu = armoury("mcu_powersave")
        return wake_ok and (mcu is None or mcu == "1")

    async def apply(self) -> None:
        async with self._lock:
            errors = []
            for step in (self._wake_off, self._mcu_on):
                try:
                    await asyncio.to_thread(step)
                except OSError as e:
                    errors.append(str(e))
            await self._lights(bool(self.cfg.get("lightsOff", True)))
            logger.info("[travel] on%s", f" (with errors: {'; '.join(errors)})" if errors else "")
            if errors:
                raise RuntimeError("; ".join(errors))

    async def revert(self) -> None:
        async with self._lock:
            saved = self._saved()
            errors = []
            states = saved.get("wakeup") or {}
            for d in controller_usb_devices():
                want = states.get(os.path.basename(d)) or (next(iter(states.values())) if states else "enabled")
                if not sysfs.try_write(os.path.join(d, "power", "wakeup"), want, "[travel]"):
                    errors.append(f"wakeup of {os.path.basename(d)}")
            prev = saved.get("mcuPowersave")
            if prev is not None and armoury("mcu_powersave") not in (None, prev):
                try:
                    await asyncio.to_thread(set_armoury, "mcu_powersave", prev)
                except OSError as e:
                    errors.append(str(e))
            await self._lights(False)
            self.update_cfg({"saved": None})
            logger.info("[travel] off")
            if errors:
                raise RuntimeError("could not restore " + ", ".join(errors))

    def details(self) -> Dict[str, Any]:
        mcu = armoury("mcu_powersave")
        return {"wakeup": wakeup_states(), "mcuPowersave": None if mcu is None else mcu == "1",
                "lightsOff": self.cfg.get("lightsOff", True)}

    async def start(self) -> None:
        await self.reapply_if_enabled()
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.subscribe("usb", self._on_usb)

    async def stop(self) -> None:
        if self.ctx and self.ctx.uevent:
            self.ctx.uevent.unsubscribe("usb", self._on_usb)
        await cancel_task(self._resume_task)

    async def _on_usb(self, event: Dict[str, str]) -> None:
        """A controller device came (back): it starts with wakeup enabled."""
        if self.enabled and event.get("ACTION") in ("add", "bind") and event.get("DEVTYPE") == "usb_device":
            await self.on_resume(0.0)

    async def on_resume(self, slept_s: float) -> None:
        if self.enabled and (self._resume_task is None or self._resume_task.done()):
            self._resume_task = asyncio.get_running_loop().create_task(self._after_resume())

    async def _after_resume(self) -> None:
        for delay in RESUME_DELAYS_S:
            await asyncio.sleep(delay)
            if self.enabled:
                try:
                    async with self._lock:
                        await asyncio.to_thread(self._wake_off)
                except OSError as e:
                    logger.warning("[travel] wakeup not set after resume: %s", e)
