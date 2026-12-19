// Steam launch options of a game: add or remove one environment variable in front of %command%.
// Used for the FSR 4 upgrade of Proton-GE and proton-cachyos (PROTON_FSR4_UPGRADE).

export const FSR4_VAR = "PROTON_FSR4_UPGRADE";
const varRe = (name: string) => new RegExp(`(^|\\s)${name}=\\S*\\s*`, "g");

export function hasVar(opts: string, name: string): boolean {
  return varRe(name).test(opts);
}

/** Options with NAME=value in front of %command%; options without %command% are game arguments. */
export function withVar(opts: string, name: string, value: string): string {
  const clean = withoutVar(opts, name).trim();
  const set = `${name}=${value}`;
  if (!clean) return `${set} %command%`;
  if (clean.includes("%command%")) return `${set} ${clean}`;
  return `${set} %command% ${clean}`;
}

export function withoutVar(opts: string, name: string): string {
  const out = opts.replace(varRe(name), "$1").replace(/\s+/g, " ").trim();
  return out === "%command%" ? "" : out;
}

/** Current launch options, or null while Steam has not loaded the game's details. */
export function readLaunchOptions(appId: string): string | null {
  const d = (globalThis as any).appDetailsStore?.GetAppDetails?.(parseInt(appId, 10));
  return d && typeof d.strLaunchOptions === "string" ? d.strLaunchOptions : null;
}

export function writeLaunchOptions(appId: string, opts: string): void {
  const apps = (globalThis as any).SteamClient?.Apps;
  if (!apps?.SetAppLaunchOptions) throw new Error("Steam's launch option API is not available");
  apps.SetAppLaunchOptions(parseInt(appId, 10), opts);
}
