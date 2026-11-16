import { useEffect, useState } from "react";
import type { GodModeSettings } from "../../../../../desktop/src/god-mode-protocol";
import { BtnGhost, BtnPrimary } from "../../components/shared/buttons";
import { CardShell } from "../../components/shared/CardShell";
import { vscode } from "../../vscodeApi";
import { SectionHeader } from "../SectionHeader";

const post = (message: Record<string, unknown>) => vscode.postMessage(message as never);

/** Settings › God mode (desktop only). God mode has its own provider: a project's
 *  credentials are never given to another backend unless the user says so here. */
export function GodModeSection() {
  const [settings, setSettings] = useState<GodModeSettings>();
  const [copying, setCopying] = useState(false);
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (event.data?.type !== "desktop/godModeSettings") return;
      const { type: _type, ...next } = event.data;
      setSettings(next as GodModeSettings);
      setCopying(false);
    };
    window.addEventListener("message", receive);
    post({ type: "desktop/godModeSettingsRead" });
    return () => window.removeEventListener("message", receive);
  }, []);
  const setup = () => post({ type: "desktop/godModeOpenSetup" });
  const source = settings?.copyFrom;

  return <div>
    <SectionHeader title="God mode" description="Talk to every open project at once. God mode reads and drives your chats; it never edits files or runs commands itself." />
    <CardShell icon="target" title="Provider" subtitle="God mode's own model, separate from every project's.">
      <div className="grid gap-3 p-3 text-meta text-text-2">
        {!settings && <p role="status">Checking God mode…</p>}
        {settings && !settings.runtime && <>
          <p>Install the runtime first.</p>
          <div className="flex flex-wrap gap-2"><BtnPrimary onClick={setup}>Run Setup</BtnPrimary></div>
        </>}
        {settings?.runtime && settings.provider && <>
          <p className="text-text">{settings.provider.backend} · {settings.provider.model}</p>
          <div className="flex flex-wrap gap-2"><BtnGhost onClick={setup}>Change…</BtnGhost></div>
        </>}
        {settings?.runtime && !settings.provider && source && <>
          <p>God mode uses its own provider. Use {source.name}'s ({source.backend} · {source.model})?</p>
          <div className="flex flex-wrap gap-2">
            <BtnPrimary disabled={copying} onClick={() => { setCopying(true); post({ type: "desktop/godModeCopySetup", projectId: source.projectId }); }}>Use {source.name}'s setup</BtnPrimary>
            <BtnGhost onClick={setup}>Choose another…</BtnGhost>
          </div>
        </>}
        {settings?.runtime && !settings.provider && !source && <>
          <p>God mode uses its own provider.</p>
          <div className="flex flex-wrap gap-2"><BtnPrimary onClick={setup}>Choose a provider…</BtnPrimary></div>
        </>}
        {settings?.error && <p role="alert" style={{ color: "var(--danger)" }}>{settings.error}</p>}
      </div>
    </CardShell>
  </div>;
}
