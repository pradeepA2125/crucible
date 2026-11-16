import { DesktopUpdates } from "./DesktopUpdates";
import { DesktopPreferences } from "./DesktopPreferences";
import { DraftPersistence } from "./DraftPersistence";
import { useEffect, useRef, useState } from "react";
import { BtnPrimary } from "../components/shared/buttons";
import { NavRail } from "./NavRail";
import { OverviewSection } from "./sections/OverviewSection";
import { ProviderSection } from "./sections/ProviderSection";
import { McpSection } from "./sections/McpSection";
import { SkillsSection } from "./sections/SkillsSection";
import { AgentsSection } from "./sections/AgentsSection";
import { InstructionsSection } from "./sections/InstructionsSection";
import { SandboxSection } from "./sections/SandboxSection";
import { PoliciesSection } from "./sections/PoliciesSection";
import { VoiceSection } from "./sections/VoiceSection";
import { GodModeSection } from "./sections/GodModeSection";
import { RuntimeSection } from "./sections/RuntimeSection";
import { AppearanceSection } from "./sections/AppearanceSection";
import { isAccent, isAppearance, type Accent, type Appearance } from "../theme";
import type { SectionId, SectionProps } from "./sections/meta";
import type { SettingsOutMsg, SettingsState } from "./types";
import { vscode } from "./vscodeApi";

/**
 * SettingsApp — thin shell: NavRail + one active section in an animated
 * content pane. Data flow is unchanged: `settings/load` populates one
 * SettingsState snapshot, every mutating action posts and receives a
 * rebuilt snapshot. Sections are pure presentation over {state, busy, send}.
 */
export default function SettingsApp({ initialSection = "overview" }: { initialSection?: SectionId } = {}) {
  const [desktop,setDesktop]=useState(false);
  // Desktop only: the section exists when the app was started with god mode.
  const [godMode,setGodMode]=useState(false);
  useEffect(()=>{if(desktop)vscode.postMessage({type:"desktop/godModeSettingsRead"} as never);},[desktop]);
  const [state, setState] = useState<SettingsState | null>(null);
  const [local, setLocal] = useState<{ appearance: Appearance; accent: Accent } | null>(null);
  const [instructions, setInstructions] = useState<{ content: string; exists: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [section, setSection] = useState<SectionId>(initialSection);
  const instructionsRequested = useRef(false);

  useEffect(() => {
    const onMessage = (event: MessageEvent<SettingsOutMsg>) => {
      const msg = event.data;
      if (!msg || typeof msg !== "object") return;
      // The host broadcasts themeChanged to every panel when the setting changes
      // anywhere (a settings.json edit, the chat's settings overlay). Keep the
      // Appearance radios in step; it isn't a reply to this panel's own action,
      // so it doesn't clear `busy`.
      const raw = msg as { type?: unknown; appearance?: unknown; accent?: unknown; configuredAppearance?: unknown; host?:unknown };
      if (raw.type === "desktop/godModeSettings") { setGodMode((raw as { enabled?: unknown }).enabled === true); return; }
      if (raw.type === "themeChanged") {
        setDesktop(raw.host==="desktop");
        if (isAppearance(raw.appearance) && isAccent(raw.accent)) {
          setLocal({ appearance: isAppearance(raw.configuredAppearance) ? raw.configuredAppearance : raw.appearance, accent: raw.accent });
        }
        return;
      }
      if (!["settings/state", "settings/instructions", "settings/error", "settings/localState", "settings/navigate",
        // Sections read these themselves, but each one still answers a send() that marked the panel busy.
        "settings/sandboxState", "settings/sandboxError", "settings/agents", "settings/agentsError", "settings/models", "settings/voiceModels",
        "settings/contextTestResult", "settings/claudeModels"].includes(msg.type)) return;
      setBusy(false);
      if (msg.type === "settings/state") {
        setState(msg.state);
        setError(null);
      } else if (msg.type === "settings/instructions") {
        setInstructions({ content: msg.content, exists: msg.exists });
      } else if (msg.type === "settings/error") {
        setError(msg.message);
      } else if (msg.type === "settings/localState") {
        setLocal({ appearance: msg.appearance, accent: msg.accent });
      } else if (msg.type === "settings/navigate") {
        setSection(msg.section);
      }
    };
    window.addEventListener("message", onMessage);
    vscode.postMessage({ type: "settings/load" });
    return () => window.removeEventListener("message", onMessage);
  }, []);

  // Lazy-load AGENTS.md the first time the Instructions section opens.
  useEffect(() => {
    if (section === "instructions" && !instructionsRequested.current) {
      instructionsRequested.current = true;
      vscode.postMessage({ type: "settings/loadInstructions" });
    }
  }, [section]);

  const send: SectionProps["send"] = (msg) => {
    setBusy(true);
    setError(null);
    vscode.postMessage(msg);
  };

  if (!state && !local) {
    // A buildState failure on the host (e.g. backend unreachable) posts settings/error
    // before any state arrives. Surface it here — otherwise the panel hangs on
    // "Loading settings…" forever, since the error banner below is gated on `state`.
    if (error) {
      return (
        <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
          <p className="text-sm font-medium" style={{ color: "var(--color-red)" }}>
            Couldn’t load settings
          </p>
          <p className="max-w-[420px] text-xs text-text-3">{error}</p>
          <BtnPrimary
            onClick={() => {
              setError(null);
              vscode.postMessage({ type: "settings/load" });
            }}
          >
            Retry
          </BtnPrimary>
        </div>
      );
    }
    return <div className="p-6 text-sm text-text-3">Loading settings…</div>;
  }

  const props: SectionProps | null = state ? { state, busy, send } : null;
  const counts: Partial<Record<SectionId, number>> = {
    mcp: state?.mcp.servers.length,
    skills: state?.skills.length,
  };

  return (
    <div className="flex h-full min-h-0">
      <NavRail desktop={desktop} godMode={godMode} active={section} counts={counts} onSelect={setSection} />
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[560px] p-5">
          {error && (state || section === "appearance") && (
            <div
              className="anim-slide-down mb-4 rounded-[10px] border px-3 py-2 text-xs"
              style={{ borderColor: "var(--red-brd)", background: "var(--red-bg)", color: "var(--color-red)" }}
            >
              {error}
            </div>
          )}
          {state?.restartRequired && (
            <div
              className="anim-slide-down mb-4 flex items-center justify-between gap-3 rounded-[10px] border px-3 py-2 text-xs"
              style={{ borderColor: "var(--warning-border)", background: "var(--amber-bg)", color: "var(--color-amber)" }}
            >
              <span>Some changes require a backend restart to take effect.</span>
              <BtnPrimary disabled={busy} onClick={() => send({ type: "settings/restartBackend" })}>
                Restart backend
              </BtnPrimary>
            </div>
          )}
          {desktop && section === "voice" && <VoiceSection send={send} />}
          {desktop && godMode && section === "godMode" && <GodModeSection />}
          <div hidden={!desktop || section !== "desktop"}><DesktopPreferences hostDesktop={desktop} /></div>
          <div hidden={!desktop || section !== "updates"}><DesktopUpdates hostDesktop={desktop} /></div>
          <div hidden={!desktop || section !== "drafts"}><DraftPersistence hostDesktop={desktop} /></div>
          <div key={section} className="anim-section">
            {section === "appearance" && local && (
              <AppearanceSection appearance={local.appearance} accent={local.accent} busy={busy} send={send} />
            )}
            {section !== "appearance" && section !== "drafts" && section !== "desktop" && section !== "updates" && section !== "voice" && section !== "godMode" && !props && (
              <div className="grid justify-items-start gap-3">
                <p className="text-text-2">Can’t reach the Crucible backend, so this section can’t load.</p>
                {error && <p className="text-text-3" style={{ fontSize: "var(--fs-meta)" }}>{error}</p>}
                <BtnPrimary onClick={() => { setError(null); vscode.postMessage({ type: "settings/load" }); }}>Retry</BtnPrimary>
              </div>
            )}
            {props && section === "overview" && <OverviewSection desktop={desktop} godMode={godMode} state={props.state} onNavigate={setSection} />}
            {props && section === "provider" && <ProviderSection {...props} />}
            {props && section === "mcp" && <McpSection {...props} />}
            {props && section === "skills" && <SkillsSection {...props} />}
            {props && section === "agents" && <AgentsSection {...props} />}
            {props && section === "instructions" && (
              <InstructionsSection instructions={instructions} busy={busy} send={send} />
            )}
            {props && section === "policies" && <PoliciesSection {...props} />}
            {props && section === "sandbox" && <SandboxSection {...props} />}
            {props && section === "runtime" && <RuntimeSection {...props} />}
          </div>
        </div>
      </main>
    </div>
  );
}
