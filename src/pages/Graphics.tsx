import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { useDebounced } from "../hooks/useDebounced";
import { colorOptions, frameGenState, MULTIPLIERS, vkbasaltState, withFrameGen, withVkbasalt } from "../gameFx";
import {
  compatTools, FSR4_VAR, fsr4Tools, hasVar, isFsr4Tool, readCompatTool, readLaunchOptions, readResolution, RESOLUTIONS,
  setCompatTool, setResolution, withoutVars, withVars, writeLaunchOptions,
} from "../launchOptions";
import { confirm, restartSteam } from "../steamRestart";
import { mod, useModule, usePluginState } from "../store";
import type { GraphicsDetails, ModuleStatus } from "../types";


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

function geFound(ge: NonNullable<GraphicsDetails["tools"]["geproton"]>): string {
  const tools = ge.tools ?? ge.versions.map((v) => ({ display: v, ours: true }));
  if (!tools.length) return "Not found.";
  const names = tools.slice(0, 4).map((t) => t.display).join(", ");
  return `Found: ${names}${tools.length > 4 ? ` and ${tools.length - 4} more` : ""}.`;
}

function Tools({ m }: { m: ModuleStatus<GraphicsDetails> }) {
  const g = m.details as GraphicsDetails;
  const t = g.tools ?? {};
  const ge = t.geproton, lsfg = t.lsfg, vkb = t.vkbasalt;
  const ls = lsfg?.lossless;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Tools · installed in your home folder only</DialogControlsSectionHeader>
      {t.error && <Field focusable label="Tool status not available" description={t.error} />}
      {m.message && m.state === "error" && <Field focusable label="Last install failed" description={m.message} />}
      {ge && (
        <ToolRow g={g} tool="geproton" label="GE-Proton" installed={false}
          detail={geFound(ge)}
          description={ge.installed ? "Install adds the newest GE-Proton next to these. Restart Steam after installing so games can use it."
            : "Needed for the FSR 4 upgrade (proton-cachyos or Proton-EM work too). Restart Steam after installing."
              + (ge.searched?.length ? ` Looked in ${ge.searched.join(", ")}.` : "")} />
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
      {vkb && !vkb.system && (
        <ToolRow g={g} tool="vkbasalt" label="vkBasalt (sharpening)" installed={vkb.installed}
          detail={vkb.installed ? `Version ${vkb.version}.` : "Not installed."}
          description="Contrast adaptive sharpening, like Radeon Image Sharpening, for games set below." />
      )}
      <ButtonItem layout="below" description="Steam only sees newly installed GE-Proton versions after a restart."
        onClick={() => void restartSteam()}>
        Restart Steam
      </ButtonItem>
    </DialogControlsSection>
  );
}

// ------------------------------------------------------------------ per game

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
  if (!appId) return null; // games show up here once they ran
  const opts = readLaunchOptions(appId);
  const tool = readCompatTool(appId) ?? "";
  const geTools = fsr4Tools(tools);
  const onGe = isFsr4Tool(tool);
  const refresh = () => setTimeout(() => setTick((n) => n + 1), 400);
  const apply = (fn: () => void) => {
    try { fn(); setError(""); } catch (e) { setError(String(e)); }
    refresh();
  };
  const setOpts = (next: string) => apply(() => writeLaunchOptions(appId, next));
  const t = g.tools ?? {};
  const lsfgReady = !!t.lsfg?.installed && !!t.lsfg?.lossless?.branchOk;
  const vkbReady = !!t.vkbasalt?.installed;
  const { mult, perf } = frameGenState(opts);
  const confs = g.vkbasaltConfs ?? { "": { cas: g.vkbasaltConf } };
  const vkb = opts ? vkbasaltState(opts, confs) : { sharpen: false, mode: "" };
  const sharpOn = vkb.sharpen;
  const setVkb = (sharpen: boolean, mode: string) => {
    if (opts != null) setOpts(withVkbasalt(opts, confs, sharpen, mode));
  };
  const fsr4 = opts ? hasVar(opts, FSR4_VAR) : false;
  const frameGen = (n: number, perfMode: boolean) => {
    if (opts != null) setOpts(withFrameGen(opts, n, perfMode));
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Per game</DialogControlsSectionHeader>
      <DropdownItem label="Game" rgOptions={ids.map((id) => ({ data: id, label: `${appName(id)}${id === running ? " (running)" : ""}` }))}
        selectedOption={appId} onChange={(o) => setPicked(o.data)}
        description={opts == null ? "Open this game's page in the library once so Steam loads its settings, then come back."
          : appId === running ? "Changes apply on the game's next start: quit and start it again." : "Changes apply on the game's next start."} />
      {error && <Field focusable label="Steam refused the change" description={error} />}

      <ToggleField label="Use GE-Proton" checked={onGe} disabled={!geTools.length && !onGe}
        description={geTools.length ? `Compatibility tool: ${onGe ? tool : tool || "Steam's default"}. Needed for FSR 4.`
          : t.geproton?.installed ? "GE-Proton is installed, but Steam has not listed it yet: press Restart Steam above."
          : "Install GE-Proton above first."}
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
        onChange={(v) => setVkb(v, vkb.mode)} />

      <DropdownItem label="Colour mode (GameVisual-style)" rgOptions={colorOptions(g.colorModes)} selectedOption={vkb.mode}
        disabled={opts == null || (!vkbReady && !vkb.mode)}
        description={vkbReady ? "A colour look for this game only, through vkBasalt like the sharpening. Vulkan and Proton games; the Home key toggles it in game."
          : "Install vkBasalt above first."}
        onChange={(o) => setVkb(sharpOn, o.data)} />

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
        </>
      )}
    </DialogBody>
  );
}
