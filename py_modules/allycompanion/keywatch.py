"""Key presses on InputPlumber's virtual keyboard, read without grabbing it.

The back buttons module maps the Armoury Crate button to a key nobody uses (F23, F24) in its
InputPlumber profile; InputPlumber sends it through its "InputPlumber Keyboard" uinput device. Reading
that device as root sees the press while it still goes wherever it went before (a game ignores F23).
The device comes and goes with InputPlumber, so it is looked for again every few seconds while missing.
"""
from __future__ import annotations

import asyncio
import os
import struct
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import sysfs
from .log import logger
from .module import spawn

DEVICE_NAME = "InputPlumber Keyboard"
EV_KEY = 1
KEY_F23 = 193
KEY_F24 = 194
EVENT = struct.Struct("llHHi")  # struct input_event on 64-bit Linux
RESCAN_S = 5.0
DEBOUNCE_S = 0.4
DEV_DIR = "/dev/input"  # tests point this elsewhere


def find_devices(name: str = DEVICE_NAME) -> List[str]:
    out = []
    for d in sysfs.sorted_glob("sys/class/input/event[0-9]*"):
        if sysfs.read_str(os.path.join(d, "device", "name")) == name:
            out.append(os.path.join(DEV_DIR, os.path.basename(d)))
    return out


def key_presses(data: bytes) -> List[int]:
    """Key codes pressed (value 1) in a chunk of input events; repeats (2) and releases (0) are left out."""
    codes = []
    for i in range(0, len(data) - EVENT.size + 1, EVENT.size):
        _s, _us, etype, code, value = EVENT.unpack_from(data, i)
        if etype == EV_KEY and value == 1:
            codes.append(code)
    return codes


class KeyWatch:
    def __init__(self, keys: Dict[int, str], on_press: Callable[[str], Awaitable[Any]]) -> None:
        self.keys = dict(keys)
        self.on_press = on_press
        self.fds: Dict[int, str] = {}
        self._task: Optional[asyncio.Task] = None
        self._last: Dict[str, float] = {}
        self.presses = 0

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def found(self) -> bool:
        return bool(self.fds)

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.get_running_loop().create_task(self._scan_loop())

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        for fd in list(self.fds):
            self._close(fd)

    def _close(self, fd: int) -> None:
        try:
            asyncio.get_running_loop().remove_reader(fd)
        except (RuntimeError, ValueError):
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        self.fds.pop(fd, None)

    async def _scan_loop(self) -> None:
        while True:
            open_paths = set(self.fds.values())
            for path in await asyncio.to_thread(find_devices):
                if path in open_paths:
                    continue
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
                except OSError as e:
                    logger.warning("[keywatch] %s not readable: %s", path, e)
                    continue
                self.fds[fd] = path
                asyncio.get_running_loop().add_reader(fd, self._readable, fd)
                logger.info("[keywatch] watching %s", path)
            await asyncio.sleep(RESCAN_S)

    def _readable(self, fd: int) -> None:
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:  # the device went away
            logger.info("[keywatch] %s gone", self.fds.get(fd))
            self._close(fd)
            return
        loop = asyncio.get_running_loop()
        for code in key_presses(data):
            action = self.keys.get(code)
            if action is None:
                continue
            now = loop.time()
            if now - self._last.get(action, -1e9) < DEBOUNCE_S:
                continue
            self._last[action] = now
            self.presses += 1
            spawn(self.on_press(action))
