// The Armoury Crate button opens Ally Companion: the backend sees the key the button is mapped to
// (back_buttons module, keywatch.py) and sends "ac_button"; a short press opens the Quick Access panel on
// this plugin, a long press the settings page, like Command Center and Armoury Crate SE on Windows.
import { addEventListener, removeEventListener } from "@decky/api";
import { Navigation, QuickAccessTab } from "@decky/ui";
import { openPage } from "./navigation";
import { t } from "./strings";

/** Quick Access on Decky's tab with this plugin selected (B closes it, as always). */
export function openPanel(): void {
  Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky);
  try {
    window.DeckyPluginLoader?.deckyState?.setActivePlugin?.(t.title);
  } catch {
    /* the Decky tab opens on whatever plugin was last shown */
  }
}

const onPress = (ev: { action: string }) => {
  if (ev?.action === "page") openPage("overview");
  else openPanel();
};

export function startAcButton(): void {
  addEventListener<[{ action: string }]>("ac_button", onPress);
}

export function stopAcButton(): void {
  removeEventListener("ac_button", onPress);
}
