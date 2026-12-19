"""Feature modules in display order. The frontend groups them into pages (Audio: audio, mic, headphones; Controller: vibration,
gyro, gamepad_layout, back_buttons, sticks; Power & battery: cpu_boost, fan, battery, travel; Lighting: lighting; Game profiles: profiles;
Graphics & Windows features: graphics; News: news)."""
from __future__ import annotations

from typing import List, Type

from ..module import Module
from .audio import Audio
from .back_buttons import BackButtons
from .battery import Battery
from .cpu_boost import CpuBoost
from .fan import Fan
from .gamepad_layout import GamepadLayout
from .graphics import Graphics
from .gyro import Gyro
from .headphones import Headphones
from .lighting import Lighting
from .mic import Mic
from .news import News
from .profiles import Profiles
from .sticks import Sticks
from .travel import Travel
from .vibration import Vibration

MODULES: List[Type[Module]] = [Audio, Mic, Headphones, Vibration, Gyro, GamepadLayout, BackButtons, Sticks, CpuBoost, Fan, Battery,
                               Travel, Lighting, Profiles, Graphics, News]
