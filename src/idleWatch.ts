// "Turn the lights off after": watches controller input through Steam and tells the lighting module when
// nothing was pressed or moved for the chosen time, and again on the next input. Steam reports every
// controller packet, gyro included, so only buttons, sticks and triggers count as input. The watch only
// runs while the lighting has a timeout set (its own, the power source's or the game's).
import { mod, store } from "./store";
import type { LightingDetails } from "./types";

const STICK_STEP = 2500; // of ±32767: more than stick noise
const TRIGGER_STEP = 1500;
const TICK_MS = 5000;

type State = { ulButtons?: number | bigint; sLeftStickX?: number; sLeftStickY?: number; sRightStickX?: number; sRightStickY?: number;
  sTriggerL?: number; sTriggerR?: number; unControllerIndex?: number };

let reg: { unregister?: () => void } | null = null;
let timer: number | null = null;
let lastInput = Date.now();
let lastTick = Date.now();
let idle = false;
let timeoutS = 0;
const last = new Map<number, State>();

function moved(a: State, b: State): boolean {
  if (a.ulButtons !== b.ulButtons) return true;
  const d = (x?: number, y?: number) => Math.abs((x ?? 0) - (y ?? 0));
  return d(a.sLeftStickX, b.sLeftStickX) > STICK_STEP || d(a.sLeftStickY, b.sLeftStickY) > STICK_STEP
    || d(a.sRightStickX, b.sRightStickX) > STICK_STEP || d(a.sRightStickY, b.sRightStickY) > STICK_STEP
    || d(a.sTriggerL, b.sTriggerL) > TRIGGER_STEP || d(a.sTriggerR, b.sTriggerR) > TRIGGER_STEP;
}

function report(on: boolean): void {
  if (on === idle) return;
  idle = on;
  void mod.action("lighting", "set_idle", { on }).catch(() => undefined);
}

function onStates(changes: State[]): void {
  for (const c of changes ?? []) {
    const key = c.unControllerIndex ?? 0;
    const prev = last.get(key);
    if (!prev || moved(prev, c)) {
      last.set(key, { ...c });
      if (prev) {
        lastInput = Date.now();
        if (idle) report(false);
      }
    }
  }
}

function tick(): void {
  const now = Date.now();
  if (now - lastTick > TICK_MS * 3) lastInput = now; // the handheld slept: waking it is input
  lastTick = now;
  if (!idle && timeoutS > 0 && now - lastInput >= timeoutS * 1000) report(true);
}

function start(): void {
  if (reg) return;
  try {
    reg = (globalThis as any).SteamClient?.Input?.RegisterForControllerStateChanges?.(onStates) ?? null;
  } catch {
    reg = null;
  }
  if (!reg) return; // this Steam has no controller state events: the lights stay on
  lastInput = lastTick = Date.now();
  timer = window.setInterval(tick, TICK_MS);
}

function stop(): void {
  try { reg?.unregister?.(); } catch { /* gone */ }
  reg = null;
  if (timer != null) window.clearInterval(timer);
  timer = null;
  last.clear();
  if (idle) report(false);
}

function sync(): void {
  const m = store.get()?.modules.lighting;
  const d = m?.details as LightingDetails | undefined;
  timeoutS = m?.enabled && d ? d.idleOff || 0 : 0;
  if (d && !d.idle) idle = false; // the backend reset it (resume, restart)
  if (timeoutS > 0) start();
  else stop();
}

export function startIdleWatch(): () => void {
  const unsub = store.subscribe(sync);
  sync();
  return () => {
    unsub();
    stop();
  };
}
