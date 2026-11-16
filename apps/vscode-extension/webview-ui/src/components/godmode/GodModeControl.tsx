import { useContext, useId } from "react";
import { Icon } from "../Icon";
import { vscode } from "../../vscodeApi";
import { GodModeContext } from "./GodModeContext";

/** The composer's way into god mode (desktop only). Not set up yet: it says why and opens
 *  Settings › God mode instead. */
export function GodModeControl() {
  const god = useContext(GodModeContext), reasonId = useId();
  if (!god) return null;
  const reason = god.available ? "" : god.reason;
  return <>
    <button type="button" aria-label="God mode" aria-pressed={god.mode !== "off"} aria-describedby={reason ? reasonId : undefined}
      title={reason || "Talk to every project at once"}
      onClick={() => { if (god.available) god.enter(); else vscode.postMessage({ type: "openSettings", section: "godMode" }); }}
      className="flex h-7 shrink-0 items-center gap-1 rounded-control px-1.5 text-meta hover:bg-surface-2"
      style={{ color: "var(--accent)", background: god.mode !== "off" ? "var(--accent-bg)" : undefined }}>
      <Icon name="target" size={13} />God mode
    </button>
    {reason && <span id={reasonId} className="sr-only">{reason}</span>}
  </>;
}
