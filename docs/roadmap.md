# Roadmap

Targets: ROG Xbox Ally X (RC73XA), ROG Ally X (RC72LA) and, in this fork, the ROG Xbox Ally (RC73YA, untested on hardware) on SteamOS. Bazzite (same InputPlumber
stack since Bazzite 44) comes along where it costs nothing.

## Done (0.2.0, verified on the RC73XA)

1. **Skeleton**: root backend with user boundary, module registry, resume detection, D-Bus via
   busctl, device probe, Quick Access panel and fullscreen view, signed updates, CI.
2. **Controller** from Ally Fix: vibration strength, Enhanced Vibration, rumble cap and trigger
   mirror (HID-BPF), gyro fix, gamepad layout fix (Steam client shim and UI patch).
3. **Power & battery** from Ally Fix: CPU boost cap, fan curve pinning; new: custom fan curves,
   charge limit through steamos-manager, battery health, MCU power saving, boot sound.
4. **Audio** from Ally DSP: setup, presets, per-game presets, headphone pause, extras.
5. **Lighting**: static colours, MCU effects, battery level display.
6. **News**: SteamOS releases per channel, ASUS BIOS and firmware, known-issues feed.
7. **Game profiles**: per-game lighting and vibration strength.

Takeover from the predecessors is tested: Ally Fix and Ally DSP were uninstalled on the test device,
their settings and data imported, their overrides and drop-ins taken over.

Lifecycle tested on the RC73XA with the signed releases: uninstall in Decky reverts every module a
minute later (0.2.1; 0.2.0 skipped the layout and the DSP unit), `install.sh` installs and
verifies the latest release, Decky's installer installs 0.2.0, the in-app update moves it to 0.2.1
without reverting anything (the old version's cleanup timer is cancelled by the new backend), and
audio setup from scratch (ASUS download, venv, 15 presets) finishes in about 30 seconds.

## Done (0.3.0, verified on the RC73XA)

8. Entry in Steam's settings menu, live values with CPU boost details, settings backup and
   restore, controller reconnect, charge to 100 % once, daily battery health history, news toasts.
9. Game profiles with performance profile, CPU boost and fan curve.
10. Microphone noise suppression and headphone EQ (AutoEQ). The EQ chain was checked on a test
    target; with real headphones it is still untested.

## Done (0.4.0, verified on the RC72LA)

11. **ROG Ally X**: interface survey (docs/architecture.md). The gyro fix uses the Ally X's own
    InputPlumber config, the gamepad layout fix covers it too (same product id). Tested there:
    `install.sh`, speaker DSP setup, microphone chain, vibration strength, all three gyro modes
    (override, InputPlumber restart, steam_dev.cfg, revert), gamepad layout (shim patched, UI
    patch, art), CPU boost, fan pinning, lighting modes, news with BIOS and MCU firmware, the
    HueSync conflict and the Steam settings entry.

12. **CPU boost on the ROG Ally X** (0.4.1): the frequency cap survives charger events there
    (measured), so only "keep boost off" is offered; the cap refresh is greyed out.
13. **Enhanced Vibration on the ROG Ally X** (0.4.3): felt on the device, so the toggle and the
    rumble cap are offered there too.
14. **Fan fix and SteamOS 3.9.2** (0.4.4): SteamOS 3.9.2 works around the ASUS firmware bug
    that left the fans at high speed after sleep. From that version on (VERSION_ID in
    os-release, SteamOS only) the curve pinning stays off and its switch is greyed out; per-game
    fan curves still work. Checked on the RC73XA under 3.8.28 (pinning unchanged); the 3.9.2
    branch is covered by tests only.
15. **SteamOS 3.9.2 beta** (0.4.5, RC73XA): LED colours through the MCU because Linux 7.2 caps
    the LED class at 255 per zone (rings turned blue after sleep), LV2 check without `lv2ls`,
    converter venv rebuilt for Python 3.14. Setup, reconversion and the fan gate checked there.

16. **Review fixes** (0.5.0): root/user boundary for reads (safefs), checked settings and
    arguments, fan floor at the factory curve from 85 °C, headphone EQ that can only attenuate,
    jack events instead of polling, concurrent resume hooks, pre-checked update zip, hash-pinned
    converter wheels, reproducible shim, Python 3.11/3.13/3.14 in CI. Unit-tested; the device
    checks are listed below.

17. **Boot on the ROG Ally X** (0.5.1, 0.5.2): modules whose hardware appears after the plugin
    started (the controller re-enumerates about 6.5 s after boot) are started on the driver's bind.
    Checked as root on both devices: controller USB device deauthorized, Decky restarted, device
    authorized again; and a re-enumeration while the plugin runs (rings and vibration set again,
    MCU packets traced with a kprobe on the RC73XA).

18. **Second review** (0.5.3): a resume or a cap re-send no longer undoes switching CPU boost or
    fan pinning off, a speaker preset conversion cut off by an unload runs again on the next start,
    a conversion in which every preset fails is an error, unused code removed. Boost after a sleep
    with boost off stayed at the base clock on both devices (the ACPI processor cooling limit, Linux
    7.2 and 6.18); switching boost on now has it recomputed. Checked on both devices: cap writes
    traced with a kprobe, the fan race on the real EC, a conversion cut off by a Decky restart and
    redone, boost back to about 5 GHz after a self-waking sleep (RC73XA 4.56, RC72LA 4.97 GHz on a
    loaded core).

19. **Frontend review** (0.5.4): a game's own vibration strength starts from the current one;
    while a game sets the lighting or vibration, the Quick Access brightness edits that game's
    profile and the pages say so; both grip sliders keep their values when set in quick
    succession; the setup button is greyed out during a reconversion. Checked on the RC73XA with a
    simulated running app over CDP: the profile toggles, the Quick Access slider (clicked), both
    pages, both grip sliders 0.1 s apart, the setup button during a reconversion.

20. **Panel after an in-app update** (0.5.5): the replaced Quick Access panel no longer offers the
    update it has just installed; it shows a hint and switches to the new panel after 3 s.
    Checked on the RC73XA: the fix installed as 0.5.3-test, then the real update to 0.5.4 from the
    Quick Access button and Decky's dialog (hint after 1.5 s, new panel after about 6 s).
    From 0.5.6 the new version replaces the panel itself, so the replaced version does not need
    the change: checked on the RC73XA from the official 0.5.4 to a 0.5.6 build installed through
    Decky's installer (new panel after about 6.5 s).

## Open

- **1.0.0 on an RC73YA (fork)**: not verified on hardware yet. To check: the panel's EDID (vendor,
  product, range descriptor) and that gamescope takes the generated profile (refresh rate slider or
  frame limits in Steam after a restart, the panel switching rates without flicker at 48–120 Hz);
  Steam's controller state events for the idle timeout (no false input from the gyro at rest); the
  power source switch on plugging in and out (mode, lighting and display values change within a
  second or two); SMT and EPP files on the Z2 A; panel overdrive (whether asus-armoury offers it on
  this board).

- **0.10.0 on an RC73YA (fork)**: not verified on hardware yet. To check: which platform profiles the
  firmware offers (`quiet balanced performance` expected) and that Silent/Turbo change the power
  draw; Manual TDP through `power1_cap`/`power2_cap` (the draw follows the slider; the watchdog does
  not fight Steam's slider when Manual is off); the GPU clock through steamos-manager; Steam's perf
  store field names in the installed Steam (refresh rate, frame limit, VRR, scaling, overlay);
  brightness; the Armoury Crate button sending F23/F24 through "InputPlumber Keyboard" (the
  keyboard target exists on SteamOS) and opening the panel in game and in the library; the VRAM
  options (whether apu_mem exists on this board, and its sizes).

- **0.9.0 on an RC73YA (fork)**: not verified on hardware yet. To check: GE-Proton install from
  the Graphics page (the `z: -> /` link is kept), detection of a ProtonUp-Qt install, back button
  shortcuts (InputPlumber accepts the JSON profile; the watcher after sleep), travel mode (no wake
  from a button press in sleep; USB wakeup set again after resume), duality zone order (HHD's
  numbering: 1, 2 left ring, 3, 4 right), the stick drift numbers at rest, colour modes in a
  Proton game.

- **0.5.0 on the devices**: checked on the RC73XA (SteamOS 3.9.2 beta, 2026-10-07): install through
  Decky with a local zip, all module states unchanged, jack switch found (`event13`; backend CPU
  1.67 % -> 0.09 % of a core), rebuilt shim patching the real steamclient.so, floored game fan curve
  in the EC and the factory curve back afterwards, backup restore and the cancel button during a
  running setup, hash-pinned wheels with Python 3.14.6, all pages. The RC72LA took 0.5.0 from
  GitHub in-app, the RC73XA 0.5.1 through the System page (zip verified in the backend, handed to
  Decky from `/run`). A sleep/wake cycle (RTC wake) on the RC73XA with 0.5.2: resume detected,
  modules applied again. Checked by hand (2026-10-08): the gyro on the RC72LA in Steam and every
  lighting mode on the rings. Still open: a headphone plug by hand.


## Decided against

- **Stick and trigger tuning through hid_asus_ally**: the driver's response curve code sends a
  broken packet (no command byte, both sticks get the left curve), its deadzone store accepts 0..64
  while its own defaults are 100, and Steam Input already offers deadzones, outer rings, response
  curves and trigger ranges per game. Button remapping at MCU level would also confuse InputPlumber.
- **Stick calibration (fork)**: hid_asus_ally has no calibration attribute and Armoury Crate's
  calibration commands are undocumented; a wrong calibration is stored in the controller and
  follows it into Windows. The Controller page measures drift read-only and suggests a Steam Input
  deadzone instead.
- **Software ring animations (fork)**: a chase or wave would need a stream of MCU writes several
  times a second (battery, and the flash behind `5A B5` is not meant for that). Duality uses the
  MCU's own per-zone static colours.
- **TDP**: Steam shows it for the Ally through steamos-manager (performance profile only). The fork
  sets it too, from the Command Center panel (Manual mode), because the person asked for every
  Armoury Crate control in one place.
