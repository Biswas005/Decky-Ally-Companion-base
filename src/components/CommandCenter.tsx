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
import { confirm } from "../steamRestart";
import { mod, usePluginState } from "../store";
import type { DisplayValues, EppValue, LiveValues, OperatingModeDetails, OperatingModeId, OperatingModeValues, ScreenDetails } from "../types";
import { applyDisplay, type Layer, saveDisplay, scopeSuffix, useEditSource, useLayer } from "../powerScope";
import { isActive } from "./ModuleRow";
import { PowerSourceRows } from "./PowerSource";

const row = (node: ReactElement | null | false) => (node ? <PanelSectionRow>{node}</PanelSectionRow> : null);

/** Local slider value that follows the stored one unless the user moved it in the last second. */
export function useSliderValue(stored: number): [number, (v: number) => void] {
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

export const EPP_LABELS: Record<EppValue, string> = {
  default: "Firmware default", performance: "Performance", balance_performance: "Balanced, faster",
  balance_power: "Balanced, longer battery", power: "Power saving",
};

/** CPU threads (SMT) and the energy preference, edited in the same layer as the mode. */
export function CpuRows({ layer, d, wrap }: { layer: Layer<OperatingModeValues>; d: Partial<OperatingModeDetails>;
  wrap: (n: ReactElement) => ReactElement | null }) {
  const v = layer.values;
  const smtCtl = d.smtState === "on" || d.smtState === "off";
  const smtOn = v.smt ?? d.smtState === "on";
  const epps = d.eppOptions ?? [];
  return (
    <>
      {smtCtl && wrap(
        <ToggleField label="All CPU threads (SMT)" checked={smtOn}
          description={smtOn ? "8 cores, 16 threads." : "Off: 8 threads. Cooler, longer battery; some games lose a little."}
          onChange={(on) => void layer.save({ smt: on })} />,
      )}
      {epps.length > 0 && wrap(
        <DropdownItem label="CPU energy preference"
          rgOptions={[{ data: "", label: "Automatic" }, ...epps.map((e) => ({ data: e, label: EPP_LABELS[e] }))]}
          selectedOption={v.epp ?? ""}
          description={v.epp ? undefined : `Now: ${EPP_LABELS[d.eppNow as EppValue] ?? d.eppNow ?? "–"}.`}
          onChange={(o) => void layer.save({ epp: (o.data || null) as EppValue | undefined })} />,
      )}
    </>
  );
}

export function OperatingModeSection() {
  const s = usePluginState().state;
  const m = s?.modules.operating_mode;
  const cpu = s?.modules.cpu_boost;
  const d = m?.details;
  const layer = useLayer("mode", { mode: d?.mode ?? "auto", tdp: d?.tdp, boost: d?.boost, gpuClock: d?.gpuClock,
    smt: d?.smt ?? undefined, epp: d?.epp ?? undefined }, (v) => mod.options("operating_mode", { ...v }));
  const boostLayer = useLayer("cpuBoost", { boost: !cpu?.enabled }, (v) => mod.enable("cpu_boost", !v.boost));
  const cur = layer.values;
  const ti = d?.tdpInfo;
  const gpuInfo = d?.gpu;
  const tdpStored = Math.max(ti?.min || 1, Math.min(ti?.max || 60, cur.tdp ?? 15));
  const [tdp, setTdp] = useSliderValue(tdpStored);
  const [boost, setBoost] = useSliderValue(Math.max(cur.boost || 0, tdpStored));
  const [gpu, setGpu] = useSliderValue(cur.gpuClock || 0);
  const save = (v: Partial<OperatingModeValues>) => void layer.save(v);
  const sendTdp = useDebounced((v: number) => save({ tdp: v, boost: (cur.boost ?? 0) > v ? cur.boost : 0 }));
  const sendBoost = useDebounced((v: number) => save({ boost: v <= (cur.tdp ?? 0) ? 0 : v }));
  const sendGpu = useDebounced((v: number) => save({ gpuClock: v }));
  if (!m || !d || !isActive(m)) return null;
  const modes = (d.modes ?? []).filter((x) => x.available);
  const appId = layer.appId;
  const now = layer.later ? "" : [d.profile ? `Profile ${d.profile}` : null, ti?.now != null ? `${ti.now} W limit` : null,
    ti?.boostNow != null && ti.boostNow !== ti.now ? `${ti.boostNow} W boost` : null].filter(Boolean).join(" · ");
  const err = m.message && m.state === "error" ? m.message : "";
  return (
    <PanelSection title={`Operating mode${scopeSuffix(layer.scope)}`}>
      <PowerSourceRows panel />
      {row(
        <DropdownItem label="Mode" rgOptions={modes.map((x) => ({ data: x.id, label: x.label }))}
          selectedOption={cur.mode} description={[MODE_HELP[cur.mode], now, err].filter(Boolean).join(" ")}
          onChange={(o) => save({ mode: o.data })} />,
      )}
      {appId && row(
        <ToggleField label="Only for this game" checked={layer.game}
          description={layer.game ? `Switches back when ${appName(appId)} ends.` : `Save this mode for ${appName(appId)}.`}
          onChange={(on) => void layer.setGame(on)} />,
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
        <ToggleField label="CPU boost" checked={boostLayer.values.boost}
          description={(boostLayer.values.boost ? "Faster in CPU-heavy games, warmer." : "Off: cooler, quieter, longer battery.")
            + (boostLayer.game && !layer.game ? ` For ${boostLayer.scope.label}.` : "")}
          onChange={(on) => void boostLayer.save({ boost: on })} />,
      )}
      <CpuRows layer={layer} d={d} wrap={row} />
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

function Brightness({ fallback, shown, onSet }: { fallback: number | null | undefined; shown?: number; onSet: (v: number) => void }) {
  const [steam, setSteam] = useState<number | null>(null);
  useEffect(() => onBrightness(setSteam), []);
  const [v, setV] = useSliderValue(shown ?? steam ?? fallback ?? 50);
  const send = useDebounced((x: number) => onSet(x), 80);
  if (!canSetBrightness()) return null;
  return row(
    <SliderField label="Brightness" value={v} min={0} max={100} step={1} showValue valueSuffix=" %"
      onChange={(x) => { setV(x); send(x); }} />,
  );
}

/** Refresh rate for a panel gamescope does not know, and the panel's firmware switch. */
function ScreenRows({ d }: { d: Partial<ScreenDetails> | undefined }) {
  const [busy, setBusy] = useState(false);
  if (!d) return null;
  const range = d.range ? `${d.range[0]}–${d.range[1]} Hz` : "";
  const install = async () => {
    setBusy(true);
    try { await mod.action("screen", "install_refresh_profile"); } finally { setBusy(false); }
  };
  const restart = async () => {
    if (await confirm("Restart", "Restart the handheld now so that gamescope picks up the panel's refresh rates?", "Restart")) {
      (globalThis as any).SteamClient?.System?.RestartPC?.();
    }
  };
  return (
    <>
      {d.needsProfile && !d.profileCurrent && row(
        <ButtonItem layout="below" disabled={busy} onClick={() => void install()}
          description={`This panel runs at ${range}, but gamescope has no profile for it, so Steam shows no refresh rate. Adds one in your home folder.`}>
          Unlock the refresh rate
        </ButtonItem>,
      )}
      {d.restartNeeded && row(
        <ButtonItem layout="below" onClick={() => void restart()}
          description={d.profileInstalled ? `Then refresh rate and frame limits (${range}) show here and in Steam.` : "gamescope goes back to a fixed rate."}>
          Restart to apply
        </ButtonItem>,
      )}
      {d.overdrive != null && row(
        <ToggleField label="Panel overdrive" checked={d.overdrive} description="Faster pixel response, less blur in motion."
          onChange={(on) => void mod.action("screen", "set_overdrive", { on })} />,
      )}
    </>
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
  const prof = s?.modules.profiles?.details;
  const appId: string | null = prof?.runningApp ?? null;
  const external = !!live?.externalDisplay;
  const [p, reread] = usePerf(external);
  const { source, current, split } = useEditSource();
  const stored: DisplayValues | undefined = split ? prof?.power?.[source]?.display : undefined;
  const later = split && source !== current; // editing the other source: show and keep its values, apply nothing
  const shown = {
    refresh: (later ? stored?.refresh : undefined) ?? p?.refresh?.value,
    fps: (later ? stored?.fps : undefined) ?? p?.fps?.value,
    vrr: (later ? stored?.vrr : undefined) ?? p?.vrr,
  };
  const set = (v: DisplayValues) => {
    if (split) saveDisplay(source, stored, v, !later, external);
    else applyDisplay(v, external);
    reread();
  };
  const [hz, setHz] = useSliderValue(shown.refresh ?? 60);
  const [sharp, setSharp] = useSliderValue(p?.sharpness?.value ?? 0);
  const sendHz = useDebounced((v: number) => set({ refresh: v }));
  const sendSharp = useDebounced((v: number) => { if (p?.sharpness) perfSet.sharpness(p.sharpness.kind, v); reread(); });
  const fpsOptions = p?.fps ? [{ data: 0, label: "Off" }, ...p.fps.options.map((v) => ({ data: v, label: `${v} fps` }))] : [];
  const title = split ? `Display · ${source === "ac" ? "on charger" : "on battery"}` : "Display";
  return (
    <PanelSection title={title}>
      <Brightness fallback={live?.backlightPct} shown={later ? stored?.brightness : undefined}
        onSet={(v) => (split ? saveDisplay(source, stored, { brightness: v }, !later) : setBrightness(v))} />
      {appId && !later && <Resolution appId={appId} />}
      {p?.refresh && row(
        <SliderField label="Refresh rate" value={hz} min={p.refresh.min} max={p.refresh.max} step={1} showValue valueSuffix=" Hz"
          onChange={(v) => { setHz(v); sendHz(v); }} />,
      )}
      {p?.fps && row(
        <DropdownItem label="Frame limit" rgOptions={fpsOptions}
          selectedOption={fpsOptions.some((o) => o.data === shown.fps) ? shown.fps : 0}
          description={p.fps.modern ? "Gamescope picks the refresh rate to match." : undefined}
          onChange={(o) => set({ fps: o.data })} />,
      )}
      {shown.vrr != null && row(
        <ToggleField label="Variable refresh rate (FreeSync)" checked={shown.vrr} onChange={(on) => set({ vrr: on })} />,
      )}
      {!later && <ScreenRows d={s?.modules.screen?.details} />}
      {!later && p?.lowLatency != null && row(
        <ToggleField label="Low latency mode" checked={p.lowLatency} onChange={(on) => { perfSet.lowLatency(on); reread(); }} />,
      )}
      {!later && p?.scaler && row(
        <DropdownItem label="Scaling mode" rgOptions={p.scaler.options.map((v) => ({ data: v, label: SCALER_LABELS[v] }))}
          selectedOption={p.scaler.value} onChange={(o) => { perfSet.scaler(o.data); reread(); }} />,
      )}
      {!later && p?.filter && row(
        <DropdownItem label="Scaling filter" rgOptions={p.filter.options.map((v) => ({ data: v, label: FILTER_LABELS[v] }))}
          selectedOption={p.filter.value} onChange={(o) => { perfSet.filter(o.data); reread(); }} />,
      )}
      {!later && p?.sharpness && row(
        <SliderField label={`${p.sharpness.kind.toUpperCase()} sharpness`} value={sharp} min={p.sharpness.min} max={p.sharpness.max} step={1}
          showValue onChange={(v) => { setSharp(v); sendSharp(v); }} />,
      )}
      {!later && p?.overlay != null && row(
        <DropdownItem label="Performance overlay" rgOptions={OVERLAY_LEVELS.map((o) => ({ data: o.value, label: o.label }))}
          selectedOption={OVERLAY_LEVELS.some((o) => o.value === p.overlay) ? p.overlay : 0}
          onChange={(o) => { perfSet.overlay(o.data); reread(); }} />,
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
