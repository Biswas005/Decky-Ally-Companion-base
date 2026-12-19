// Per-game effects that live in a game's launch options: frame generation (lsfg-vk) and the vkBasalt
// sharpening and colour modes. Shared by the Graphics page and the Command Center panel.
import { FRAMEGEN_VARS, getVar, hasVar, SHARPEN_VARS, withoutVars, withVars } from "./launchOptions";

export type VkbConfs = Record<string, { plain?: string; cas: string }>;

export const COLOR_LABELS: Record<string, string> = {
  "": "Native (off)", vivid: "Vivid: richer colours", warm: "Warm: lower colour temperature",
  cool: "Cool: higher colour temperature", cinema: "Cinema: softer, film-like", esports: "eSports: brighter shadows",
};

export function colorOptions(modes?: string[]) {
  return ["", ...(modes ?? [])].map((m) => ({ data: m, label: COLOR_LABELS[m] ?? m }));
}

/** Sharpening and colour mode of a game, from the vkBasalt config its launch options name. */
export function vkbasaltState(opts: string, confs: VkbConfs): { sharpen: boolean; mode: string } {
  const file = getVar(opts, "VKBASALT_CONFIG_FILE");
  if (!hasVar(opts, "ENABLE_VKBASALT")) return { sharpen: false, mode: "" };
  for (const [mode, c] of Object.entries(confs)) {
    if (file && c.cas === file) return { sharpen: true, mode };
    if (file && c.plain === file) return { sharpen: false, mode };
  }
  return { sharpen: true, mode: "" }; // a config of the user's own: shown as sharpening on
}

/** Launch options with the vkBasalt config for this sharpening / colour mode choice. */
export function withVkbasalt(opts: string, confs: VkbConfs, sharpen: boolean, mode: string): string {
  const conf = confs[mode] ?? confs[""];
  const file = sharpen || !mode ? conf?.cas : conf?.plain;
  if ((!sharpen && !mode) || !file) return withoutVars(opts, SHARPEN_VARS);
  return withVars(withoutVars(opts, SHARPEN_VARS), { ENABLE_VKBASALT: "1", VKBASALT_CONFIG_FILE: file });
}

export function frameGenState(opts: string | null): { mult: number; perf: boolean } {
  if (!opts) return { mult: 0, perf: false };
  return { mult: Number(getVar(opts, "LSFGVK_MULTIPLIER") ?? 0) || 0, perf: getVar(opts, "LSFGVK_PERFORMANCE_MODE") === "1" };
}

/** Launch options with lsfg-vk frame generation at multiplier n (0: off). */
export function withFrameGen(opts: string, n: number, perfMode: boolean): string {
  if (!n) return withoutVars(opts, FRAMEGEN_VARS);
  return withVars(withoutVars(opts, FRAMEGEN_VARS), {
    LSFGVK_ENV: "1", LSFGVK_MULTIPLIER: String(n), ...(perfMode ? { LSFGVK_PERFORMANCE_MODE: "1" } : {}),
    ENABLE_GAMESCOPE_WSI: "0", DXVK_HDR: "0",
  });
}

export const MULTIPLIERS = [{ data: 0, label: "Off" }, { data: 2, label: "2× (60 → 120 fps)" }, { data: 3, label: "3×" }, { data: 4, label: "4×" }];
