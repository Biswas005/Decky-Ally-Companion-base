import { DialogBody, DialogControlsSection, DialogControlsSectionHeader, Field, ToggleField } from "@decky/ui";
import { useState } from "react";
import { appName } from "../appWatcher";
import { FSR4_VAR, hasVar, readLaunchOptions, withoutVar, withVar, writeLaunchOptions } from "../launchOptions";
import { useModule } from "../store";

/** Where the Windows-side graphics and Armoury Crate features live on SteamOS, or why they don't. */
interface Row { name: string; where: string }

const AMD: Row[] = [
  { name: "FSR 1 / Radeon Super Resolution (RSR)",
    where: "Quick Access → Performance → Scaling filter: FSR, with its own sharpness slider. Set the game below 1080p to use it. Saved per game when \"Use per-game profile\" is on." },
  { name: "NVIDIA Image Scaling alternative",
    where: "Same place: Scaling filter NIS." },
  { name: "Radeon Image Sharpening (RIS)",
    where: "The FSR sharpness slider in Quick Access → Performance sharpens the upscaled image." },
  { name: "Radeon Chill / frame rate target",
    where: "Quick Access → Performance → Framerate limit, together with the refresh rate slider (60–120 Hz on the Xbox Ally)." },
  { name: "Integer scaling",
    where: "Quick Access → Performance → Scaling mode: Integer." },
  { name: "Variable rate shading",
    where: "Quick Access → Performance → Half rate shading, for games that run at their limit." },
  { name: "FSR 2 / FSR 3 upscaling and FSR 3 frame generation in games",
    where: "Works through Proton in games that ship it: choose it in the game's own graphics settings." },
  { name: "FSR 4 (FSR Upscaling 4.1)",
    where: "AMD lists the Ryzen Z2 A for FSR 4.1 since October 2026 (on Windows through Armoury Crate). On SteamOS it is a community route for now: Proton-GE or proton-cachyos swap a game's FSR 3.1+ for FSR 4 when PROTON_FSR4_UPGRADE is set. See the FSR 4 section below." },
  { name: "TDP / power limit",
    where: "Quick Access → Performance → TDP limit (in the performance profile). This plugin's game profiles add CPU boost and fan curves per game." },
];

const NOT_POSSIBLE: Row[] = [
  { name: "AMD Fluid Motion Frames (AFMF)",
    where: "A feature of AMD's Windows driver only. Closest on SteamOS: FSR 3 frame generation in games that have it, or the community lsfg-vk layer (needs Lossless Scaling bought on Steam; its own Decky plugin)." },
  { name: "Virtual Super Resolution (VSR)",
    where: "No system-wide equivalent in Gaming Mode. Many games offer a render scale above 100 % in their own settings." },
  { name: "Radeon Anti-Lag",
    where: "No system setting on Linux. A lower frame limit and a higher refresh rate cut input lag most." },
  { name: "AMD Software overlay and recording",
    where: "Steam's performance overlay (Quick Access → Performance → Overlay level) and Steam Game Recording replace them." },
];

const ARMOURY: Row[] = [
  { name: "Operating modes (Silent, Performance, Turbo)",
    where: "Steam's performance profiles and TDP limit; per game under Game profiles here." },
  { name: "Back buttons and button mapping",
    where: "Steam Input: controller settings of each game, back grips L4/R4. Chords for screenshots and the overlay too." },
  { name: "Gyro, stick deadzones, trigger ranges",
    where: "Steam Input per game. The gyro fix on the Controller page makes Steam read the axes the right way." },
  { name: "GameVisual colour modes",
    where: "Steam Settings → Display → colour saturation and temperature." },
  { name: "Lighting (Aura)",
    where: "Lighting page: static, breathing, colour cycle, rainbow, battery level, charge display." },
  { name: "Battery care, 80 % limit, full charge",
    where: "Power & battery page: charge limit, charge to 100 % once, full charge every week." },
  { name: "Travel mode / deeper sleep",
    where: "Power & battery page: controller power saving in sleep. The sleep drain list shows what a sleep costs." },
  { name: "Stick and trigger calibration",
    where: "Not offered yet: the ASUS driver's calibration path is not safe to drive from here. Steam Input's deadzones cover small drift." },
];

/** Puts PROTON_FSR4_UPGRADE=1 in the running game's launch options; takes effect on its next start. */
function Fsr4() {
  const appId: string | null = useModule("profiles")?.details.runningApp ?? null;
  const [, rerender] = useState(0);
  const [error, setError] = useState("");
  const opts = appId ? readLaunchOptions(appId) : null;
  const on = opts != null && hasVar(opts, FSR4_VAR);
  const toggle = (v: boolean) => {
    if (!appId || opts == null) return;
    try {
      writeLaunchOptions(appId, v ? withVar(opts, FSR4_VAR, "1") : withoutVar(opts, FSR4_VAR));
      setError("");
    } catch (e) {
      setError(String(e));
    }
    setTimeout(() => rerender((n) => n + 1), 300);
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>FSR 4 upgrade</DialogControlsSectionHeader>
      <Field focusable label="How it works"
        description={"Proton-GE or proton-cachyos (installed with ProtonUp-Qt and picked under the game's Properties → Compatibility) "
          + "replace a game's FSR 3.1 or newer with FSR 4.1. Valve's own Proton ignores the setting. On the Z2 A's RDNA 2 graphics "
          + "this is unofficial on Linux: it costs more GPU time than FSR 3 and some games do not start with it, so try one game at a time."} />
      {appId ? (
        <ToggleField label={`FSR 4 for ${appName(appId)}`} checked={on} disabled={opts == null}
          description={error || (opts == null ? "Open the game's page in the library once, then come back."
            : `Launch options: ${(on ? opts : withVar(opts, FSR4_VAR, "1")) || "none"}${on ? "" : " (after switching on)"}. Takes effect on the next start.`)}
          onChange={toggle} />
      ) : (
        <Field focusable label="Start a game" description="The switch applies to the running game's launch options." />
      )}
    </DialogControlsSection>
  );
}

function Rows({ rows }: { rows: Row[] }) {
  return <>{rows.map((r) => <Field key={r.name} focusable label={r.name} description={r.where} />)}</>;
}

export function Graphics() {
  return (
    <DialogBody>
      <DialogControlsSection>
        <DialogControlsSectionHeader>AMD features: where they are on SteamOS</DialogControlsSectionHeader>
        <Rows rows={AMD} />
      </DialogControlsSection>
      <Fsr4 />
      <DialogControlsSection>
        <DialogControlsSectionHeader>Not available on SteamOS</DialogControlsSectionHeader>
        <Rows rows={NOT_POSSIBLE} />
      </DialogControlsSection>
      <DialogControlsSection>
        <DialogControlsSectionHeader>Armoury Crate features</DialogControlsSectionHeader>
        <Rows rows={ARMOURY} />
      </DialogControlsSection>
    </DialogBody>
  );
}
