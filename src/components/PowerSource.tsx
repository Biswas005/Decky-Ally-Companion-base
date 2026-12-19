// The switch for separate battery and charger settings, and which of the two the controls edit.
// Shown at the top of the panel and of the Power, Lighting and Controller pages.
import { DropdownItem, PanelSectionRow, ToggleField } from "@decky/ui";
import type { ReactElement } from "react";
import { chooseSource, SOURCE_LABEL, useEditSource } from "../powerScope";
import { mod, useModule } from "../store";
import type { PowerSource } from "../types";

export function PowerSourceRows({ panel = false }: { panel?: boolean }) {
  const prof = useModule("profiles");
  const { source, current, split } = useEditSource();
  if (!prof) return null;
  const wrap = (node: ReactElement) => (panel ? <PanelSectionRow>{node}</PanelSectionRow> : node);
  const now = current === "ac" ? "on charger" : "on battery";
  return (
    <>
      {wrap(
        <ToggleField label="Separate settings for battery and charger" checked={split}
          description={split
            ? `Now ${now}. Mode, TDP, CPU, display, lighting and vibration keep their own values for each and switch when you plug in or unplug.`
            : "One set of settings for both."}
          onChange={(on) => void mod.action("profiles", "set_power_split", { on })} />,
      )}
      {split && wrap(
        <DropdownItem label="Edit settings for"
          rgOptions={(["battery", "ac"] as PowerSource[]).map((s) => ({ data: s, label: SOURCE_LABEL[s] + (s === current ? " (now)" : "") }))}
          selectedOption={source}
          description={source !== current ? "These apply when you " + (source === "ac" ? "plug in." : "unplug.") : undefined}
          onChange={(o) => chooseSource(o.data === current ? null : o.data)} />,
      )}
    </>
  );
}
