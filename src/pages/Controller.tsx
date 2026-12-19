import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { appName } from "../appWatcher";
import { repairController } from "../backend";
import { useSliderValue } from "../components/CommandCenter";
import { isActive, ModuleToggle } from "../components/ModuleRow";
import { PowerSourceRows } from "../components/PowerSource";
import { scopeSuffix, useLayer } from "../powerScope";
import { useDebounced } from "../hooks/useDebounced";
import { restartSteam, withSteamRestart } from "../steamRestart";
import { mod, useModule } from "../store";
import type { BackButtonsDetails, GamepadLayoutDetails, GyroDetails, ModuleStatus, SticksDetails, VibrationDetails } from "../types";

const GYRO_MODES = [
  { data: "simple", label: "Simple", description: "Right in regular games. In Valve's Source games (Portal 2, Half-Life 2) Yaw and Roll stay swapped." },
  { data: "complex", label: "Complex", description: "Right everywhere. Steam restarts when this mode is switched on or off." },
  { data: "deck", label: "Deck emulation", description: "Right everywhere by presenting a generic controller to Steam. Layouts saved for the ROG Ally no longer apply." },
];

function Vibration({ m }: { m: ModuleStatus<VibrationDetails> }) {
  const d = m.details;
  const layer = useLayer("vibration", { left: d.left ?? 50, right: d.right ?? 50 }, (v) => mod.options("vibration", { ...v }));
  const v = layer.values;
  const [left, setLeft] = useSliderValue(v.left ?? 50);
  const [right, setRight] = useSliderValue(v.right ?? 50);
  // one sender per slider: a shared one would drop the left value when the right one follows quickly
  const sendLeft = useDebounced((x: number) => void layer.save(d.linked ? { left: x, right: x } : { left: x }));
  const sendRight = useDebounced((x: number) => void layer.save({ right: x }));
  const usable = isActive(m);
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>{`Vibration${scopeSuffix(layer.scope)}`}</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Lower grip vibration" description="The factory setting is 100 %, which most games overdo."
        onChange={(on) => void mod.enable("vibration", on)} />
      {m.enabled && usable && <PowerSourceRows />}
      {m.enabled && usable && layer.appId && (
        <ToggleField label={`Only for ${appName(layer.appId)}`} checked={layer.game} onChange={(on) => void layer.setGame(on)} />
      )}
      {m.enabled && usable && (
        <>
          <ToggleField label="Same strength for both grips" checked={!!d.linked}
            onChange={(on) => void mod.options("vibration", { linked: on })} />
          <SliderField label={d.linked ? "Strength" : "Left grip"} value={left} min={0} max={100} step={5} showValue valueSuffix=" %"
            onChange={(x) => { setLeft(x); if (d.linked) setRight(x); sendLeft(x); }} />
          {!d.linked && (
            <SliderField label="Right grip" value={right} min={0} max={100} step={5} showValue valueSuffix=" %"
              onChange={(x) => { setRight(x); sendRight(x); }} />
          )}
        </>
      )}
      {usable && (
        <ButtonItem layout="below" onClick={() => void mod.action("vibration", "test", { duration_ms: 500 })}>
          Test vibration
        </ButtonItem>
      )}
      {usable && d.enhancedSupported && (
        <ToggleField label="Enhanced Vibration" checked={!!d.enhanced}
          description="Armoury Crate's Xbox-recommended waveform. Rumble from games is capped to the controller's range while it is on."
          onChange={(on) => void mod.action("vibration", "set_enhanced", { on })} />
      )}
      {usable && d.mirrorSupported && (
        <ToggleField label="Rumble on the triggers" checked={!!d.mirrorTriggers}
          description={d.ffError || "Copies grip rumble onto the impulse triggers, which SteamOS never drives otherwise."}
          onChange={(on) => void mod.action("vibration", "set_mirror", { on })} />
      )}
    </DialogControlsSection>
  );
}

function Gyro({ m }: { m: ModuleStatus<GyroDetails> }) {
  const d = m.details;
  const mode = d.mode ?? "simple";
  const needsRestart = (on: boolean, md: string) => (on && md === "complex") !== !!d.steamCfgPresent;
  const toggle = async (on: boolean) => {
    if (needsRestart(on, mode)) {
      await withSteamRestart("Steam reads this gyro setting only when it starts. Apply and restart Steam now?",
        () => mod.enable("gyro", on));
    } else {
      await mod.enable("gyro", on);
    }
  };
  const setMode = async (md: string) => {
    if (m.enabled && needsRestart(true, md)) {
      await withSteamRestart("Steam reads this gyro setting only when it starts. Apply and restart Steam now?",
        () => mod.options("gyro", { mode: md }));
    } else {
      await mod.options("gyro", { mode: md });
    }
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Gyro</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Fix gyro axes" description="Steam Input reads the Ally's gyro axes tilted."
        onChange={(on) => void toggle(on)} />
      {isActive(m) && (
        <DropdownItem label="Mode" description={GYRO_MODES.find((x) => x.data === mode)?.description}
          rgOptions={GYRO_MODES.map((x) => ({ data: x.data, label: x.label }))} selectedOption={mode}
          onChange={(o) => void setMode(o.data)} />
      )}
      {isActive(m) && m.enabled && (d.targets?.length ?? 0) > 0 && !d.deckUhid && (
        <Field label="InputPlumber does not use the deck-uhid target" description={`Targets: ${(d.targets ?? []).join(", ")}. The fix assumes deck-uhid.`} focusable />
      )}
    </DialogControlsSection>
  );
}

function Layout({ m }: { m: ModuleStatus<GamepadLayoutDetails> }) {
  const d = m.details;
  const toggle = async (on: boolean) => {
    if (on !== !!d.shimActive) {
      await withSteamRestart("Steam builds the controller layout only when it starts. Apply and restart Steam now?",
        () => mod.enable("gamepad_layout", on));
    } else {
      await mod.enable("gamepad_layout", on);
    }
  };
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Steam Input layout</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Hide inputs the Ally does not have"
        description="Trackpads, touch-sensitive sticks and the lower pair of rear buttons disappear from Steam's controller settings."
        onChange={(on) => void toggle(on)} />
    </DialogControlsSection>
  );
}

function BackButtons({ m }: { m: ModuleStatus<BackButtonsDetails> }) {
  const d = m.details;
  const options = (d.actions ?? []).map((a) => ({ data: a.id, label: a.label }));
  const acOptions = (d.acActions ?? []).map((a) => ({ data: a.id, label: a.label }));
  const usable = isActive(m);
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Back buttons and Armoury Crate button</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Remap the buttons"
        description="Like Armoury Crate's M1/M2 and Command Center button: works in every game and in Steam. Off: every button does what it did before."
        onChange={(on) => void mod.enable("back_buttons", on)} />
      {usable && m.enabled && (
        <>
          <DropdownItem label="Armoury Crate button (short press)" rgOptions={acOptions} selectedOption={d.acShort}
            description={[d.acShort === "panel" ? "Opens Ally Companion in Quick Access, like Command Center on Windows." : "",
              d.opensPlugin && !d.keyboardFound ? "Waiting for InputPlumber's virtual keyboard." : ""].filter(Boolean).join(" ") || undefined}
            onChange={(o) => void mod.options("back_buttons", { acShort: o.data })} />
          <DropdownItem label="Armoury Crate button (long press)" rgOptions={acOptions} selectedOption={d.acLong}
            description={d.acLong === "page" ? "Opens Ally Companion's settings page, like Armoury Crate SE on Windows." : undefined}
            onChange={(o) => void mod.options("back_buttons", { acLong: o.data })} />
          <DropdownItem label="Left back button" rgOptions={options} selectedOption={d.left}
            onChange={(o) => void mod.options("back_buttons", { left: o.data })} />
          <DropdownItem label="Right back button" rgOptions={options} selectedOption={d.right}
            onChange={(o) => void mod.options("back_buttons", { right: o.data })} />
        </>
      )}
    </DialogControlsSection>
  );
}

const VERDICT: Record<string, string> = {
  fine: "No drift worth a deadzone.",
  slight: "Slight drift: a Steam Input deadzone hides it.",
  drift: "Strong drift: a deadzone hides it in games; recalibrate in Armoury Crate on Windows or have the stick checked.",
};

function Sticks({ m }: { m: ModuleStatus<SticksDetails> }) {
  const d = m.details;
  const last = d.last;
  const usable = isActive(m);
  const stick = (name: string, r: { offsetPct: number; noisePct: number; x: number; y: number }) =>
    `${name}: ${r.offsetPct} % off centre (x ${r.x}, y ${r.y}), jitter ${r.noisePct} %`;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Stick drift check</DialogControlsSectionHeader>
      <ButtonItem layout="below" disabled={!usable || d.running}
        description={usable ? "Put the handheld down and don't touch the sticks for two seconds. Only reads the sticks; nothing is changed."
          : `Not available: ${m.message}`}
        onClick={() => void mod.action("sticks", "check", {})}>
        {d.running ? "Measuring… hands off the sticks" : "Check the sticks"}
      </ButtonItem>
      {last && (
        <>
          <Field focusable label={VERDICT[last.verdict] ?? last.verdict}
            description={`${stick("Left", last.left)}. ${stick("Right", last.right)}.`} />
          {last.deadzonePct > 0 && (
            <Field focusable label={`Suggested deadzone: ${last.deadzonePct} %`}
              description="In Steam: the game's controller settings → the stick → Deadzone → Inner deadzone. Set it in the template you use for all games to cover everything." />
          )}
        </>
      )}
    </DialogControlsSection>
  );
}

async function repair() {
  const r = await repairController();
  toaster.toast({ title: "Ally Companion", body: r.ok ? "Controller reconnected" : `Repair failed: ${r.error}` });
}

export function Controller() {
  const vib = useModule("vibration");
  const gyro = useModule("gyro");
  const layout = useModule("gamepad_layout");
  const back = useModule("back_buttons");
  const sticks = useModule("sticks");
  const pending = [gyro, layout].some((m) => m?.state === "restart_pending");
  return (
    <DialogBody>
      {pending && (
        <DialogControlsSection>
          <ButtonItem layout="below" description="A change only takes effect after Steam restarts." onClick={() => void restartSteam()}>
            Restart Steam now
          </ButtonItem>
        </DialogControlsSection>
      )}
      {vib && <Vibration m={vib} />}
      {gyro && <Gyro m={gyro} />}
      {layout && <Layout m={layout} />}
      {back && back.supported && <BackButtons m={back} />}
      {sticks && <Sticks m={sticks} />}
      <DialogControlsSection>
        <DialogControlsSectionHeader>Repair</DialogControlsSectionHeader>
        <ButtonItem layout="below" description="Restarts InputPlumber and sends vibration and lighting to the controller again. Use it when the controller hangs after sleep."
          onClick={() => void repair()}>
          Reconnect the controller
        </ButtonItem>
      </DialogControlsSection>
    </DialogBody>
  );
}
