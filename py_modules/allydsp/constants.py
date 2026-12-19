"""Static configuration shared by backend, CLI and tests."""
from __future__ import annotations

PLUGIN_NAME = "Ally Companion"
USER_AGENT = "ally-companion/decky (+https://github.com/Biswas005/Decky-Ally-Companion-base)"

# Dolby profile ids from the DAX3 XML, in display order.
PROFILES = [
    ("game", "Game"),
    ("dynamic", "Dynamic"),
    ("movie", "Movie"),
    ("music", "Music"),
    ("voice", "Voice"),
]
PROFILE_IDS = [p for p, _ in PROFILES]
PROFILE_LABELS = dict(PROFILES)
VOICINGS = ["balanced", "detailed", "warm"]
VOICING_LABELS = {"balanced": "Balanced", "detailed": "Detailed", "warm": "Warm"}
DEFAULT_PROFILE = "game"
DEFAULT_VOICING = "balanced"

# LV2 plugins the converted chain uses; bundled in bin/lv2 (LGPL-3).
LSP_URIS = [
    "http://lsp-plug.in/plugins/lv2/para_equalizer_x16_lr",
    "http://lsp-plug.in/plugins/lv2/mb_compressor_stereo",
    "http://lsp-plug.in/plugins/lv2/limiter_stereo",
    "http://lsp-plug.in/plugins/lv2/autogain_stereo",
    "http://lsp-plug.in/plugins/lv2/filter_stereo",
]
# Virtual bass needs Calf, which is not bundled; offered only when installed system-wide.
CALF_SATURATOR_URI = "http://calf.sourceforge.net/plugins/Saturator"

NODE_BASE = "ally_companion_dsp"
INPUT_NODE = f"effect_input.{NODE_BASE}"
OUTPUT_NODE = f"effect_output.{NODE_BASE}"
SMART_FILTER_NAME = "ally-companion-dsp"

PREGAIN_MIN_DB = -6.0
PREGAIN_MAX_DB = 6.0
