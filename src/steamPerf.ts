// Steam's own display and performance settings (Quick Access → Performance), for the Command Center panel:
// refresh rate, frame limit, VRR, scaling mode and filter, sharpness, the performance overlay and brightness.
//
// Steam keeps these in a store object (window.SystemPerfStore, or the class with Get() and
// ResetCurrentPerfProfileSettings in its webpack modules) with three messages: msgLimits (what the screen
// allows), msgSettingsPerApp (the settings in force: the running game's when Steam's per-game profile is
// on) and msgSettingsGlobal, plus setters with the names its own UI calls. Writing through those setters
// is what Steam's slider does, so Steam's panel shows the same values and saves them per game the same
// way. The field and setter names are the ones Steam's client uses (as measured on an ROG Ally by the
// qam-rail project); a control only shows when its value and its setter are both there.
//
// Newer Steam builds with gamescope's own refresh management (msgLimits.disable_refresh_rate_management)
// keep the frame limit in two client settings instead: gamescope_app_target_framerate and
// gamescope_disable_framelimit, read and set through settingsStore.GetClientSetting(name) → [value, set].
import { findModuleExport } from "@decky/ui";

type Rec = Record<string, any>;
export interface PerfStore extends Rec {
  msgLimits?: Rec;
  msgSettingsPerApp?: Rec;
  msgSettingsGlobal?: Rec;
}

let cached: PerfStore | null = null;
const hasLimits = (v: any): v is PerfStore => !!v && typeof v === "object" && !!v.msgLimits && typeof v.msgLimits === "object";

/** Tests put a fake store here. */
export let storeOverride: (() => PerfStore | null) | null = null;
export function setStoreOverride(fn: (() => PerfStore | null) | null): void { storeOverride = fn; cached = null; }

export function perfStore(): PerfStore | null {
  if (storeOverride) return storeOverride();
  if (hasLimits(cached)) return cached;
  cached = null;
  try {
    const g: any = (window as any).SystemPerfStore;
    if (hasLimits(g)) cached = g;
    else if (typeof g?.Get === "function" && hasLimits(g.Get())) cached = g.Get();
    if (!cached) {
      const cls: any = findModuleExport((e: any) =>
        typeof e === "function" && typeof e.Get === "function" && typeof e.prototype?.ResetCurrentPerfProfileSettings === "function");
      const inst = cls?.Get?.();
      if (hasLimits(inst)) cached = inst;
    }
  } catch {
    cached = null;
  }
  return cached;
}

// ---- client settings (newer frame limit) --------------------------------------------------
type ClientStore = { GetClientSetting?: (name: string) => [unknown, ((v: unknown) => unknown)?] | undefined };
export let clientOverride: (() => ClientStore | null) | null = null;
export function setClientOverride(fn: (() => ClientStore | null) | null): void { clientOverride = fn; }
function clientStore(): ClientStore | null {
  if (clientOverride) return clientOverride();
  const s = (window as any).settingsStore as ClientStore | undefined;
  return typeof s?.GetClientSetting === "function" ? s : null;
}
function clientGet(name: string): unknown {
  try { return clientStore()?.GetClientSetting?.(name)?.[0]; } catch { return undefined; }
}
function clientSet(name: string, v: unknown): boolean {
  try {
    const set = clientStore()?.GetClientSetting?.(name)?.[1];
    if (typeof set !== "function") return false;
    set(v);
    return true;
  } catch {
    return false;
  }
}

// ---- reading ------------------------------------------------------------------------------
export const SCALER_LABELS: Record<number, string> = { 1: "Auto", 2: "Integer", 3: "Fit", 4: "Fill", 5: "Stretch" };
export const FILTER_LABELS: Record<number, string> = { 1: "Linear", 2: "Pixel (nearest)", 3: "FSR (AMD RSR-style)", 4: "NIS" };
/** Steam's overlay level numbers are not in order of detail: 4 is FPS only, 1 a single bar. */
export const OVERLAY_LEVELS = [
  { value: 0, label: "Off" }, { value: 4, label: "FPS only" }, { value: 1, label: "One line" },
  { value: 2, label: "Medium" }, { value: 3, label: "Full" },
];
const NEW_FPS = [30, 40, 45, 50, 60, 72, 90, 120];

export interface PerfView {
  refresh: { value: number; min: number; max: number } | null;
  fps: { value: number; options: number[]; modern: boolean } | null; // value 0: no limit
  vrr: boolean | null;
  lowLatency: boolean | null;
  scaler: { value: number; options: number[] } | null;
  filter: { value: number; options: number[] } | null;
  sharpness: { kind: "fsr" | "nis"; value: number; min: number; max: number } | null;
  overlay: number | null;
}

const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const ints = (v: unknown): number[] =>
  Array.isArray(v) ? Array.from(new Set(v.filter((x) => isNum(x) && Number.isInteger(x) && x >= 0))) as number[] : [];
const can = (s: PerfStore, fn: string) => typeof s[fn] === "function";

export function readPerf(s: PerfStore | null, external = false): PerfView | null {
  if (!s?.msgLimits) return null;
  const l = s.msgLimits, a = s.msgSettingsPerApp ?? {}, g = s.msgSettingsGlobal ?? {};
  const managedBySteam = l.disable_refresh_rate_management !== true;
  const sfx = external ? "_external" : "";
  const view: PerfView = { refresh: null, fps: null, vrr: null, lowLatency: null, scaler: null, filter: null, sharpness: null, overlay: null };

  const lo = l[external ? "display_external_refresh_manual_hz_min" : "display_refresh_manual_hz_min"];
  const hi = l[external ? "display_external_refresh_manual_hz_max" : "display_refresh_manual_hz_max"];
  const hz = a[external ? "display_external_refresh_manual_hz" : "display_refresh_manual_hz"];
  if (managedBySteam && l.is_manual_display_refresh_rate_available === true && can(s, "SetDisplayRefreshRateManualHz")
    && isNum(lo) && isNum(hi) && hi > lo && hi - lo <= 300 && isNum(hz)) {
    view.refresh = { value: hz, min: lo, max: hi };
  }

  const offered = ints(l[`fps_limit_options${sfx}`]);
  const limit = a[`fps_limit${sfx}`];
  if (managedBySteam && can(s, "SetFPSLimit") && offered.length && isNum(limit)) {
    const enabled = typeof a.is_fps_limit_enabled === "boolean" ? a.is_fps_limit_enabled : true;
    const options = offered.filter((v) => v > 0).sort((x, y) => x - y);
    view.fps = { value: enabled ? limit : 0, options, modern: false };
  } else if (!managedBySteam) {
    const off = clientGet("gamescope_disable_framelimit"), target = clientGet("gamescope_app_target_framerate");
    if (typeof off === "boolean" && isNum(target)) {
      const top = isNum(hi) && hi > 0 ? hi : 120;
      const options = (offered.filter((v) => v > 0).length ? offered.filter((v) => v > 0) : NEW_FPS.filter((v) => v <= top));
      if (target > 0 && !options.includes(target)) options.push(target);
      view.fps = { value: off ? 0 : target, options: options.sort((x, y) => x - y), modern: true };
    }
  }

  if (l.is_vrr_supported === true && typeof a.is_vrr_enabled === "boolean" && can(s, "SetVRREnabled")) view.vrr = a.is_vrr_enabled;
  if (typeof a.is_low_latency_mode_enabled === "boolean" && can(s, "SetLowLatencyModeEnabled")) view.lowLatency = a.is_low_latency_mode_enabled;

  if (l.is_split_scaling_and_filtering_supported !== false) {
    const sc = ints(l.split_scaling_scalers_available).filter((v) => SCALER_LABELS[v]);
    if (sc.length && isNum(a.split_scaling_scaler) && can(s, "SetSplitScalingScaler")) view.scaler = { value: a.split_scaling_scaler, options: sc };
    const fi = ints(l.split_scaling_filters_available).filter((v) => FILTER_LABELS[v]);
    if (fi.length && isNum(a.split_scaling_filter) && can(s, "SetSplitScalingFilter")) view.filter = { value: a.split_scaling_filter, options: fi };
  }
  if (view.filter?.value === 3 && isNum(a.fsr_sharpness) && isNum(l.fsr_sharpness_min) && isNum(l.fsr_sharpness_max) && can(s, "SetFSRSharpness")) {
    view.sharpness = { kind: "fsr", value: a.fsr_sharpness, min: l.fsr_sharpness_min, max: l.fsr_sharpness_max };
  } else if (view.filter?.value === 4 && isNum(a.nis_sharpness) && isNum(l.nis_sharpness_min) && isNum(l.nis_sharpness_max) && can(s, "SetNISSharpness")) {
    view.sharpness = { kind: "nis", value: a.nis_sharpness, min: l.nis_sharpness_min, max: l.nis_sharpness_max };
  }
  if (isNum(g.perf_overlay_level) && can(s, "SetPerfOverlayLevel")) view.overlay = g.perf_overlay_level;
  return view;
}

// ---- writing ------------------------------------------------------------------------------
function call(fn: string, ...args: unknown[]): boolean {
  const s = perfStore();
  if (!s || typeof s[fn] !== "function") return false;
  try {
    s[fn](...args);
    return true;
  } catch {
    return false;
  }
}

export const perfSet = {
  refresh: (hz: number, external = false) => call("SetDisplayRefreshRateManualHz", external, hz),
  fps: (v: number, external = false): boolean => {
    const s = perfStore();
    if (s?.msgLimits?.disable_refresh_rate_management === true) {
      if (v <= 0) return clientSet("gamescope_disable_framelimit", true);
      return clientSet("gamescope_app_target_framerate", v) && clientSet("gamescope_disable_framelimit", false);
    }
    if (s && typeof s.SetFPSLimitEnabled === "function") {
      call("SetFPSLimitEnabled", v > 0);
      return v > 0 ? call("SetFPSLimit", external, v) : true;
    }
    return call("SetFPSLimit", external, Math.max(0, v));
  },
  vrr: (on: boolean) => call("SetVRREnabled", on),
  lowLatency: (on: boolean) => call("SetLowLatencyModeEnabled", on),
  scaler: (v: number) => call("SetSplitScalingScaler", v),
  filter: (v: number) => call("SetSplitScalingFilter", v),
  sharpness: (kind: "fsr" | "nis", v: number) => call(kind === "fsr" ? "SetFSRSharpness" : "SetNISSharpness", v),
  overlay: (v: number) => call("SetPerfOverlayLevel", v),
};

// ---- brightness ---------------------------------------------------------------------------
function display(): any {
  return (globalThis as any).SteamClient?.System?.Display;
}

export function canSetBrightness(): boolean {
  return typeof display()?.SetBrightness === "function";
}

/** pct 0–100, through Steam so its own slider follows. */
export function setBrightness(pct: number): void {
  display()?.SetBrightness?.(Math.max(0, Math.min(100, pct)) / 100);
}

export function onBrightness(cb: (pct: number) => void): () => void {
  try {
    const reg = display()?.RegisterForBrightnessChanges?.((st: { flBrightness: number }) => {
      if (isNum(st?.flBrightness)) cb(Math.round(st.flBrightness * 100));
    });
    return () => { try { reg?.unregister?.(); } catch { /* gone */ } };
  } catch {
    return () => undefined;
  }
}
