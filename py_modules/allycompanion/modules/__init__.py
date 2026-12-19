"""Feature modules in display order. The frontend groups them into pages (Audio: audio, mic, headphones; Controller: vibration,
gyro, gamepad_layout, back_buttons, sticks; Power & battery: operating_mode, cpu_boost, fan, battery, travel, quick; Display: screen; Lighting: lighting;
Game profiles: profiles; Graphics & Windows features: graphics; News: news). The Quick Access panel holds the Command Center
controls of several of them."""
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
from .operating_mode import OperatingMode
from .profiles import Profiles
from .quick import Quick
from .screen import Screen
from .sticks import Sticks
from .travel import Travel
from .vibration import Vibration

MODULES: List[Type[Module]] = [Audio, Mic, Headphones, Vibration, Gyro, GamepadLayout, BackButtons, Sticks, OperatingMode, CpuBoost,
                               Fan, Battery, Travel, Quick, Screen, Lighting, Profiles, Graphics, News]
