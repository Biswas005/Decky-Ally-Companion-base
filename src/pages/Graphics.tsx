import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { useDebounced } from "../hooks/useDebounced";
import {
  compatTools, FRAMEGEN_VARS, FSR4_VAR, getVar, hasVar, readCompatTool, readLaunchOptions, readResolution, setCompatTool,
  setResolution, SHARPEN_VARS, withoutVars, withVars, writeLaunchOptions,
} from "../launchOptions";
import { confirm, restartSteam } from "../steamRestart";
import { mod, useModule, usePluginState } from "../store";
import type { GraphicsDetails, ModuleStatus } from "../types";

/** Where the Windows-side features live on SteamOS when they are Steam's own, or why they don't exist. */
interface Row { name: string; where: string }

const STEAM_OWN: Row[] = [
  { name: "FSR 1 / Radeon Super Resolution (RSR), NIS",
    where: "Quick Access → Performance → Scaling filter. Set the game below 1080p to use it; the sharpness slider is there too." },
  { name: "Radeon Chill / frame rate target",
    where: "Quick Access → Performance → Framerate limit and refresh rate (60–120 Hz)." },
  { name: "Integer scaling, half rate shading, TDP",
    where: "Quick Access → Performance. Steam saves them per game with \"Use per-game profile\"." },
  { name: "Performance overlay and recording",
    where: "Quick Access → Performance → Overlay level, and Steam Game Recording." },
];

const NOT_POSSIBLE: Row[] = [
  { name: "AMD Fluid Motion Frames (AFMF) itself",
    where: "Part of AMD's Windows driver. Frame generation below uses lsfg-vk instead; FSR 3 frame generation works in games that ship it." },
  { name: "Xbox Game Bar, Game Pass app",
    where: "Windows only." },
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

function Rows({ rows }: { rows: Row[] }) {
  return <>{rows.map((r) => <Field key={r.name} focusable label={r.name} description={r.where} />)}</>;
}

// ------------------------------------------------------------------ tools
function ToolRow({ g, tool, label, installed, detail, description, removeArg }: {
  g: GraphicsDetails; tool: string; label: string; installed: boolean; detail: string; description: string; removeArg?: string;
}) {
  const busy = g.busy === tool;
  const other = !!g.busy && !busy;
  const act = async () => {
    if (installed) {
      if (!(await confirm(`Remove ${label}`, `Remove ${label} from this handheld? Games set to use it go back to normal.`, "Remove"))) return;
      void mod.action("graphics", "remove", { tool, ...(removeArg ? { version: removeArg } : {}) });
    } else {
      void mod.action("graphics", "install", { tool });
    }
  };
  return (
    <ButtonItem layout="below" label={label} disabled={busy || other}
      description={busy ? (g.busyOp === "install" ? "Downloading and checking… this can take a few minutes." : "Removing…") : `${detail} ${description}`}
      onClick={() => void act()}>
      {busy ? "Working…" : installed ? "Remove" : "Install"}
    </ButtonItem>
  );
}

function Tools({ m }: { m: ModuleStatus<GraphicsDetails> }) {
  const g = m.details as GraphicsDetails;
  const t = g.tools ?? {};
  const ge = t.geproton, lsfg = t.lsfg, vkb = t.vkbasalt;
  const ls = lsfg?.lossless;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Tools</DialogControlsSectionHeader>
      <Field focusable label="Installed in your home folder only"
        description="Nothing of the system is changed, so this works the same on SteamOS and Bazzite and survives OS updates. Every download is checked against a pinned or published checksum." />
      {t.error && <Field focusable label="Tool status not available" description={t.error} />}
      {m.message && m.state === "error" && <Field focusable label="Last install failed" description={m.message} />}
      {ge && (
        <ToolRow g={g} tool="geproton" label="GE-Proton" installed={false}
          detail={ge.installed ? `Installed: ${ge.versions.join(", ")}.` : "Not installed."}
          description={ge.installed ? "Install again to add the newest version. Restart Steam after installing so games can use it."
            : "Needed for the FSR 4 upgrade. Restart Steam after installing."} />
      )}
      {ge?.installed && ge.versions.length > 1 && (
        <ToolRow g={g} tool="geproton" label={`Remove ${ge.versions[ge.versions.length - 1]}`} installed={true}
          removeArg={ge.versions[ge.versions.length - 1]} detail="Oldest installed version." description="" />
      )}
      {lsfg && (
        <ToolRow g={g} tool="lsfg" label="lsfg-vk (frame generation)" installed={lsfg.installed}
          detail={lsfg.installed ? `Version ${lsfg.version}.` : "Not installed."}
          description={!ls?.installed ? "Also needs Lossless Scaling from the Steam store (paid), which holds the frame generation model."
            : !ls.branchOk ? `Lossless Scaling is installed; in its Properties → Betas pick "lsfg-vk" (now: ${ls.branch}).`
            : ls.dll ? "Lossless Scaling is ready." : "Lossless Scaling is on the lsfg-vk branch; let Steam finish its update."} />
      )}
      {vkb && (vkb.system ? (
        <Field focusable label="vkBasalt (sharpening)" description="Part of this system already." />
      ) : (
        <ToolRow g={g} tool="vkbasalt" label="vkBasalt (sharpening)" installed={vkb.installed}
          detail={vkb.installed ? `Version ${vkb.version}.` : "Not installed."}
          description="Contrast adaptive sharpening, like Radeon Image Sharpening, for games set below." />
      ))}
      <ButtonItem layout="below" description="Steam only sees newly installed GE-Proton versions after a restart."
        onClick={() => void restartSteam()}>
        Restart Steam
      </ButtonItem>
    </DialogControlsSection>
  );
}

// ------------------------------------------------------------------ per game
const RESOLUTIONS = [
  { data: "Default", label: "Screen resolution (default)" },
  { data: "2560x1440", label: "2560 × 1440 (VSR-style, 1.33×)" },
  { data: "3840x2160", label: "3840 × 2160 (VSR-style, 2×)" },
];
const MULTIPLIERS = [{ data: 0, label: "Off" }, { data: 2, label: "2× (60 → 120 fps)" }, { data: 3, label: "3×" }, { data: 4, label: "4×" }];

function useGameIds(): string[] {
  const s = usePluginState().state;
  const running = s?.modules.profiles?.details.runningApp ?? null;
  const saved = Object.keys(s?.modules.profiles?.details.apps ?? {});
  const played = (s?.modules.battery?.details.games ?? []).map((g) => g.appId);
  return Array.from(new Set([...(running ? [running] : []), ...saved, ...played]));
}

function ThisGame({ g }: { g: GraphicsDetails }) {
  const ids = useGameIds();
  const running = useModule("profiles")?.details.runningApp ?? null;
  const [picked, setPicked] = useState<string | null>(null);
  const appId = picked && ids.includes(picked) ? picked : ids[0] ?? null;
  const [tick, setTick] = useState(0);
  const [error, setError] = useState("");
  const [tools, setTools] = useState<{ strToolName: string; strDisplayName: string }[]>([]);
  const [res, setRes] = useState<string | null>(null);
  useEffect(() => {
    if (!appId) return;
    void compatTools(appId).then(setTools);
    void readResolution(appId).then(setRes);
  }, [appId, tick]);
  if (!appId) {
    return (
      <DialogControlsSection>
        <DialogControlsSectionHeader>Per game</DialogControlsSectionHeader>
        <Field focusable label="Start a game once" description="Games you play show up here, so each can get its own frame generation, sharpening, FSR 4 and render resolution." />
      </DialogControlsSection>
    );
  }
  const opts = readLaunchOptions(appId);
  const tool = readCompatTool(appId) ?? "";
  const geTools = tools.filter((x) => /^GE-Proton/i.test(x.strToolName));
  const onGe = /^GE-Proton/i.test(tool);
  const refresh = () => setTimeout(() => setTick((n) => n + 1), 400);
  const apply = (fn: () => void) => {
    try { fn(); setError(""); } catch (e) { setError(String(e)); }
    refresh();
  };
  const setOpts = (next: string) => apply(() => writeLaunchOptions(appId, next));
  const t = g.tools ?? {};
  const lsfgReady = !!t.lsfg?.installed && !!t.lsfg?.lossless?.branchOk;
  const vkbReady = !!t.vkbasalt?.installed;
  const mult = opts ? Number(getVar(opts, "LSFGVK_MULTIPLIER") ?? 0) : 0;
  const perf = opts ? getVar(opts, "LSFGVK_PERFORMANCE_MODE") === "1" : false;
  const sharpOn = opts ? hasVar(opts, "ENABLE_VKBASALT") : false;
  const fsr4 = opts ? hasVar(opts, FSR4_VAR) : false;
  const frameGen = (n: number, perfMode: boolean) => {
    if (opts == null) return;
    if (!n) return setOpts(withoutVars(opts, FRAMEGEN_VARS));
    setOpts(withVars(withoutVars(opts, FRAMEGEN_VARS), {
      LSFGVK_ENV: "1", LSFGVK_MULTIPLIER: String(n), ...(perfMode ? { LSFGVK_PERFORMANCE_MODE: "1" } : {}),
      ENABLE_GAMESCOPE_WSI: "0", DXVK_HDR: "0",
    }));
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Per game</DialogControlsSectionHeader>
      <DropdownItem label="Game" rgOptions={ids.map((id) => ({ data: id, label: `${appName(id)}${id === running ? " (running)" : ""}` }))}
        selectedOption={appId} onChange={(o) => setPicked(o.data)} />
      {error && <Field focusable label="Steam refused the change" description={error} />}
      {opts == null && <Field focusable label="Open this game's page in the library once" description="Steam loads a game's settings there; then come back." />}
      <Field focusable label="When changes apply" description={appId === running ? "On the game's next start. Quit and start it again." : "On the game's next start."} />

      <ToggleField label="Use GE-Proton" checked={onGe} disabled={!geTools.length && !onGe}
        description={geTools.length ? `Compatibility tool: ${onGe ? tool : tool || "Steam's default"}. Needed for FSR 4.`
          : t.geproton?.installed ? "Restart Steam so it lists GE-Proton." : "Install GE-Proton above first."}
        onChange={(v) => apply(() => setCompatTool(appId, v ? geTools[0].strToolName : ""))} />
      <ToggleField label="FSR 4 upgrade" checked={fsr4} disabled={opts == null || (!fsr4 && !onGe)}
        description={"Swaps the game's FSR 3.1 or newer for FSR 4.1 (pick FSR in the game's graphics settings). "
          + "Unofficial on the Z2 A's RDNA 2 graphics: costs more GPU time than FSR 3 and some games do not start with it."
          + (onGe ? "" : " Needs GE-Proton for this game.")}
        onChange={(v) => opts != null && setOpts(v ? withVars(opts, { [FSR4_VAR]: "1" }) : withoutVars(opts, [FSR4_VAR]))} />

      <DropdownItem label="Frame generation (lsfg-vk)" rgOptions={MULTIPLIERS} selectedOption={mult} disabled={opts == null || (!lsfgReady && !mult)}
        description={lsfgReady ? "AFMF-style generated frames. Cap the game at 30–60 fps in Quick Access for even pacing. HDR and gamescope WSI are turned off for this game while on."
          : "Install lsfg-vk and set up Lossless Scaling above first."}
        onChange={(o) => frameGen(o.data, perf)} />
      {mult > 0 && (
        <ToggleField label="Frame generation: performance mode" checked={perf}
          description="A lighter model: less GPU time, slightly lower quality. Recommended on the Z2 A."
          onChange={(v) => frameGen(mult, v)} />
      )}

      <ToggleField label="Sharpening (vkBasalt CAS)" checked={sharpOn} disabled={opts == null || (!vkbReady && !sharpOn)}
        description={vkbReady ? "Radeon Image Sharpening-style. Strength below, for every game that has it on. The Home key toggles it in game."
          : "Install vkBasalt above first."}
        onChange={(v) => opts != null && setOpts(v
          ? withVars(opts, { ENABLE_VKBASALT: "1", VKBASALT_CONFIG_FILE: g.vkbasaltConf })
          : withoutVars(opts, SHARPEN_VARS))} />

      <DropdownItem label="Render resolution" rgOptions={RESOLUTIONS} selectedOption={RESOLUTIONS.some((r) => r.data === res) ? res : "Default"}
        description="Above the screen's 1080p the game renders larger and is scaled down: sharper edges, like AMD Virtual Super Resolution, at a big performance cost. Experimental."
        onChange={(o) => apply(() => setResolution(appId, o.data))} />
    </DialogControlsSection>
  );
}

function Sharpness({ g }: { g: GraphicsDetails }) {
  const [v, setV] = useState<number>(Math.round((g.sharpness ?? 0.4) * 100));
  useEffect(() => setV(Math.round((g.sharpness ?? 0.4) * 100)), [g.sharpness]);
  const send = useDebounced((x: number) => void mod.action("graphics", "set_sharpness", { value: x / 100 }));
  if (!g.tools?.vkbasalt?.installed) return null;
  return (
    <DialogControlsSection>
      <SliderField label="Sharpening strength" value={v} min={0} max={100} step={5} showValue valueSuffix=" %"
        description="For every game with sharpening on; takes effect on the game's next start."
        onChange={(x) => { setV(x); send(x); }} />
    </DialogControlsSection>
  );
}

function Driver({ g }: { g: GraphicsDetails }) {
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Graphics driver</DialogControlsSectionHeader>
      <Field focusable label="Mesa (RADV)" description={g.mesa ?? "version not found"} />
      <Field focusable label="Anti-Lag"
        description={g.antiLag ? "Built into this driver (VK_AMD_anti_lag): games and Proton builds that support AMD Anti-Lag use it automatically."
          : g.antiLag === false ? "Arrives with Mesa 26.3 in a SteamOS or Bazzite update. Until then: a lower frame limit and 120 Hz cut input lag most."
          : "Unknown driver version."} />
    </DialogControlsSection>
  );
}

export function Graphics() {
  const m = useModule("graphics");
  const g = m?.details as GraphicsDetails | undefined;
  return (
    <DialogBody>
      {m && g && m.supported && (
        <>
          <Tools m={m as ModuleStatus<GraphicsDetails>} />
          <ThisGame g={g} />
          <Sharpness g={g} />
          <Driver g={g} />
        </>
      )}
      <DialogControlsSection>
        <DialogControlsSectionHeader>Already in Steam's Quick Access menu</DialogControlsSectionHeader>
        <Rows rows={STEAM_OWN} />
      </DialogControlsSection>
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
