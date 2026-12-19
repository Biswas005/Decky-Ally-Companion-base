// The Quick Access panel as Armoury Crate's Command Center: operating mode with manual TDP, the display
// (brightness, resolution, refresh rate, frame limit, VRR, scaling, overlay), the running game's
// effects, a live monitor and the quick switches. Display values are Steam's own settings (steamPerf.ts),
// so Steam's Performance tab shows the same and saves them per game the same way.
import { ButtonItem, DropdownItem, Field, PanelSection, PanelSectionRow, SliderField, ToggleField } from "@decky/ui";
import { type ReactElement, useEffect, useRef, useState } from "react";
import { appName } from "../appWatcher";
import { colorOptions, frameGenState, MULTIPLIERS, vkbasaltState, withFrameGen, withVkbasalt } from "../gameFx";
import { useDebounced } from "../hooks/useDebounced";
import { batteryPower } from "../hooks/useLive";
import { readLaunchOptions, readResolution, RESOLUTIONS, setResolution, writeLaunchOptions } from "../launchOptions";
import { openPage } from "../navigation";
import {
  canSetBrightness, FILTER_LABELS, onBrightness, OVERLAY_LEVELS, perfSet, perfStore, type PerfView, readPerf, SCALER_LABELS,
  setBrightness,
} from "../steamPerf";
import { mod, usePluginState } from "../store";
import type { LiveValues, OperatingModeId, OperatingModeValues } from "../types";
import { isActive } from "./ModuleRow";

const row = (node: ReactElement | null | false) => (node ? <PanelSectionRow>{node}</PanelSectionRow> : null);

/** Local slider value that follows the stored one unless the user moved it in the last second. */
function useSliderValue(stored: number): [number, (v: number) => void] {
  const [v, setV] = useState(stored);
  const touched = useRef(0);
  useEffect(() => {
    if (Date.now() - touched.current > 1000) setV(stored);
  }, [stored]);
  return [v, (x: number) => { touched.current = Date.now(); setV(x); }];
}

// ------------------------------------------------------------------ operating mode
const MODE_HELP: Record<OperatingModeId, string> = {
  auto: "No changes: Steam's own TDP and the firmware's default apply.",
  silent: "Quietest, longest battery: the firmware's quiet profile and its power limits.",
  performance: "Balanced: the firmware's balanced profile.",
  turbo: "Most power and fan: the firmware's performance profile.",
  manual: "Your own power limit (TDP), boost and GPU clock, kept applied. Overrides Steam's TDP slider.",
};

export function OperatingModeSection() {
  const s = usePluginState().state;
  const m = s?.modules.operating_mode;
  const prof = s?.modules.profiles;
  const cpu = s?.modules.cpu_boost;
  const appId: string | null = prof?.details.runningApp ?? null;
  const own: OperatingModeValues | undefined = appId ? prof?.details.apps?.[appId]?.mode : undefined;
  const d = m?.details;
  const cur: OperatingModeValues = own ?? { mode: d?.mode ?? "auto", tdp: d?.tdp, boost: d?.boost, gpuClock: d?.gpuClock };
  const ti = d?.tdpInfo;
  const gpuInfo = d?.gpu;
  const tdpStored = Math.max(ti?.min || 1, Math.min(ti?.max || 60, cur.tdp ?? 15));
  const [tdp, setTdp] = useSliderValue(tdpStored);
  const [boost, setBoost] = useSliderValue(Math.max(cur.boost || 0, tdpStored));
  const [gpu, setGpu] = useSliderValue(cur.gpuClock || 0);
  const save = (v: Partial<OperatingModeValues>) => {
    const next = { ...cur, ...v };
    if (own && appId) return void mod.action("profiles", "set_app", { appId, part: "mode", values: next, name: appName(appId) });
    return void mod.options("operating_mode", next);
  };
  const sendTdp = useDebounced((v: number) => save({ tdp: v, boost: (cur.boost ?? 0) > v ? cur.boost : 0 }));
  const sendBoost = useDebounced((v: number) => save({ boost: v <= (cur.tdp ?? 0) ? 0 : v }));
  const sendGpu = useDebounced((v: number) => save({ gpuClock: v }));
  if (!m || !d || !isActive(m)) return null;
  const modes = (d.modes ?? []).filter((x) => x.available);
  const boostOn = cpu?.details.boost !== "0";
  const now = [d.profile ? `profile ${d.profile}` : null, ti?.now != null ? `${ti.now} W limit` : null,
    ti?.boostNow != null && ti.boostNow !== ti.now ? `${ti.boostNow} W boost` : null].filter(Boolean).join(" · ");
  return (
    <PanelSection title="Operating mode">
      {row(
        <DropdownItem label={own ? `Mode: ${appName(appId)}` : "Mode"} rgOptions={modes.map((x) => ({ data: x.id, label: x.label }))}
          selectedOption={cur.mode} description={MODE_HELP[cur.mode]} onChange={(o) => save({ mode: o.data })} />,
      )}
      {appId && row(
        <ToggleField label="Only for this game" checked={!!own}
          description={own ? `Switches back when ${appName(appId)} ends.` : `Save this mode for ${appName(appId)}.`}
          onChange={(on) => void mod.action("profiles", "set_app", { appId, part: "mode", values: on ? cur : null, name: appName(appId) })} />,
      )}
      {cur.mode === "manual" && ti?.backend && (
        <>
          {row(
            <SliderField label="TDP (sustained power)" value={tdp} min={ti.min || 1} max={ti.max || 30} step={1} showValue valueSuffix=" W"
              onChange={(v) => { setTdp(v); sendTdp(v); }} />,
          )}
          {ti.backend !== "steamos-manager" && (ti.boostMax || 0) > (ti.min || 0) && row(
            <SliderField label="Boost (short bursts)" value={Math.max(boost, tdp)} min={ti.min || 1} max={ti.boostMax} step={1} showValue
              valueSuffix=" W" description={boost <= tdp ? "Same as the TDP." : undefined}
              onChange={(v) => { setBoost(v); sendBoost(v); }} />,
          )}
          {gpuInfo?.backend && row(
            <ToggleField label="Fixed GPU clock" checked={!!cur.gpuClock}
              description={cur.gpuClock ? undefined : "Off: the driver picks the clock."}
              onChange={(on) => save({ gpuClock: on ? (gpu || Math.round((gpuInfo.min + gpuInfo.max) / 100) * 50) : 0 })} />,
          )}
          {gpuInfo?.backend && !!cur.gpuClock && row(
            <SliderField label="GPU clock" value={gpu || gpuInfo.min} min={gpuInfo.min} max={gpuInfo.max} step={50} showValue valueSuffix=" MHz"
              onChange={(v) => { setGpu(v); sendGpu(v); }} />,
          )}
        </>
      )}
      {cpu && isActive(cpu) && row(
        <ToggleField label="CPU boost" checked={boostOn}
          description={(boostOn ? "Faster in CPU-heavy games, warmer." : "Off: cooler, quieter, longer battery.")
            + (cpu.details.override != null ? " A game profile decides while the game runs." : "")}
          onChange={(on) => void mod.enable("cpu_boost", !on)} />,
      )}
      {now && row(<Field label="Now" focusable description={now + (m.message && m.state === "error" ? ` · ${m.message}` : "")} />)}
    </PanelSection>
  );
}

// ------------------------------------------------------------------ display
function usePerf(external: boolean): [PerfView | null, () => void] {
  const [v, setV] = useState<PerfView | null>(() => readPerf(perfStore(), external));
  const last = useRef("");
  useEffect(() => {
    const read = () => {
      const next = readPerf(perfStore(), external);
      const key = JSON.stringify(next);
      if (key !== last.current) {
        last.current = key;
        setV(next);
      }
    };
    read();
    const id = window.setInterval(read, 1000);
    return () => window.clearInterval(id);
  }, [external]);
  return [v, () => window.setTimeout(() => setV(readPerf(perfStore(), external)), 300)];
}

function Brightness({ fallback }: { fallback: number | null | undefined }) {
  const [steam, setSteam] = useState<number | null>(null);
  useEffect(() => onBrightness(setSteam), []);
  const [v, setV] = useSliderValue(steam ?? fallback ?? 50);
  const send = useDebounced((x: number) => setBrightness(x), 80);
  if (!canSetBrightness()) return null;
  return row(
    <SliderField label="Brightness" value={v} min={0} max={100} step={1} showValue valueSuffix=" %"
      onChange={(x) => { setV(x); send(x); }} />,
  );
}

function Resolution({ appId }: { appId: string }) {
  const [res, setRes] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => { void readResolution(appId).then(setRes); }, [appId, tick]);
  const sel = res && RESOLUTIONS.some((r) => r.data === res) ? res : "Default";
  return row(
    <DropdownItem label="Resolution" rgOptions={RESOLUTIONS} selectedOption={sel}
      description={`For ${appName(appId)}, from its next start. Below 1080p pairs well with the FSR filter; above is VSR-style.`}
      onChange={(o) => {
        try { setResolution(appId, o.data); } catch { /* Steam refused: the value below stays */ }
        window.setTimeout(() => setTick((n) => n + 1), 400);
      }} />,
  );
}

export function DisplaySection({ live }: { live: LiveValues | null }) {
  const s = usePluginState().state;
  const appId: string | null = s?.modules.profiles?.details.runningApp ?? null;
  const external = !!live?.externalDisplay;
  const [p, reread] = usePerf(external);
  const [hz, setHz] = useSliderValue(p?.refresh?.value ?? 60);
  const [sharp, setSharp] = useSliderValue(p?.sharpness?.value ?? 0);
  const sendHz = useDebounced((v: number) => { perfSet.refresh(v, external); reread(); });
  const sendSharp = useDebounced((v: number) => { if (p?.sharpness) perfSet.sharpness(p.sharpness.kind, v); reread(); });
  const fpsOptions = p?.fps ? [{ data: 0, label: "Off" }, ...p.fps.options.map((v) => ({ data: v, label: `${v} fps` }))] : [];
  return (
    <PanelSection title="Display">
      <Brightness fallback={live?.backlightPct} />
      {appId && <Resolution appId={appId} />}
      {p?.refresh && row(
        <SliderField label="Refresh rate" value={hz} min={p.refresh.min} max={p.refresh.max} step={1} showValue valueSuffix=" Hz"
          onChange={(v) => { setHz(v); sendHz(v); }} />,
      )}
      {p?.fps && row(
        <DropdownItem label="Frame limit" rgOptions={fpsOptions}
          selectedOption={fpsOptions.some((o) => o.data === p.fps!.value) ? p.fps.value : 0}
          description={p.fps.modern ? "Gamescope picks the refresh rate to match." : undefined}
          onChange={(o) => { perfSet.fps(o.data, external); reread(); }} />,
      )}
      {p?.vrr != null && row(
        <ToggleField label="Variable refresh rate (FreeSync)" checked={p.vrr} onChange={(on) => { perfSet.vrr(on); reread(); }} />,
      )}
      {p?.lowLatency != null && row(
        <ToggleField label="Low latency mode" checked={p.lowLatency} onChange={(on) => { perfSet.lowLatency(on); reread(); }} />,
      )}
      {p?.scaler && row(
        <DropdownItem label="Scaling mode" rgOptions={p.scaler.options.map((v) => ({ data: v, label: SCALER_LABELS[v] }))}
          selectedOption={p.scaler.value} onChange={(o) => { perfSet.scaler(o.data); reread(); }} />,
      )}
      {p?.filter && row(
        <DropdownItem label="Scaling filter" rgOptions={p.filter.options.map((v) => ({ data: v, label: FILTER_LABELS[v] }))}
          selectedOption={p.filter.value} onChange={(o) => { perfSet.filter(o.data); reread(); }} />,
      )}
      {p?.sharpness && row(
        <SliderField label={`${p.sharpness.kind.toUpperCase()} sharpness`} value={sharp} min={p.sharpness.min} max={p.sharpness.max} step={1}
          showValue onChange={(v) => { setSharp(v); sendSharp(v); }} />,
      )}
      {p?.overlay != null && row(
        <DropdownItem label="Performance overlay" rgOptions={OVERLAY_LEVELS.map((o) => ({ data: o.value, label: o.label }))}
          selectedOption={OVERLAY_LEVELS.some((o) => o.value === p.overlay) ? p.overlay : 0}
          onChange={(o) => { perfSet.overlay(o.data); reread(); }} />,
      )}
      {!p && row(
        <Field focusable label="Steam's display settings not found"
          description="This Steam version does not expose them here; use Quick Access → Performance." />,
      )}
    </PanelSection>
  );
}

// ------------------------------------------------------------------ the running game's effects
export function GameEffectsSection() {
  const s = usePluginState().state;
  const appId: string | null = s?.modules.profiles?.details.runningApp ?? null;
  const g = s?.modules.graphics?.details;
  const [tick, setTick] = useState(0);
  if (!appId || !g) return null;
  void tick;
  const opts = readLaunchOptions(appId);
  const t = g.tools ?? {};
  const vkbReady = !!t.vkbasalt?.installed;
  const lsfgReady = !!t.lsfg?.installed && !!t.lsfg?.lossless?.branchOk;
  if (opts == null || (!vkbReady && !lsfgReady)) return null;
  const confs = g.vkbasaltConfs ?? { "": { cas: g.vkbasaltConf ?? "" } };
  const vkb = vkbasaltState(opts, confs);
  const fg = frameGenState(opts);
  const write = (next: string) => {
    try { writeLaunchOptions(appId, next); } catch { /* Steam refused */ }
    window.setTimeout(() => setTick((n) => n + 1), 400);
  };
  return (
    <PanelSection title={`${appName(appId)}: effects`}>
      {lsfgReady && row(
        <DropdownItem label="Frame generation (AFMF-style)" rgOptions={MULTIPLIERS} selectedOption={fg.mult}
          description="lsfg-vk, from the game's next start." onChange={(o) => write(withFrameGen(opts, o.data, fg.perf))} />,
      )}
      {vkbReady && row(
        <ToggleField label="Sharpening (RIS-style)" checked={vkb.sharpen} description="vkBasalt CAS, from the game's next start."
          onChange={(on) => write(withVkbasalt(opts, confs, on, vkb.mode))} />,
      )}
      {vkbReady && row(
        <DropdownItem label="Colour mode (GameVisual)" rgOptions={colorOptions(g.colorModes)} selectedOption={vkb.mode}
          onChange={(o) => write(withVkbasalt(opts, confs, vkb.sharpen, o.data))} />,
      )}
    </PanelSection>
  );
}

// ------------------------------------------------------------------ live monitor
const n = (v: number | null | undefined, unit: string) => (v == null ? null : `${v}${unit}`);

export function MonitorSection({ live }: { live: LiveValues | null }) {
  if (!live) return null;
  const c = live.cpu, g = live.gpu, b = live.battery;
  const power = batteryPower(b);
  const limit = g.capW ?? live.pptW?.[0] ?? null;
  const lines = [
    ["CPU", [n(c.busyPct, " %"), n(c.avgMHz, " MHz"), n(c.tempC, " °C")]],
    ["GPU", [n(g.busyPct, " %"), n(g.clockMHz, " MHz"), n(g.tempC, " °C")]],
    ["Power", [n(g.apuW, " W APU"), limit != null ? `limit ${limit} W` : null]],
    ["Battery", [n(b.capacity, " %"), b.status, power.value && power.label !== "Power" ? `${power.label.toLowerCase()} ${power.value}` : null]],
    ["Fans", [live.fansRpm.length ? `${live.fansRpm.map((r) => r ?? "–").join(" / ")} rpm` : null]],
  ] as const;
  return (
    <PanelSection title="Real-time monitor">
      {row(
        <Field focusable label="Live" bottomSeparator="none"
          description={<div>{lines.map(([label, parts]) => {
            const text = parts.filter(Boolean).join(" · ");
            return text ? <div key={label}>{`${label}: ${text}`}</div> : null;
          })}</div>} />,
      )}
    </PanelSection>
  );
}

// ------------------------------------------------------------------ quick switches
export function QuickSection() {
  const s = usePluginState().state;
  const q = s?.modules.quick;
  const travel = s?.modules.travel;
  const bat = s?.modules.battery;
  const bb = s?.modules.back_buttons;
  const light = s?.modules.lighting;
  const qd = q?.details;
  const limitOn = bat?.details.chargeLimit != null && bat.details.chargeLimit < 100;
  return (
    <PanelSection title="Quick settings">
      {q && qd && (qd.wifi != null || qd.bluetooth != null) && row(
        <ToggleField label="Airplane mode" checked={!!qd.airplane} onChange={(on) => void mod.action("quick", "airplane", { on })} />,
      )}
      {q && qd?.wifi != null && row(
        <ToggleField label="Wi-Fi" checked={qd.wifi} onChange={(on) => void mod.action("quick", "radio", { kind: "wlan", on })} />,
      )}
      {q && qd?.bluetooth != null && row(
        <ToggleField label="Bluetooth" checked={qd.bluetooth} onChange={(on) => void mod.action("quick", "radio", { kind: "bluetooth", on })} />,
      )}
      {q && qd?.micMuted != null && row(
        <ToggleField label="Microphone muted" checked={qd.micMuted} onChange={(on) => void mod.action("quick", "mic_mute", { muted: on })} />,
      )}
      {light && isActive(light) && row(
        <ToggleField label="Lighting" checked={light.enabled && light.details.mode !== "off"}
          onChange={(on) => void (async () => {
            if (!on) return void mod.options("lighting", { mode: "off" });
            if (!light.enabled) await mod.enable("lighting", true);
            if (light.details.mode === "off") await mod.options("lighting", { mode: "static" });
          })()} />,
      )}
      {travel && isActive(travel) && row(
        <ToggleField label="Travel mode" checked={travel.enabled} description={travel.enabled ? "Buttons don't wake it, lights off." : undefined}
          onChange={(on) => void mod.enable("travel", on)} />,
      )}
      {bat && isActive(bat) && bat.details.chargeLimitSupported && row(
        <ToggleField label="Battery care (80 % limit)" checked={limitOn}
          onChange={(on) => void mod.action("battery", "set_charge_limit", { level: on ? 80 : null })} />,
      )}
      {bb && isActive(bb) && row(
        <ToggleField label="Armoury Crate button opens this panel" checked={!!bb.details.opensPlugin}
          description="Short press: this panel. Long press: the settings page."
          onChange={(on) => void (async () => {
            await mod.options("back_buttons", on ? { acShort: "panel", acLong: "page" } : { acShort: "default", acLong: "default" });
            if (on && !bb.enabled) await mod.enable("back_buttons", true);
          })()} />,
      )}
      {row(<ButtonItem layout="below" onClick={() => openPage("power")}>Fan curve, battery and more</ButtonItem>)}
    </PanelSection>
  );
}
