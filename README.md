# Ally Companion (with base ROG Xbox Ally support)

> Fork of [bassobr/Decky-Ally-Companion](https://github.com/bassobr/Decky-Ally-Companion) that adds the
> base **ROG Xbox Ally** (RC73YA, Ryzen Z2 A). See [Base ROG Xbox Ally](#base-rog-xbox-ally-rc73ya) for
> what changed and what still needs checking on real hardware.

Decky Loader plugin for the **ROG Xbox Ally** (RC73YA), **ROG Xbox Ally X** (RC73XA) and **ROG Ally X** (RC72LA) on SteamOS:
one place for the hardware features that Armoury Crate covers on Windows and Handheld Daemon on
other distributions. It builds on what SteamOS already ships (InputPlumber, steamos-manager, the
ASUS kernel drivers) instead of replacing it, and it replaces two earlier plugins:
[Ally DSP](https://github.com/bassobr/decky-ally-dsp) and [Ally Fix](https://github.com/lonsdaleite/Ally-Fix).

Tested on both devices; see [Tested devices](#tested-devices) for the few differences.

| Page | What it does |
|---|---|
| Overview | Device, system interfaces, live sensor values, CPU boost state, hardware check (fork) |
| Audio | Dolby speaker tuning from ASUS' own driver package as a PipeWire filter chain (profiles, voicings, per-game presets, leveler, dialog enhancer, pre-gain, pause on headphones); microphone noise suppression (RNNoise); headphone EQ with AutoEQ profiles |
| Controller | Grip vibration strength, Enhanced Vibration, rumble on the impulse triggers, gyro axis fix for Steam Input, Steam Input layout without trackpads and phantom rear buttons, shortcuts on the back buttons (screenshot, Quick Access, Steam menu, keyboard, volume…), the Armoury Crate button opening Ally Companion (short press: panel, long press: settings page), stick drift check with a suggested deadzone, reconnect after a hang |
| Lighting | Joystick rings: static colour, breathing, colour cycle, rainbow, duality (one colour per stick), battery level display, turn off after an idle time (fork) |
| Power & battery | Separate settings for battery and charger (fork), operating mode (Silent, Performance, Turbo, Manual with TDP, boost and GPU clock), CPU threads (SMT), CPU energy preference and VRAM size (fork), CPU boost off (on the Xbox Ally X with the frequency cap kept after charger events), fan curve pinning against fans stuck at full speed after sleep (up to SteamOS 3.9.1; 3.9.2 fixes this itself) and custom curves per profile (from 85 °C never below the factory curve), charge limit and "charge to 100 % once", battery health with daily history, controller power saving in sleep, travel mode (no wake from buttons, deeper controller sleep, lights off), boot sound |
| Game profiles | Per-game operating mode and TDP, lighting, vibration strength, CPU boost and fan curve (per-game sound lives on the Audio page) |
| News | SteamOS releases of the installed channel with the Ally-related changes, BIOS for the board (EZ Flash download), known issues; new items as a toast |
| System | Plugin updates, settings backup and restore, diagnostics |
| Graphics & Windows features | Per-game frame generation (lsfg-vk), sharpening (vkBasalt), colour modes like GameVisual (vkBasalt LUTs), FSR 4 upgrade (GE-Proton, also found when installed by ProtonUp-Qt or ProtonPlus), render resolution; installs those tools into the home folder (SteamOS and Bazzite) (fork) |

The Quick Access panel is a Command Center like Armoury Crate's (fork): separate settings for battery
and charger; operating mode with manual TDP, boost and GPU clock (per game if wanted), CPU boost, CPU
threads, energy preference; brightness, the game's resolution, refresh rate, frame limit, VRR, scaling
mode and filter (FSR/RSR, NIS) with sharpness, performance overlay, panel overdrive and the refresh
rate unlock for panels gamescope does not know; the running game's frame generation, sharpening and
colour mode; a real-time monitor; airplane mode, Wi-Fi, Bluetooth, microphone mute, travel mode,
battery care; the sound preset and the lighting (on/off, brightness, turn off when idle). Display values are Steam's own settings, so Steam's Performance tab shows the
same and saves them per game. With "Armoury Crate button opens this panel" on, a short press of the
Armoury Crate button opens the panel and a long press the fullscreen view (Quick Access → Ally
Companion → All settings, or Steam's Settings → Ally Companion).

On Bazzite with Handheld Daemon instead of InputPlumber, the button remap is not available (Handheld
Daemon owns the controller); everything else in the panel works.

Coming from Ally Fix or Ally DSP: install Ally Companion, then uninstall the old plugin in Decky.
Until then the matching pages stay passive. Settings, the Dolby tuning and the converter
environment are taken over; nothing has to be set up again.

## Tested devices

| Device | Board | APU | Tested with |
|---|---|---|---|
| ROG Xbox Ally X | RC73XA | Ryzen AI Z2 Extreme | BIOS 317, SteamOS 3.8.28 and 3.9.2 beta, Decky Loader 3.2.10-pre1 |
| ROG Ally X | RC72LA | Ryzen Z1 Extreme | BIOS 312, SteamOS 3.8.28, Decky Loader 3.2.9 |
| ROG Xbox Ally | RC73YA | Ryzen Z2 A | **Not yet tested on hardware** (this fork) |

All pages work on both. Differences:

- **Rumble on the impulse triggers** is Xbox Ally X only; the Ally X has no trigger motors.
  Enhanced Vibration works on both.
- **CPU boost**: on the Xbox Ally X the firmware drops the frequency cap on every charger plug and
  the plugin re-sends it. On the Ally X the cap holds (measured), so only "keep boost off" is
  offered there.
- **Gyro fix** on the Ally X: InputPlumber presents it with the same controller id and sensor
  orientation as the Xbox Ally X, and the fix applies and reverts the same way.

### Base ROG Xbox Ally (RC73YA)

What this fork changes for the RC73YA:

- The board is recognised (`RC73YA` → "ROG Xbox Ally"), so the gamepad layout fix and every
  board-gated page run there instead of reporting "unsupported device".
- **Rumble on the impulse triggers** stays off: the base Xbox Ally has no trigger motors.
  Grip vibration strength and Enhanced Vibration are offered (same MCU command set).
- **Gyro fix** uses InputPlumber's `50-rog_xbox_ally.yaml`, the same config as the Xbox Ally X.
- **Speaker DSP** uses the Dolby tuning for codec subsystem `10431394` from the same ASUS package as
  the Xbox Ally X.
- **CPU boost**: the Ryzen Z2 A can expose boost per cpufreq policy only (no global
  `cpufreq/boost`), so the module falls back to writing every `policyN/boost`. Whether the firmware
  drops the frequency cap on charger events is not measured yet, so the Xbox Ally X behaviour
  (re-send the cap) is used.
- **Manual TDP**: asus-armoury has no power limits for the RC73YA, so the limits go to the amdgpu
  power caps (`power1_cap` sustained, `power2_cap` boost), within 4–20 W like steamos-manager's
  device file for this board, in the firmware's performance profile.
- **Refresh rate**: gamescope has no display profile for this panel, so Steam shows no refresh rate
  and gamescope cannot switch it. Quick Access → Ally Companion → Display → "Unlock the refresh
  rate" writes one for the built-in panel from its EDID to `~/.config/gamescope/` (home folder only,
  so SteamOS and Bazzite alike); after a restart the refresh rate and frame limits show in the panel
  and in Steam's Performance tab.
- Lighting, fan curves, battery and the rest detect their sysfs interfaces at runtime and are
  greyed out with a reason if the RC73YA lacks one.

Still to verify on a real RC73YA: diagnostics output (`allycompanion.cli diagnostics`), trigger
motors absent, LED rings present, fan curve hwmon, CPU boost path and cap behaviour, Dolby tuning.

The original ROG Ally is not targeted. Open checks are listed in
[docs/roadmap.md](docs/roadmap.md).

## Install

Requires Decky Loader. In Desktop Mode, open Konsole:

```bash
curl -sL https://github.com/Biswas005/Decky-Ally-Companion-base/raw/main/install.sh -o /tmp/ally-companion-install.sh && sudo bash /tmp/ally-companion-install.sh
```

Updates are offered in the plugin (System page). The plugin runs as root (Decky flag `root`);
see [SECURITY.md](SECURITY.md).

## Command line

```bash
cd ~/homebrew/plugins/"Ally Companion"
sudo PYTHONPATH=py_modules python3 -m allycompanion.cli info
sudo PYTHONPATH=py_modules python3 -m allycompanion.cli diagnostics
```

## Development

```bash
git submodule update --init                # converter (speaker-tuning-to-easyeffects)
pnpm install && pnpm build                 # frontend
python3 -m pytest tests -q                 # backend (CI: Python 3.11, 3.13, 3.14)
scripts/assemble-converter.sh              # copy the converter from the submodule
scripts/fetch-lsp.sh                       # bundle the LSP LV2 plugins
DECK_SUDO_PASS=... scripts/dev-deploy.sh deck@<ip>   # copy to the handheld, restart Decky
shim/build.sh                              # Steam client shim in a pinned container (podman;
                                           # CONTAINER_ENGINE=docker works too), reproducible
```

Architecture and the interfaces found on the device: [docs/architecture.md](docs/architecture.md).
Plan and open points: [docs/roadmap.md](docs/roadmap.md).

Signing key for this fork (once, from a terminal with `gh` signed in): `bash scripts/setup-signing.sh`.
It stores the seed in the `MINISIGN_SEED` secret without printing it and commits the public key.

Releases: tag `vX.Y.Z` matching `package.json`. GitHub Actions builds, tests, packages
`ally-companion-X.Y.Z.zip`, signs `SHA256SUMS` with the `MINISIGN_SEED` secret and publishes the
release.

## License

MIT. Third-party code and binaries: [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
