import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, SliderField, ToggleField } from "@decky/ui";
import { useEffect, useState } from "react";
import { appName } from "../appWatcher";
import { type Curve, CurveEditor } from "../components/CurveEditor";
import { isActive } from "../components/ModuleRow";
import { PowerSourceRows } from "../components/PowerSource";
import { SOURCE_LABEL } from "../powerScope";
import { useDebounced } from "../hooks/useDebounced";
import { confirm } from "../steamRestart";
import { mod, usePluginState } from "../store";
import type { AudioDetails, GameProfile, OperatingModeValues, PerAppPreset, PowerProfile, PowerSource, ProfilesDetails } from "../types";
import { presetLabel } from "./Audio";
import { MODES, pickColor, Swatch } from "./Lighting";

const LIGHT_MODES = MODES.filter((m) => m.data !== "battery");

/** "sound Movie · Warm · light static #00ff00 · vibration 30 %" */
function summary(e: GameProfile | undefined, audioEntry: PerAppPreset | undefined, audioDetails: Partial<AudioDetails>): string {
  const parts: string[] = [];
  if (audioEntry) parts.push(`sound ${presetLabel(audioDetails, audioEntry)}`);
  if (e?.lighting) parts.push(`light ${e.lighting.mode}${e.lighting.color ? ` ${e.lighting.color}` : ""}`);
  if (e?.vibration) parts.push(`vibration ${e.vibration.left} %`);
  if (e?.mode) parts.push(e.mode.mode === "manual" ? `manual ${e.mode.tdp} W` : e.mode.mode);
  if (e?.performance) parts.push(e.performance.profile);
  if (e?.cpuBoost) parts.push(`boost ${e.cpuBoost.boost ? "on" : "off"}`);
  if (e?.fan) parts.push("own fan curve");
  if (e?.mode?.smt === false) parts.push("SMT off");
  if (e?.mode?.epp) parts.push(`EPP ${e.mode.epp.replace("_", " ")}`);
  return parts.join(" · ");
}

function displaySummary(p: PowerProfile): string {
  const d = p.display;
  if (!d) return "";
  return [d.brightness != null ? `brightness ${d.brightness} %` : "", d.refresh ? `${d.refresh} Hz` : "",
    d.fps != null ? (d.fps ? `${d.fps} fps` : "no frame limit") : "", d.vrr != null ? `VRR ${d.vrr ? "on" : "off"}` : ""]
    .filter(Boolean).join(" · ");
}

/** What each power source sets, with a reset; the controls themselves are on the panel and the pages. */
function PowerSources({ d }: { d: ProfilesDetails }) {
  const reset = async (src: PowerSource) => {
    if (!(await confirm("Reset", `Clear the ${SOURCE_LABEL[src].toLowerCase()} settings? Your general settings apply then.`, "Clear"))) return;
    for (const part of Object.keys(d.power?.[src] ?? {})) await mod.action("profiles", "set_power", { source: src, part, values: null });
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Battery and charger</DialogControlsSectionHeader>
      <PowerSourceRows />
      {d.powerSplit && (["battery", "ac"] as PowerSource[]).map((src) => {
        const p = d.power?.[src] ?? {};
        const text = [summary(p, undefined, {}), displaySummary(p)]
          .filter(Boolean).join(" · ");
        return text ? (
          <ButtonItem key={src} layout="inline" label={`${SOURCE_LABEL[src]}${src === d.powerSource ? " (now)" : ""}`} description={text}
            onClick={() => void reset(src)}>
            Clear
          </ButtonItem>
        ) : null;
      })}
    </DialogControlsSection>
  );
}

const BOOST = [
  { data: "default", label: "As set on the Power page" },
  { data: "off", label: "Off (cooler, quieter)" },
  { data: "on", label: "On (faster)" },
];

/** Operating mode (with the manual TDP) while this game runs. */
function GameMode({ entry, set }: { entry: GameProfile; set: (part: string, values: unknown) => void }) {
  const om = usePluginState().state?.modules.operating_mode;
  const d = om?.details;
  const own: OperatingModeValues | undefined = entry.mode;
  const [tdp, setTdp] = useState<number>(own?.tdp ?? d?.tdp ?? 15);
  useEffect(() => setTdp(own?.tdp ?? d?.tdp ?? 15), [own?.tdp, d?.tdp]);
  const sendTdp = useDebounced((v: number) => set("mode", { ...own, mode: "manual", tdp: v }));
  if (!om || !d || !isActive(om)) return null;
  const ti = d.tdpInfo;
  const options = [{ data: "default", label: "As set in the panel" },
    ...(d.modes ?? []).filter((x) => x.available).map((x) => ({ data: x.id, label: x.label }))];
  return (
    <>
      <DropdownItem label="Operating mode" rgOptions={options} selectedOption={own?.mode ?? "default"}
        description="Switches when the game starts and back when it ends, like Armoury Crate's game profiles."
        onChange={(o) => set("mode", o.data === "default" ? null : { mode: o.data, tdp, boost: own?.boost ?? 0, gpuClock: own?.gpuClock ?? 0 })} />
      {own?.mode === "manual" && ti?.backend && (
        <SliderField label="TDP" value={tdp} min={ti.min || 1} max={ti.max || 30} step={1} showValue valueSuffix=" W"
          onChange={(v) => { setTdp(v); sendTdp(v); }} />
      )}
    </>
  );
}

/** Operating mode, CPU boost and fan curve while this game runs. */
function Performance({ appId, entry, set }: { appId: string; entry: GameProfile; set: (part: string, values: unknown) => void }) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const boost = s?.modules.cpu_boost;
  const fan = s?.modules.fan;
  const om = s?.modules.operating_mode;
  // the plain platform profile is only offered where the operating mode is not, or for profiles that have one
  const profiles: string[] = om && isActive(om) && !entry.performance ? [] : prof?.details.performanceProfiles ?? [];
  const perf = entry.performance?.profile ?? "default";
  const boostSel = entry.cpuBoost ? (entry.cpuBoost.boost ? "on" : "off") : "default";
  const curve: Curve | null = entry.fan?.curve ?? fan?.details.curve ?? null;
  const floor = fan?.details.floorFromC ?? 85;
  return (
    <>
      <GameMode entry={entry} set={set} />
      {profiles.length > 0 && (
        <DropdownItem label="Performance profile" rgOptions={[{ data: "default", label: "As set in Steam" },
          ...profiles.map((p) => ({ data: p, label: p }))]} selectedOption={perf}
          description={perf !== "default" && perf !== "performance" ? "Steam's TDP limit only works in the performance profile." : undefined}
          onChange={(o) => set("performance", o.data === "default" ? null : { profile: o.data })} />
      )}
      {boost && isActive(boost) && (
        <DropdownItem label="CPU boost" rgOptions={BOOST} selectedOption={boostSel}
          onChange={(o) => set("cpuBoost", o.data === "default" ? null : { boost: o.data === "on" })} />
      )}
      {fan && isActive(fan) && (
        <>
          <ToggleField label="Own fan curve" checked={!!entry.fan}
            description={entry.fan ? "Pinned while this game runs." : "Starts from the curve that is active now."}
            onChange={(on) => set("fan", on && curve ? { curve } : null)} />
          {entry.fan && curve && (
            <CurveEditor key={appId} curve={curve} applyLabel="Save the curve for this game"
              description={`From ${floor} °C on the curve does not go below the factory curve of the active profile.`}
              onApply={(c) => set("fan", { curve: c })} />
          )}
        </>
      )}
    </>
  );
}

function ThisGame({ appId }: { appId: string }) {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const light = s?.modules.lighting;
  const vib = s?.modules.vibration;
  const entry: GameProfile = prof?.details.apps?.[appId] ?? {};
  const bat = s?.modules.battery?.details;
  const est = bat?.runningApp === appId ? bat?.runningEstimate ?? null : null;
  const name = appName(appId);
  const set = (part: string, values: unknown) => void mod.action("profiles", "set_app", { appId, part, values, name });
  const l = entry.lighting;
  // the game's own value, else the current one: switching a part on starts from what is set now
  const brightNow = l?.brightness ?? light?.details.brightness ?? 60;
  const strengthNow = entry.vibration?.left ?? vib?.details.left ?? 50;
  const [bright, setBright] = useState<number>(brightNow);
  const [strength, setStrength] = useState<number>(strengthNow);
  useEffect(() => setBright(brightNow), [brightNow]);
  useEffect(() => setStrength(strengthNow), [strengthNow]);
  const sendBright = useDebounced((v: number) => set("lighting", { ...l, brightness: v }));
  const sendStrength = useDebounced((v: number) => set("vibration", { left: v, right: v }));
  const baseLight = () => ({ mode: light?.details.mode ?? "static", color: light?.details.color ?? "#ffffff",
    color2: light?.details.color2 ?? "#000000", brightness: light?.details.brightness ?? 60, speed: light?.details.speed ?? "medium" });
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>{`This game: ${name}`}</DialogControlsSectionHeader>
      {light && isActive(light) && (
        <>
          <ToggleField label="Own lighting" checked={!!l} description={!light.enabled ? "Lighting control is off on the Lighting page." : undefined}
            onChange={(on) => set("lighting", on ? baseLight() : null)} />
          {l && (
            <>
              <DropdownItem label="Mode" rgOptions={LIGHT_MODES} selectedOption={l.mode ?? "static"} onChange={(o) => set("lighting", { ...l, mode: o.data })} />
              {["static", "breathing", "cycle", "duality"].includes(l.mode ?? "static") && (
                <ButtonItem layout="inline" label={l.mode === "duality" ? "Left stick" : "Colour"}
                  onClick={() => pickColor("Colour", l.color ?? "#ffffff", (c) => set("lighting", { ...l, color: c }))}>
                  <Swatch color={l.color ?? "#ffffff"} />
                </ButtonItem>
              )}
              {l.mode === "duality" && (
                <ButtonItem layout="inline" label="Right stick"
                  onClick={() => pickColor("Right stick", l.color2 ?? "#000000", (c) => set("lighting", { ...l, color2: c }))}>
                  <Swatch color={l.color2 ?? "#000000"} />
                </ButtonItem>
              )}
              <SliderField label="Brightness" value={bright} min={0} max={100} step={5} showValue valueSuffix=" %"
                onChange={(v) => { setBright(v); sendBright(v); }} />
            </>
          )}
        </>
      )}
      {vib && isActive(vib) && (
        <>
          <ToggleField label="Own vibration strength" checked={!!entry.vibration}
            description={!vib.enabled ? "Lower grip vibration is off on the Controller page." : undefined}
            onChange={(on) => set("vibration", on ? { left: strength, right: strength } : null)} />
          {entry.vibration && (
            <SliderField label="Strength" value={strength} min={0} max={100} step={5} showValue valueSuffix=" %"
              onChange={(v) => { setStrength(v); sendStrength(v); }} />
          )}
        </>
      )}
      <Performance appId={appId} entry={entry} set={set} />
      <ButtonItem layout="below" label="Battery saver"
        description={(est ? `Now: ${est.watts} W${est.leftH != null ? `, about ${est.leftH.toFixed(1)} h left` : ""}. ` : "")
          + "Sets Silent mode, CPU boost off, lights off and vibration at 50 % for this game. "
          + "Frame limit and refresh rate: the Display section of the Quick Access panel, which Steam saves per game."}
        onClick={() => void mod.action("profiles", "battery_saver", { appId, name })}>
        Apply battery saver to this game
      </ButtonItem>
    </DialogControlsSection>
  );
}

export function Profiles() {
  const s = usePluginState().state;
  const prof = s?.modules.profiles;
  const audio = s?.modules.audio;
  if (!prof) return null;
  const appId: string | null = prof.details.runningApp ?? null;
  const apps: Record<string, GameProfile> = prof.details.apps ?? {};
  const audioApps: Record<string, PerAppPreset> = audio?.details.perApp ?? {};
  const remove = async (id: string, label: string) => {
    if (!(await confirm("Remove game settings", `Remove the saved settings for ${label}?`, "Remove"))) return;
    await mod.action("profiles", "remove_app", { appId: id });
    if (audioApps[id]) await mod.action("audio", "set_per_app", { appId: id, entry: null });
  };
  const ids = Array.from(new Set([...Object.keys(apps), ...Object.keys(audioApps)])).filter((id) => id !== appId);
  return (
    <DialogBody>
      <PowerSources d={prof.details as ProfilesDetails} />
      {appId && <ThisGame appId={appId} />}
      {ids.length > 0 && <DialogControlsSection>
        <DialogControlsSectionHeader>Saved games</DialogControlsSectionHeader>
        {ids.map((id) => {
          const audioEntry = audioApps[id];
          const label = apps[id]?.name || audioEntry?.name || appName(id);
          return (
            <ButtonItem key={id} layout="inline" label={label} description={summary(apps[id], audioEntry, audio?.details ?? {})}
              onClick={() => void remove(id, label)}>
              Remove
            </ButtonItem>
          );
        })}
      </DialogControlsSection>}
    </DialogBody>
  );
}
