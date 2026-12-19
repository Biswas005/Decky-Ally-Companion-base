import { ButtonItem, ColorPickerModal, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, showModal, SliderField, ToggleField } from "@decky/ui";
import { appName } from "../appWatcher";
import { useSliderValue } from "../components/CommandCenter";
import { isActive, ModuleToggle } from "../components/ModuleRow";
import { PowerSourceRows } from "../components/PowerSource";
import { idleLabel, LIGHT_DEFAULTS } from "../components/QuickAccess";
import { useDebounced } from "../hooks/useDebounced";
import { scopeSuffix, useLayer } from "../powerScope";
import { mod, useModule } from "../store";
import type { LightingValues } from "../types";

export const MODES = [
  { data: "static", label: "Static" },
  { data: "breathing", label: "Breathing" },
  { data: "cycle", label: "Colour cycle" },
  { data: "rainbow", label: "Rainbow" },
  { data: "duality", label: "Duality (one colour per stick)" },
  { data: "battery", label: "Battery level" },
  { data: "off", label: "Off" },
];
const SPEEDS = [
  { data: "low", label: "Slow" },
  { data: "medium", label: "Medium" },
  { data: "high", label: "Fast" },
];

/** "hsla(h, s%, l%, a)" from the colour picker -> "#rrggbb". */
export function hslToHex(hsl: string): string | null {
  const m = hsl.match(/hsla?\(\s*([\d.]+)\s*,\s*([\d.]+)%\s*,\s*([\d.]+)%/);
  if (!m) return null;
  const h = Number(m[1]) / 360, s = Number(m[2]) / 100, l = Number(m[3]) / 100;
  const f = (n: number) => {
    const k = (n + h * 12) % 12;
    const a = s * Math.min(l, 1 - l);
    const c = l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(c * 255).toString(16).padStart(2, "0");
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}

function hexToHsl(hex: string): [number, number, number] {
  const n = parseInt(hex.replace("#", ""), 16);
  const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2;
  if (max === min) return [0, 0, Math.round(l * 100)];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  const h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [Math.round(h * 60), Math.round(s * 100), Math.round(l * 100)];
}

export function pickColor(title: string, current: string, onPick: (hex: string) => void) {
  const [h, s, l] = hexToHsl(current);
  showModal(
    <ColorPickerModal closeModal={() => {}} title={title} defaultH={h} defaultS={s} defaultL={l} defaultA={1}
      onConfirm={(hsl: string) => {
        const hex = hslToHex(hsl);
        if (hex) onPick(hex);
      }} />,
  );
}

export function Swatch({ color }: { color: string }) {
  return <span style={{ display: "inline-block", width: 28, height: 18, borderRadius: 4, background: color, border: "1px solid #fff4" }} />;
}

export function Lighting() {
  const m = useModule("lighting");
  const d = m?.details;
  const layer = useLayer("lighting", d?.global ?? LIGHT_DEFAULTS, (v) => mod.options("lighting", { ...v }));
  const v = layer.values;
  const [brightness, setBrightness] = useSliderValue(v.brightness ?? 60);
  const sendBrightness = useDebounced((x: number) => void layer.save({ brightness: x }));
  if (!m || !d) return null;
  const on = m.enabled && isActive(m);
  const mode = v.mode ?? "static";
  const color = v.color ?? "#ffffff", color2 = v.color2 ?? "#000000";
  const save = (x: Partial<LightingValues>) => void layer.save(x);
  return (
    <DialogBody>
      <DialogControlsSection>
        <DialogControlsSectionHeader>{`Joystick rings${scopeSuffix(layer.scope)}`}</DialogControlsSectionHeader>
        <ModuleToggle m={m} label="Control the lighting" description="Off: the rings keep whatever was set last."
          onChange={(x) => void mod.enable("lighting", x)} />
        {on && <PowerSourceRows />}
        {on && layer.appId && (
          <ToggleField label={`Only for ${appName(layer.appId)}`} checked={layer.game}
            description={layer.game ? "Your other lighting comes back when the game ends." : undefined}
            onChange={(x) => void layer.setGame(x)} />
        )}
        {on && (
          <>
            <DropdownItem label="Mode" rgOptions={MODES} selectedOption={mode}
              description={d.suppressed ? "Travel mode keeps the rings dark until it ends." : undefined}
              onChange={(o) => save({ mode: o.data })} />
            {["static", "breathing", "cycle", "duality"].includes(mode) && (
              <ButtonItem layout="inline" label={mode === "duality" ? "Left stick" : "Colour"}
                onClick={() => pickColor(mode === "duality" ? "Left stick" : "Colour", color, (c) => save({ color: c }))}>
                <Swatch color={color} />
              </ButtonItem>
            )}
            {(mode === "breathing" || mode === "duality") && (
              <ButtonItem layout="inline" label={mode === "duality" ? "Right stick" : "Second colour"}
                description={mode === "duality" ? undefined : "Black: fade to dark"}
                onClick={() => pickColor(mode === "duality" ? "Right stick" : "Second colour", color2, (c) => save({ color2: c }))}>
                <Swatch color={color2} />
              </ButtonItem>
            )}
            {["breathing", "cycle", "rainbow"].includes(mode) && (
              <DropdownItem label="Speed" rgOptions={SPEEDS} selectedOption={v.speed} onChange={(o) => save({ speed: o.data })} />
            )}
            {mode !== "off" && mode !== "battery" && (
              <SliderField label="Brightness" value={brightness} min={0} max={100} step={5} showValue valueSuffix=" %"
                description={mode === "static" || mode === "duality" ? undefined : "Effects know four levels only."}
                onChange={(x) => { setBrightness(x); sendBrightness(x); }} />
            )}
            {mode !== "off" && (
              <DropdownItem label="Turn off when idle" rgOptions={(d.idleChoices ?? [0]).map((sec) => ({ data: sec, label: idleLabel(sec) }))}
                selectedOption={v.idleOff ?? 0}
                description="No button, stick or trigger input for that long turns the rings off; the next input lights them again."
                onChange={(o) => save({ idleOff: o.data })} />
            )}
          </>
        )}
        {on && mode !== "battery" && mode !== "off" && (
          <ToggleField label="Show the charge while plugged in" checked={!!d.chargeOverlay}
            description="With a charger connected the rings show the battery level (pulsing while charging, green when full), then go back to your mode."
            onChange={(x) => void mod.options("lighting", { chargeOverlay: x })} />
        )}
      </DialogControlsSection>
    </DialogBody>
  );
}
