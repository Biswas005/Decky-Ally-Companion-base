import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, DropdownItem, Field, SliderField, ToggleField } from "@decky/ui";
import { appName } from "../appWatcher";
import { useEffect, useState } from "react";
import { type Curve, CurveEditor } from "../components/CurveEditor";
import { FocusStop } from "../components/FocusStop";
import { InfoField, isActive, ModuleToggle } from "../components/ModuleRow";
import { useDebounced } from "../hooks/useDebounced";
import { batteryPower, useLive } from "../hooks/useLive";
import { mod, useModule } from "../store";
import { confirm } from "../steamRestart";
import type { BatteryDetails, CapTest, CpuBoostDetails, FanDetails, GameEstimate, HealthSample, ModuleStatus, OperatingModeDetails, SleepDrain,
  TravelDetails } from "../types";

const hm = (h: number) => `${Math.floor(h)} h ${String(Math.round((h % 1) * 60)).padStart(2, "0")} m`;

function capTestLine(r: CapTest | null): string {
  if (!r) return "Not measured on this device yet.";
  if (r.result === "no_load") return `${r.date}: no result, the CPU was idle. Run it again with a game running.`;
  return `${r.date}: the cap ${r.result === "slips" ? "slips" : "holds"} on charger events (${r.overCores} cores above it, ${r.loadedCores} at it).`;
}

/** Plug or unplug the charger while a game loads the CPU; the plugin watches without re-sending the cap. */
function CapTestRows({ d }: { d: Partial<CpuBoostDetails> }) {
  const state = d.capTestState;
  return (
    <>
      <ButtonItem layout="below"
        label="Test the cap on charger events"
        description={state === "armed" ? "Waiting: start a game, then plug in or unplug the charger within 10 minutes."
          : state === "running" ? "Measuring for 40 seconds…" : capTestLine(d.capTest ?? null)}
        onClick={() => void mod.action("cpu_boost", state ? "cancel_cap_test" : "start_cap_test")}>
        {state ? "Cancel the test" : "Start the test"}
      </ButtonItem>
      {d.capMeasured && !state && (
        <ButtonItem layout="below" description="Go back to the value known for this model."
          onClick={() => void mod.action("cpu_boost", "forget_cap_test")}>
          Forget the measurement
        </ButtonItem>
      )}
    </>
  );
}


const BACKEND_TEXT: Record<string, string> = {
  armoury: "asus-armoury firmware attributes (SPL / SPPT / FPPT)",
  hwmon: "amdgpu power caps (sustained / boost)",
  "steamos-manager": "steamos-manager (Steam's TDP limit)",
};

/** Armoury Crate's operating modes, with the manual limits and the VRAM size. */
function OperatingMode({ m }: { m: ModuleStatus<OperatingModeDetails> }) {
  const d = m.details;
  const ti = d.tdpInfo;
  const [tdp, setTdp] = useState<number>(d.tdp ?? 15);
  const [boost, setBoost] = useState<number>(Math.max(d.boost ?? 0, d.tdp ?? 15));
  const [gpu, setGpu] = useState<number>(d.gpuClock ?? 0);
  useEffect(() => setTdp(d.tdp ?? 15), [d.tdp]);
  useEffect(() => setBoost(Math.max(d.boost ?? 0, d.tdp ?? 15)), [d.boost, d.tdp]);
  useEffect(() => setGpu(d.gpuClock ?? 0), [d.gpuClock]);
  const sendTdp = useDebounced((v: number) => void mod.options("operating_mode", { tdp: v }));
  const sendBoost = useDebounced((v: number) => void mod.options("operating_mode", { boost: v <= (d.tdp ?? 0) ? 0 : v }));
  const sendGpu = useDebounced((v: number) => void mod.options("operating_mode", { gpuClock: v }));
  const modes = (d.modes ?? []).filter((x) => x.available);
  const vram = d.vram;
  const setVram = async (value: number, label: string) => {
    if (!(await confirm("VRAM size", `Set the graphics memory to ${label}? It takes effect after a restart of the handheld.`, "Set"))) return;
    void mod.action("operating_mode", "set_vram", { value });
  };
  if (!isActive(m)) {
    return (
      <DialogControlsSection>
        <DialogControlsSectionHeader>Operating mode</DialogControlsSectionHeader>
        <Field focusable label="Not available" description={m.message} />
      </DialogControlsSection>
    );
  }
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Operating mode</DialogControlsSectionHeader>
      <DropdownItem label="Mode" rgOptions={modes.map((x) => ({ data: x.id, label: x.label }))} selectedOption={d.mode}
        description={d.override ? `A game profile runs now: ${m.message}. This is the setting outside it.`
          : "Like Armoury Crate: Silent, Performance and Turbo use the firmware's own profiles; Manual sets the power limits. Also in the Quick Access panel."}
        onChange={(o) => void mod.options("operating_mode", { mode: o.data })} />
      {d.mode === "manual" && ti?.backend && (
        <>
          <SliderField label="TDP (sustained power)" value={tdp} min={ti.min || 1} max={ti.max || 30} step={1} showValue valueSuffix=" W"
            description={`Range ${ti.min}–${ti.max} W on this handheld, written to ${BACKEND_TEXT[ti.backend] ?? ti.backend}.`}
            onChange={(v) => { setTdp(v); sendTdp(v); }} />
          {ti.backend !== "steamos-manager" && (ti.boostMax || 0) > (ti.min || 0) && (
            <SliderField label="Boost (short bursts)" value={Math.max(boost, tdp)} min={ti.min || 1} max={ti.boostMax} step={1} showValue
              valueSuffix=" W" description="At or below the TDP: the same as the TDP."
              onChange={(v) => { setBoost(v); sendBoost(v); }} />
          )}
          {d.gpu?.backend && (
            <SliderField label="GPU clock" value={gpu} min={0} max={d.gpu.max} step={50} showValue
              valueSuffix={gpu ? " MHz" : " (automatic)"}
              description={`0: the driver picks the clock. Fixed: ${d.gpu.min}–${d.gpu.max} MHz.`}
              onChange={(v) => { const x = v && v < d.gpu!.min ? d.gpu!.min : v; setGpu(x); sendGpu(x); }} />
          )}
        </>
      )}
      <InfoField label="Platform profile" value={[d.profile, d.profileVia ? `via ${d.profileVia}` : null].filter(Boolean).join(" ")} />
      <InfoField label="Power limit now" value={ti?.now != null ? `${ti.now} W${ti.boostNow != null && ti.boostNow !== ti.now ? `, boost ${ti.boostNow} W` : ""}` : null} />
      {!!d.rewrites && <InfoField label="Limit written again" value={`${d.rewrites} times (something else changed it)`} />}
      {vram && (
        <DropdownItem label="VRAM (graphics memory)" rgOptions={vram.options.map((o) => ({ data: o.value, label: o.label }))}
          selectedOption={vram.current}
          description={vram.pendingReboot ? "Changed: restart the handheld to use the new size." : "Memory reserved for the GPU. More helps some games, leaves less for the system. Needs a restart."}
          onChange={(o) => void setVram(o.data, String(o.label))} />
      )}
    </DialogControlsSection>
  );
}

function CpuBoost({ m }: { m: ModuleStatus<CpuBoostDetails> }) {
  const d = m.details;
  const slips = d.capSlips !== false; // false: the cap survives charger events on this device
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>CPU</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Keep CPU boost off"
        description={slips
          ? "Cooler and quieter. The firmware drops the frequency cap on every charger plug; this re-sends it."
          : "Cooler and quieter: the CPU stays at its base clock."}
        onChange={(on) => void mod.enable("cpu_boost", on)} />
      {isActive(m) && m.enabled && (
        <>
          <ToggleField label="Re-send the cap on charger events" checked={slips && !!d.refreshOnCharger} disabled={!slips}
            description={slips ? undefined : "Not needed on this device: the cap survives charger events."}
            onChange={(on) => void mod.options("cpu_boost", { refreshOnCharger: on })} />
          <InfoField label="Cores above the cap" value={`${d.overCapCores ?? "–"} of ${d.policies ?? "–"}`} />
          <CapTestRows d={d} />
          <ButtonItem layout="below" disabled={!slips}
            description={d.lastKick ? `Last: ${d.lastKick} (${d.kicks} total)` : undefined}
            onClick={() => void mod.action("cpu_boost", "refresh_now")}>
            Re-send the cap now
          </ButtonItem>
        </>
      )}
    </DialogControlsSection>
  );
}

function FanCurve({ m }: { m: ModuleStatus<FanDetails> }) {
  const curve: Curve | null = m.details.curve ?? null;
  if (!curve) return null;
  return (
    <CurveEditor curve={curve} applyLabel="Apply this curve"
      description={`Both fans, for the current thermal profile. From ${m.details.floorFromC ?? 85} °C on the curve does not go below the factory curve of this profile.`}
      onApply={(c) => void mod.action("fan", "set_curve", { curve: c })} />
  );
}

function Fan({ m }: { m: ModuleStatus<FanDetails> }) {
  const d = m.details;
  const live = useLive();
  const [edit, setEdit] = useState(false);
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Fans</DialogControlsSectionHeader>
      {d.fixedByOs ? (
        <ToggleField label="Pin the fan curve" checked={false} disabled description={m.message || "Not needed"}
          onChange={() => undefined} />
      ) : (
        <ModuleToggle m={m} label="Pin the fan curve"
          description="Stops both fans from getting stuck at full speed after sleep. Keeps each profile's curve."
          onChange={(on) => void mod.enable("fan", on)} />
      )}
      {isActive(m) && (
        <>
          <InfoField label="Thermal profile" value={live?.platformProfile ?? d.profile} />
          <InfoField label="Fans" value={live?.fansRpm.length ? `${live.fansRpm.map((r) => r ?? "–").join(" / ")} rpm` : null} />
          <InfoField label="CPU temperature" value={live?.cpu.tempC != null ? `${Math.round(live.cpu.tempC)} °C` : null} />
        </>
      )}
      {isActive(m) && m.enabled && !d.fixedByOs && (
        <>
          <ToggleField label="Edit the curve of this profile" checked={edit} onChange={setEdit} />
          {edit && <FanCurve m={m} />}
          <ButtonItem layout="below" onClick={() => void mod.action("fan", "restore_factory")}>
            Restore the factory curve for this profile
          </ButtonItem>
        </>
      )}
    </DialogControlsSection>
  );
}

/** One sample per day: battery health as a small line chart. */
function HealthHistory({ history }: { history: HealthSample[] }) {
  if (history.length === 0) return null;
  const first = history[0], last = history[history.length - 1];
  if (history.length < 2) return <InfoField label="Health history" value={`since ${first.d}: ${first.h} %`} />;
  const W = 600, H = 120, pad = 6;
  const hs = history.map((x) => x.h);
  const lo = Math.min(...hs) - 1, hi = Math.max(...hs) + 1;
  const pts = history.map((x, i) => `${pad + (i * (W - 2 * pad)) / (history.length - 1)},${pad + ((hi - x.h) * (H - 2 * pad)) / (hi - lo)}`);
  return (
    <FocusStop>
      <Field label="Health history" description={`${first.d}: ${first.h} % → ${last.d}: ${last.h} % (${history.length} days)`} />
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "120px" }}>
        <polyline points={pts.join(" ")} fill="none" stroke="#1a9fff" strokeWidth="2" />
      </svg>
    </FocusStop>
  );
}

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const WEEKDAY_OPTIONS = [{ data: -1, label: "Never" }, ...WEEKDAYS.map((label, data) => ({ data, label }))];

function estimateLine(e: GameEstimate): string {
  return `${e.watts} W on average over ${e.hours} h` + (e.leftH != null ? ` · about ${hm(e.leftH)} left at this charge` : "");
}

/** Battery time per game and the drain in sleep. */
function Usage({ d }: { d: Partial<BatteryDetails> }) {
  const games = d.games ?? [];
  const sleeps: SleepDrain[] = d.sleeps ?? [];
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Battery use</DialogControlsSectionHeader>
      {d.runningApp && (
        <InfoField label={`Now: ${appName(d.runningApp)}`}
          value={d.runningEstimate ? estimateLine(d.runningEstimate) : "measuring (needs 10 minutes on battery)"} />
      )}
      {games.length === 0 && !d.runningApp && (
        <Field focusable label="Per game" description="Play on battery for 10 minutes and the game's battery time shows up here." />
      )}
      {games.filter((g) => g.appId !== d.runningApp).map((g) => (
        <InfoField key={g.appId} label={appName(g.appId)} value={estimateLine(g)} />
      ))}
      {sleeps.length > 0 ? (
        <>
          {sleeps.slice(-5).reverse().map((s) => (
            <InfoField key={s.t} label={`Sleep ${s.t}`} value={`${s.wh} Wh in ${hm(s.h)} (${s.w} W)`} />
          ))}
        </>
      ) : (
        <Field focusable label="Sleep drain" description="Shown after the first sleep of 5 minutes or more on battery." />
      )}
      {(games.length > 0 || sleeps.length > 0) && (
        <ButtonItem layout="below" onClick={() => void mod.action("battery", "clear_usage")}>Clear battery use history</ButtonItem>
      )}
    </DialogControlsSection>
  );
}

function Battery({ m }: { m: ModuleStatus<BatteryDetails> }) {
  const d = m.details;
  const b = useLive()?.battery;
  const power = batteryPower(b);
  const [limit, setLimit] = useState<number>(d.chargeLimit ?? 100);
  useEffect(() => setLimit(d.chargeLimit ?? 100), [d.chargeLimit]);
  const send = useDebounced((v: number) => void mod.action("battery", "set_charge_limit", { level: v >= 100 ? null : v }));
  if (!m.supported) return null;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Battery</DialogControlsSectionHeader>
      <InfoField label="Charge" value={b?.capacity != null ? `${b.capacity} % · ${b.status}` : null} />
      <InfoField label="Health" value={d.healthPct != null ? `${d.healthPct} % (${d.energyFullWh} of ${d.energyDesignWh} Wh)` : null} />
      <InfoField label={power.label} value={power.value} />
      {d.chargeLimitSupported && (
        <SliderField label="Charge limit" value={limit} min={Math.max(50, d.chargeLimitMin ?? 50)} max={100} step={5} showValue
          valueSuffix=" %" description={limit >= 100 ? "No limit" : "Charging stops here. Same setting as in Steam's power settings."}
          onChange={(v) => { setLimit(v); send(v); }} />
      )}
      {d.chargeLimitSupported && (d.chargeLimit != null || d.fullOnce) && (
        <ButtonItem layout="below"
          description={d.fullOnce ? "Charging to 100 %; the limit comes back once the battery is full." : "Lifts the limit until the battery is full, then sets it again."}
          onClick={() => void mod.action("battery", d.fullOnce ? "cancel_full_once" : "charge_full_once")}>
          {d.fullOnce ? "Cancel the full charge" : "Charge to 100 % once"}
        </ButtonItem>
      )}
      {d.chargeLimitSupported && (
        <DropdownItem label="Full charge every week" rgOptions={WEEKDAY_OPTIONS} selectedOption={d.fullWeekday ?? -1}
          description="Once a week the limit is lifted until the battery is full. Keeps the charge reading accurate with a limit set."
          onChange={(o) => void mod.action("battery", "set_full_weekday", { weekday: o.data < 0 ? null : o.data })} />
      )}
      {d.mcuPowersave !== null && (
        <ToggleField label="Controller power saving in sleep" checked={!!d.mcuPowersave}
          description="On: less drain in sleep, but the controller forgets vibration and lighting settings (this plugin re-sends them)."
          onChange={(on) => void mod.action("battery", "set_mcu_powersave", { on })} />
      )}
      {d.bootSound !== null && (
        <ToggleField label="Boot sound" checked={!!d.bootSound} onChange={(on) => void mod.action("battery", "set_boot_sound", { on })} />
      )}
      {d.pendingReboot && <InfoField label="Firmware setting changed" value="takes effect after a reboot" />}
      <HealthHistory history={d.history ?? []} />
    </DialogControlsSection>
  );
}

function Travel({ m }: { m: ModuleStatus<TravelDetails> }) {
  const d = m.details;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Travel mode</DialogControlsSectionHeader>
      <ModuleToggle m={m} label="Travel mode"
        description="For a bag: pressed buttons no longer wake the handheld (the power button still does), the controller sleeps with power saving and the lights go off. Off: everything goes back."
        onChange={(on) => void mod.enable("travel", on)} />
      {isActive(m) && (
        <ToggleField label="Lights off in travel mode" checked={d.lightsOff !== false}
          onChange={(v) => void mod.options("travel", { lightsOff: v })} />
      )}
    </DialogControlsSection>
  );
}

export function Power() {
  const om = useModule("operating_mode");
  const cpu = useModule("cpu_boost");
  const fan = useModule("fan");
  const bat = useModule("battery");
  const travel = useModule("travel");
  return (
    <DialogBody>
      {om && om.supported && <OperatingMode m={om} />}
      {cpu && <CpuBoost m={cpu} />}
      {fan && <Fan m={fan} />}
      {bat && <Battery m={bat} />}
      {travel && travel.supported && <Travel m={travel} />}
      {bat?.supported && <Usage d={bat.details} />}
    </DialogBody>
  );
}
