import { useEffect, useState } from "react";
import type { GodModeChoices, GodModeSettings } from "../../../../../desktop/src/god-mode-protocol";
import { BtnGhost, BtnPrimary } from "../../components/shared/buttons";
import { CardShell } from "../../components/shared/CardShell";
import { Switch } from "../../components/shared/Switch";
import { vscode } from "../../vscodeApi";
import { SectionHeader } from "../SectionHeader";
import { FIELD } from "../ui";
import { VoiceApprovalDialog } from "./VoiceApprovalDialog";

const post = (message: Record<string, unknown>) => vscode.postMessage(message as never);

/** Settings › God mode (desktop only). God mode has its own provider: a project's
 *  credentials are never given to another backend unless the user says so here. */
export function GodModeSection() {
  const [settings, setSettings] = useState<GodModeSettings>();
  const [copying, setCopying] = useState(false);
  const [isAsking, setAsking] = useState(false);
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (event.data?.type === "desktop/godModeChoices") {
        const { type: _type, ...choices } = event.data;
        setSettings(previous => previous && { ...previous, ...(choices as GodModeChoices) });
        return;
      }
      if (event.data?.type !== "desktop/godModeSettings") return;
      const { type: _type, ...next } = event.data;
      setSettings(next as GodModeSettings);
      setCopying(false);
    };
    const read = () => post({ type: "desktop/godModeSettingsRead" });
    window.addEventListener("message", receive);
    // Accessibility is granted in System Settings, so coming back to the window reads it again.
    window.addEventListener("focus", read);
    read();
    return () => {
      window.removeEventListener("message", receive);
      window.removeEventListener("focus", read);
    };
  }, []);
  const setup = () => post({ type: "desktop/godModeOpenSetup" });
  const source = settings?.copyFrom;
  // The switch shows what the app says is stored, never what was just clicked.
  const setVoiceApproval = (voiceApproval: boolean) => post({ type: "desktop/godModeSettingsChange", voiceApproval });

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
    {settings?.screenAccess === "granted" && <div className="mt-3"><CardShell icon="shield" title="Screen control: on" /></div>}
    {settings?.screenAccess === "missing" && <div className="mt-3">
      <CardShell icon="shield" iconColor="var(--warning)" title="Screen control needs Accessibility">
        <div className="grid gap-3 p-3 text-meta text-text-2">
          <p>If Crucible is already listed and switched on, select it, remove it with −, add it again, then reopen Crucible.</p>
          <div className="flex flex-wrap gap-2"><BtnPrimary onClick={() => post({ type: "desktop/godModeOpenScreenAccess" })}>Open Accessibility settings</BtnPrimary></div>
        </div>
      </CardShell>
    </div>}
    {settings && <div className="mt-3">
      <CardShell icon="waveform" title="Microphone">
        <div className="grid gap-2 px-3 pb-3 text-meta text-text-2">
          {/* Shows what the app says is stored, as the switch below does. */}
          <select className={FIELD} aria-label="Microphone" value={settings.microphone}
            onChange={event => post({ type: "desktop/godModeSettingsChange", microphone: event.target.value })}>
            <option value="open">Always listening</option>
            <option value="hold">Only while I hold ⌥ (right Option)</option>
          </select>
          {settings.microphone === "hold" && settings.screenAccess === "missing" && <p>The key works only while Crucible is in front until Accessibility is on.</p>}
          {settings.microphoneError && <p role="alert" style={{ color: "var(--danger)" }}>{settings.microphoneError}</p>}
        </div>
      </CardShell>
    </div>}
    {settings && <div className="mt-3">
      <CardShell icon="mic" title="Approve by voice" trailing={<Switch checked={settings.voiceApproval} label="Approve by voice"
        onChange={next => { if (next) setAsking(true); else setVoiceApproval(false); }} />}>
        <p className="px-3 pb-3 text-meta text-text-2">Say “send it”, “approve it” or “go for it” instead of clicking. Three seconds to cancel.</p>
        {settings.voiceApprovalError && <p role="alert" className="px-3 pb-3 text-meta" style={{ color: "var(--danger)" }}>{settings.voiceApprovalError}</p>}
      </CardShell>
    </div>}
    {isAsking && <VoiceApprovalDialog onClose={() => setAsking(false)} onAccept={() => { setAsking(false); setVoiceApproval(true); }} />}
  </div>;
}
