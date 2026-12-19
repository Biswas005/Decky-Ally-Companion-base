import { ButtonItem, DialogBody, DialogControlsSection, DialogControlsSectionHeader, Field } from "@decky/ui";
import { useState } from "react";
import { getHardwareCheck } from "../backend";
import { LiveValues } from "../components/LiveValues";
import { stateLine } from "../components/ModuleRow";
import { warnings } from "../status";
import { t } from "../strings";
import type { HardwareCheckItem, PluginState } from "../types";

const MARK = { ok: "✓", missing: "✗", info: "•" } as const;

/** Each interface a feature needs, checked on this device: the first stop on a new model. */
function HardwareCheck() {
  const [items, setItems] = useState<HardwareCheckItem[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      setItems((await getHardwareCheck()).items);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };
  const missing = items?.filter((i) => i.status === "missing").length ?? 0;
  return (
    <DialogControlsSection>
      <DialogControlsSectionHeader>Hardware check</DialogControlsSectionHeader>
      <ButtonItem layout="below" disabled={busy}
        description={error || (items ? (missing ? `${missing} missing: the features after the arrow stay greyed out.` : "Everything the plugin uses is there.")
          : "Checks every interface the plugin's features need on this handheld.")}
        onClick={() => void run()}>
        {busy ? "Checking…" : items ? "Check again" : "Run the hardware check"}
      </ButtonItem>
      {items?.map((i) => (
        <Field key={i.id} focusable label={`${MARK[i.status]} ${i.label}`}
          description={i.detail + (i.status === "missing" && i.feature ? ` → ${i.feature}` : "")} />
      ))}
    </DialogControlsSection>
  );
}

const have = (ok: boolean) => (ok ? t.available : t.missing);

export function Overview({ state }: { state: PluginState }) {
  const { device: d, stack: s } = state;
  const w = warnings(state);
  const modules = Object.values(state.modules);
  return (
    <DialogBody>
      {w.length > 0 && (
        <DialogControlsSection>
          {w.map((text) => <Field key={text} label={text} focusable />)}
        </DialogControlsSection>
      )}
      <LiveValues />
      <HardwareCheck />
      <DialogControlsSection>
        <DialogControlsSectionHeader>{t.device}</DialogControlsSectionHeader>
        <Field label={t.model} focusable>{d.model ? `${d.model} (${d.board})` : `${t.unsupported} (${d.board || "?"})`}</Field>
        <Field label={t.bios} focusable>{d.bios || "?"}</Field>
        <Field label={t.mcu} focusable>{d.mcu ?? t.notReported}</Field>
        <Field label={t.os} focusable>{[d.os, d.osVersion, d.osBuild && `(${d.osBuild})`].filter(Boolean).join(" ")}</Field>
        <Field label={t.kernel} focusable>{d.kernel}</Field>
      </DialogControlsSection>
      <DialogControlsSection>
        <DialogControlsSectionHeader>{t.services}</DialogControlsSectionHeader>
        <Field label={t.inputplumber} focusable>{s.inputplumber.version ?? t.notRunning}</Field>
        <Field label={t.steamosManager} focusable>{s.steamosManager.deviceModel?.join(" / ") ?? t.notRunning}</Field>
        <Field label={t.allyDriver} focusable>{have(s.hidAsusAlly)}</Field>
        <Field label={t.ledRing} focusable>{have(s.led)}</Field>
        <Field label={t.armoury} focusable>{have(s.asusArmoury)}</Field>
      </DialogControlsSection>
      <DialogControlsSection>
        <DialogControlsSectionHeader>{t.modules}</DialogControlsSectionHeader>
        {modules.length === 0 && <Field label={t.noModules} focusable />}
        {modules.map((m) => (
          <Field key={m.id} label={m.title} focusable description={stateLine(m) || undefined} />
        ))}
      </DialogControlsSection>
    </DialogBody>
  );
}
