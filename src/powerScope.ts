// Separate settings for battery and charger. With "powerSplit" on, the profiles module keeps one set of
// parts per power source (mode, CPU boost, lighting, vibration, display) and applies the current source's
// set; a running game's own profile is laid over it. The controls on the panel and the pages edit one
// layer at a time, picked here: the running game's profile when it has that part, otherwise the power
// source being edited (the current one unless the user picked the other), otherwise the module's own
// setting. The display part holds Steam's settings, so this side applies it when the source changes.
import { addEventListener, removeEventListener } from "@decky/api";
import { useEffect, useState } from "react";
import { appName } from "./appWatcher";
import { onBrightness, perfSet, perfStore, setBrightness } from "./steamPerf";
import { mod, store, usePluginState } from "./store";
import type { DisplayValues, PowerProfile, PowerSource, ProfilesDetails } from "./types";

export const SOURCE_LABEL: Record<PowerSource, string> = { ac: "Charger", battery: "Battery" };
const SOURCE_PHRASE: Record<PowerSource, string> = { ac: "on charger", battery: "on battery" };

// ---- which source the controls edit ---------------------------------------------------------
let chosen: PowerSource | null = null; // null: the current one
const subs = new Set<() => void>();
export function chooseSource(src: PowerSource | null): void {
  chosen = src;
  subs.forEach((f) => f());
}

export function useEditSource(): { source: PowerSource; current: PowerSource; split: boolean } {
  const prof = usePluginState().state?.modules.profiles?.details as ProfilesDetails | undefined;
  const [, setTick] = useState(0);
  useEffect(() => {
    const f = () => setTick((n) => n + 1);
    subs.add(f);
    return () => void subs.delete(f);
  }, []);
  const current: PowerSource = prof?.powerSource ?? "ac";
  return { source: chosen ?? current, current, split: !!prof?.powerSplit };
}

// ---- one part, edited in the right layer -----------------------------------------------------
type Part = Exclude<keyof PowerProfile, "display" | "fan" | "performance">;
export type Scope = { kind: "game"; label: string } | { kind: "source"; source: PowerSource; label: string } | { kind: "global"; label: "" };

export interface Layer<T> {
  values: T;
  scope: Scope;
  /** the game's own part exists */
  game: boolean;
  appId: string | null;
  save: (v: Partial<T>) => Promise<unknown>;
  /** Only for this game: copy the values into the game's profile (on) or drop them (off). */
  setGame: (on: boolean) => Promise<unknown>;
  /** The source being edited is not the current one: the values apply when it becomes current. */
  later: boolean;
}

export function useLayer<P extends Part>(part: P, global: NonNullable<PowerProfile[P]>,
  saveGlobal: (v: NonNullable<PowerProfile[P]>) => Promise<unknown>): Layer<NonNullable<PowerProfile[P]>> {
  type T = NonNullable<PowerProfile[P]>;
  const prof = usePluginState().state?.modules.profiles?.details as ProfilesDetails | undefined;
  const { source, current, split } = useEditSource();
  const appId = prof?.runningApp ?? null;
  const game = (appId ? prof?.apps?.[appId]?.[part] : undefined) as Partial<T> | undefined;
  const power = (split ? prof?.power?.[source]?.[part] : undefined) as Partial<T> | undefined;
  const values = { ...global, ...(power ?? {}), ...(game ?? {}) } as T;
  const scope: Scope = game && appId ? { kind: "game", label: appName(appId) }
    : split ? { kind: "source", source, label: SOURCE_PHRASE[source] } : { kind: "global", label: "" };
  const save = (v: Partial<T>) => {
    const next = { ...values, ...v } as T;
    if (game && appId) return mod.action("profiles", "set_app", { appId, part, values: next, name: appName(appId) });
    if (split) return mod.action("profiles", "set_power", { source, part, values: next });
    return saveGlobal(next);
  };
  const setGame = (on: boolean) => (appId
    ? mod.action("profiles", "set_app", { appId, part, values: on ? values : null, name: appName(appId) })
    : Promise.resolve());
  return { values, scope, game: !!game, appId, save, setGame, later: split && !game && source !== current };
}

/** " · on battery", " · Elden Ring" or "": for a section title. */
export function scopeSuffix(scope: Scope): string {
  return scope.label ? ` · ${scope.label}` : "";
}

// ---- the display part: Steam's settings ------------------------------------------------------
export function applyDisplay(d: DisplayValues | null | undefined, external = false): void {
  if (!d) return;
  try {
    if (d.brightness != null) setBrightness(d.brightness);
    if (!perfStore()) return;
    if (d.refresh != null) perfSet.refresh(d.refresh, external);
    if (d.fps != null) perfSet.fps(d.fps, external);
    if (d.vrr != null) perfSet.vrr(d.vrr);
  } catch {
    /* Steam's store changed: the next change tries again */
  }
}

/** Saves one display value for the source being edited; applies it now when that source is the current one. */
export function saveDisplay(source: PowerSource, stored: DisplayValues | undefined, v: DisplayValues, applyNow: boolean,
  external = false): void {
  void mod.action("profiles", "set_power", { source, part: "display", values: { ...(stored ?? {}), ...v } });
  if (applyNow) applyDisplay(v, external);
}

let applied = false;
let brightTimer: number | null = null;
const clearBright = () => {
  if (brightTimer != null) window.clearTimeout(brightTimer);
  brightTimer = null;
};
const onPowerDisplay = (ev: { source: PowerSource; display: DisplayValues | null }) => {
  clearBright(); // a pending brightness belongs to the source before
  applyDisplay(ev?.display);
  void store.refresh();
};

/** Brightness changed in Steam (its slider, the keys): keep it for the current source. */
const onSteamBrightness = (pct: number) => {
  const prof = store.get()?.modules.profiles?.details as ProfilesDetails | undefined;
  if (!prof?.powerSplit) return;
  const source = prof.powerSource;
  clearBright();
  brightTimer = window.setTimeout(() => {
    brightTimer = null;
    const p = store.get()?.modules.profiles?.details as ProfilesDetails | undefined;
    if (!p?.powerSplit || p.powerSource !== source) return;
    const stored = p.power?.[source]?.display;
    if (stored?.brightness === pct) return;
    void mod.action("profiles", "set_power", { source, part: "display", values: { ...(stored ?? {}), brightness: pct } });
  }, 1500);
};

/** Listens for source changes; applies the current source's display values once at start. */
export function startPowerScope(): () => void {
  addEventListener("power_display", onPowerDisplay);
  const offBright = onBrightness(onSteamBrightness);
  applied = false;
  const unsub = store.subscribe(() => {
    if (applied) return;
    const prof = store.get()?.modules.profiles?.details as ProfilesDetails | undefined;
    if (!prof) return;
    applied = true;
    if (prof.powerSplit) applyDisplay(prof.power?.[prof.powerSource]?.display);
  });
  return () => {
    unsub();
    offBright();
    clearBright();
    removeEventListener("power_display", onPowerDisplay);
    chooseSource(null);
  };
}
