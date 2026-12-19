// Steam settings of a game that the Graphics page changes: environment variables in front of
// %command% in the launch options, the compatibility tool and the resolution override.

export const FSR4_VAR = "PROTON_FSR4_UPGRADE";
export const FRAMEGEN_VARS = ["LSFGVK_ENV", "LSFGVK_MULTIPLIER", "LSFGVK_PERFORMANCE_MODE", "ENABLE_GAMESCOPE_WSI", "DXVK_HDR"];
export const SHARPEN_VARS = ["ENABLE_VKBASALT", "VKBASALT_CONFIG_FILE"];

const varRe = (name: string) => new RegExp(`(^|\\s)${name}=\\S*\\s*`, "g");
const SAFE_VALUE = /^[A-Za-z0-9_./:+-]+$/;

export function getVar(opts: string, name: string): string | null {
  const m = new RegExp(`(?:^|\\s)${name}=(\\S*)`).exec(opts);
  return m ? m[1] : null;
}

export function hasVar(opts: string, name: string): boolean {
  return getVar(opts, name) !== null;
}

export function withoutVars(opts: string, names: string[]): string {
  let out = opts;
  for (const n of names) out = out.replace(varRe(n), "$1");
  out = out.replace(/\s+/g, " ").trim();
  return out === "%command%" ? "" : out;
}

export function withoutVar(opts: string, name: string): string {
  return withoutVars(opts, [name]);
}

/** Options with NAME=value pairs in front of %command%; options without %command% are game arguments. */
export function withVars(opts: string, vars: Record<string, string>): string {
  for (const v of Object.values(vars)) if (!SAFE_VALUE.test(v)) throw new Error(`unsafe launch option value ${v}`);
  const clean = withoutVars(opts, Object.keys(vars)).trim();
  const set = Object.entries(vars).map(([k, v]) => `${k}=${v}`).join(" ");
  if (!clean) return `${set} %command%`;
  if (clean.includes("%command%")) return `${set} ${clean}`;
  return `${set} %command% ${clean}`;
}

export function withVar(opts: string, name: string, value: string): string {
  return withVars(opts, { [name]: value });
}

function details(appId: string): any {
  return (globalThis as any).appDetailsStore?.GetAppDetails?.(parseInt(appId, 10)) ?? null;
}

/** Current launch options, or null while Steam has not loaded the game's details. */
export function readLaunchOptions(appId: string): string | null {
  const d = details(appId);
  return d && typeof d.strLaunchOptions === "string" ? d.strLaunchOptions : null;
}

export function writeLaunchOptions(appId: string, opts: string): void {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (!apps?.SetAppLaunchOptions) throw new Error("Steam's launch option API is not available");
  apps.SetAppLaunchOptions(parseInt(appId, 10), opts);
}

export function readCompatTool(appId: string): string | null {
  const d = details(appId);
  return d && typeof d.strCompatToolName === "string" ? d.strCompatToolName : null;
}

export async function compatTools(appId: string): Promise<{ strToolName: string; strDisplayName: string }[]> {
  const apps = (globalThis as any).SteamClient?.Apps;
  try {
    return (await apps?.GetAvailableCompatTools?.(parseInt(appId, 10))) ?? [];
  } catch {
    return [];
  }
}

/** Compatibility tools with the FSR 4 upgrade: GE-Proton, proton-cachyos, Proton-EM (any installer). */
export const FSR4_TOOL = /ge-?proton|proton-?ge|cachyos|proton-?em\b|^em-\d/i;

export function isFsr4Tool(name: string | null | undefined): boolean {
  return !!name && FSR4_TOOL.test(name);
}

function versionKey(name: string): number[] {
  return (name.match(/\d+/g) ?? []).map(Number);
}

/** Steam's tools that can do FSR 4, GE-Proton first, newest first. */
export function fsr4Tools<T extends { strToolName: string; strDisplayName: string }>(tools: T[]): T[] {
  const kind = (t: T) => (/ge-?proton|proton-?ge/i.test(`${t.strToolName} ${t.strDisplayName}`) ? 0
    : /cachyos/i.test(`${t.strToolName} ${t.strDisplayName}`) ? 1 : 2);
  return tools.filter((t) => isFsr4Tool(t.strToolName) || isFsr4Tool(t.strDisplayName)).sort((a, b) => {
    if (kind(a) !== kind(b)) return kind(a) - kind(b);
    const va = versionKey(a.strToolName), vb = versionKey(b.strToolName);
    for (let i = 0; i < Math.max(va.length, vb.length); i++) {
      const d = (vb[i] ?? -1) - (va[i] ?? -1);
      if (d) return d;
    }
    return 0;
  });
}

export function setCompatTool(appId: string, tool: string): void {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (!apps?.SpecifyCompatTool) throw new Error("Steam's compatibility tool API is not available");
  apps.SpecifyCompatTool(parseInt(appId, 10), tool);
}

export async function readResolution(appId: string): Promise<string | null> {
  const apps = (globalThis as any).SteamClient?.Apps;
  try {
    const r = await apps?.GetResolutionOverrideForApp?.(parseInt(appId, 10));
    return typeof r === "string" ? r : null;
  } catch {
    return null;
  }
}

export function setResolution(appId: string, resolution: string): void {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (!apps?.SetAppResolutionOverride) throw new Error("Steam's resolution API is not available");
  apps.SetAppResolutionOverride(parseInt(appId, 10), resolution);
}

/** Resolution overrides Steam takes for a game (its own list plus VSR-style sizes above the 1080p screen). */
export const RESOLUTIONS = [
  { data: "Default", label: "Steam's default" },
  { data: "Native", label: "Native (1920 × 1080)" },
  { data: "1600x900", label: "1600 × 900" },
  { data: "1280x720", label: "1280 × 720" },
  { data: "960x540", label: "960 × 540" },
  { data: "2560x1440", label: "2560 × 1440 (VSR-style, 1.33×)" },
  { data: "3840x2160", label: "3840 × 2160 (VSR-style, 2×)" },
];
