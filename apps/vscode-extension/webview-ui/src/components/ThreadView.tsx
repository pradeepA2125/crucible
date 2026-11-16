import { CardShell } from "./shared/CardShell";
import { sealedRunningEvents } from "../transcript/sealedRunning";
import type { RegisterReviewDraft } from "../drafts/reviewDraft";
import type { DraftPort } from "../drafts/types";
import { AgentRosterCard } from "./agents/AgentRosterCard";
import { useContext, useState, useRef, useEffect, useMemo, type ReactNode } from "react";
import { TranscriptItems } from "./shared/TranscriptItems";
import { Icon } from "./Icon";
import { vscode } from "../vscodeApi";
import { EmptyState } from "./EmptyState";
import { AgentRow } from "./messages/AgentRow";
import { LiveSlot } from "./LiveSlot";
import { WorkBar } from "./WorkBar";
import { InputArea } from "./InputArea";
import { VoiceContext } from "./voice/VoiceContext";
import { VoiceLiveLines } from "./voice/VoiceLiveLines";
import { SettingsDrawer } from "./SettingsDrawer";
import { ChatSettingsOverlay } from "./ChatSettingsOverlay";
import { inputAvailability } from "../inputAvailability";
import type { SectionId } from "../settings/sections/meta";
import type { AppState, RewindPreviewView } from "../types";
import { TransientActivity } from "./activity/TransientActivity";
import { RewindDialog } from "./RewindDialog";
import { AgentsContext, type AgentsUi } from "./agents/AgentsContext";
import { AgentWindow } from "./agents/AgentWindow";
import { TeamsContext, type TeamsUi } from "./teams/TeamsContext";
import { TeamStrip } from "./teams/TeamStrip";
import { ProjectTrustStrip } from "./trust/ProjectTrustStrip";
import { TeamWindow } from "./teams/TeamWindow";

export { TranscriptItems } from "./shared/TranscriptItems";

/** Shared project receipt status also mounts before thread/history hydration. */
export function ChatAdmissionStatus({ admission }: { admission: AppState["chatAdmission"] }) {
  if (!admission) return null;
  return (<div role="status" className="mx-auto w-full max-w-[760px] px-4 py-2 text-meta text-text-2">
        <p>{admission.state === "unknown"
          ? "Receipt is unconfirmed. Your original submission is retained and has not been resent."
          : "Finishing submission…"}</p>
        {admission.state === "unknown" && <button type="button"
          disabled={admission.checking}
          className="mt-1 underline disabled:opacity-50"
          onClick={() => vscode.postMessage({ type: "checkChatReceipt" })}>
          {admission.checking ? "Checking receipt…" : "Check receipt"}
        </button>}
      </div>);
}


// Gate statuses where the workbar should be HIDDEN (user is deciding something).
const WAITING_STATUSES = new Set([
  "AWAITING_PLAN_APPROVAL",
  "AWAITING_COMMAND_DECISION",
  "AWAITING_SCOPE_DECISION",
  "AWAITING_STEP_REVIEW",
  "AWAITING_VALIDATION_DECISION",
]);

export interface InspectionPanel { id: string; label: string; content: ReactNode; close(): void; }
/** Keep open stable. render must not mount inspection bodies while hidden. */
export interface ThreadWorkspace {
  expanded?: boolean;
  visible: boolean;
  open(): void;
  render(panels: InspectionPanel[], overview: ReactNode): ReactNode;
}
interface Props {
  draftStore?: DraftPort;
  registerReviewDraft?: RegisterReviewDraft;
  chrome?: "panel" | "embedded";
  workspace?: ThreadWorkspace;
  state: AppState;
  onBack: () => void;
  dismissedErrorTaskId: string | null;
  onDismissError: (taskId: string) => void;
}

/**
 * ThreadView — the main chat view.
 *
 * Layout: header | scrollable message list | LiveSlot | WorkBar | InputArea.
 * draft state is owned here so EmptyState chips can pre-fill it.
 */
export function ThreadView({ state, onBack, dismissedErrorTaskId, onDismissError, chrome = "panel", workspace, draftStore, registerReviewDraft }: Props) {
  const historyCurrent = !state.historyState || state.historyState.phase === "current";
  const [draft, setDraft] = useState("");
  // Desktop only: the voice session's live lines end the transcript (undefined in VS Code).
  const voice = useContext(VoiceContext);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const settingsButtonRef = useRef<HTMLButtonElement>(null);
  // Chat rewind is local UI state, not app state: the draft lives here too, and the
  // dialog is transient. Driven by host messages, mirroring InputArea's promptExpanded
  // listener.
  const [rewindPreview, setRewindPreview] = useState<RewindPreviewView | null>(null);
  const [rewindMessageId, setRewindMessageId] = useState<string | null>(null);
  // Which settings section the floating popup is open at; null = closed.
  const [settingsSection, setSettingsSection] = useState<SectionId | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Sub-agent views (spec §10): rows expanded inline, and the one floating window.
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [agentWindow, setAgentWindow] = useState<{ agentId: string; siblings: string[] } | null>(null);
  // The one open team window (spec v2 §9); its tab is "board" or a member's agentId.
  const [teamWindow, setTeamWindow] = useState<{ teamId: string; tab: string } | null>(null);

  // Another thread's agents are not ours.
  useEffect(() => {
    setExpanded(new Set());
    setAgentWindow(null);
    setTeamWindow(null);
    if (!historyCurrent) { setRewindPreview(null); setRewindMessageId(null); }
  }, [state.activeThreadId, historyCurrent]);

  // The host keeps one live subscription per open agent: tell it the full set.
  const inspectionVisible = workspace?.visible ?? true;
  const teamAgent = inspectionVisible && teamWindow && teamWindow.tab !== "board" ? [teamWindow.tab] : [];
  const openAgentsKey = [...new Set([...expanded, ...(inspectionVisible && agentWindow ? [agentWindow.agentId] : []),
                                     ...teamAgent])]
    .sort().join(",");
  useEffect(() => {
    vscode.postMessage({ type: "setOpenAgents", agentIds: openAgentsKey ? openAgentsKey.split(",") : [] });
  }, [openAgentsKey]);

  const agentsUi = useMemo<AgentsUi>(() => ({
    agents: state.agents,
    views: state.agentViews,
    usage: state.threadUsage,
    expanded,
    toggleExpanded: (agentId) => setExpanded((prev) => {
      if (!historyCurrent) return prev;
      const next = new Set(prev);
      if (next.has(agentId)) next.delete(agentId);
      else next.add(agentId);
      return next;
    }),
    openWindow: (agentId, siblings) => { if (!historyCurrent) return; setAgentWindow({ agentId, siblings }); workspace?.open(); },
  }), [state.agents, state.agentViews, state.threadUsage, expanded, workspace?.open, historyCurrent]);

  const openTeamId = inspectionVisible ? teamWindow?.teamId ?? "" : "";
  useEffect(() => {
    vscode.postMessage({ type: "setOpenTeams", teamIds: openTeamId ? [openTeamId] : [] });
  }, [openTeamId]);

  useEffect(() => () => {
    vscode.postMessage({ type: "setOpenAgents", agentIds: [] });
    vscode.postMessage({ type: "setOpenTeams", teamIds: [] });
  }, []);

  const teamNames = useMemo(() => Object.fromEntries(
    Object.values(state.teams).map((t) => [t.teamId, t.name])), [state.teams]);
  const teamsUi = useMemo<TeamsUi>(() => ({
    teams: state.teams,
    views: state.teamViews,
    usage: state.threadUsage,
    openTeam: (teamId) => {
      if (!historyCurrent) return;
      // A board opened from an agent transcript becomes the foreground view.
      setAgentWindow(null);
      setTeamWindow({ teamId, tab: "board" });
      workspace?.open();
    },
  }), [state.teams, state.teamViews, state.threadUsage, workspace?.open, historyCurrent]);

  useEffect(() => {
    function onHostMessage(event: MessageEvent) {
      const m = event.data as { type?: string; preview?: RewindPreviewView; text?: string; threadId?: string };
      if (m?.type === "rewindPreviewResult" && m.preview) {
        setRewindPreview(m.preview);
      } else if (m?.type === "composerPrefill" && (!m.threadId || m.threadId === state.activeThreadId)) {
        // The rewind landed: clear the dialog and hand the message back for editing.
        setRewindPreview(null);
        setRewindMessageId(null);
        setDraft(m.text ?? "");
      }
    }
    window.addEventListener("message", onHostMessage);
    return () => window.removeEventListener("message", onHostMessage);
  }, [state.activeThreadId]);

  // UX Rule 3: navLocked while input is disabled (local SSE loop appending) OR while a
  // detached controller turn is in flight — turnActive is durable across a webview reload,
  // so the lock survives where the ephemeral inputEnabled flag would reset to true.
  const navLocked = !!state.chatAdmission || (!state.historyState?.navigationSafe && (!state.inputEnabled || state.turnActive));

  const availability = inputAvailability(state);

  // WorkBar visibility: task is running, NOT waiting on user.
  const workbarVisible =
    availability.disabled && (!state.chatAdmission || state.turnActive) &&
    !(WAITING_STATUSES.has(state.liveStatus ?? ""));

  // Filtered live error — hide if dismissed.
  const liveError =
    state.liveError && state.liveError.taskId !== dismissedErrorTaskId
      ? state.liveError
      : null;

  // Compute planVersion per plan_card message (1-indexed per task).
  // For each plan_card, planVersion = 1 + count of PRIOR plan_cards with the same taskId.
  const planVersionMap = new Map<number, number>();
  const taskPlanCounts = new Map<string, number>();
  state.messages.forEach((m, idx) => {
    if (m.type === "plan_card") {
      const tid = (m.metadata?.taskId as string) ?? m.taskId ?? "";
      const prev = taskPlanCounts.get(tid) ?? 0;
      taskPlanCounts.set(tid, prev + 1);
      planVersionMap.set(idx, prev + 1);
    }
  });

  // Finished live pills join the transcript grouping; unfinished ones belong to the transient line.
  // Memoized on the finished ids so the grouping reruns only when that set changes, not on every event.
  const liveBubble = state.streaming ?? { text: "", thinkingEntries: [], activeThinkingChunk: "", toolEvents: [] };
  const finishedKey = liveBubble.toolEvents.filter((e) => e.done).map((e) => e.id).join(",");
  const liveFinishedEvents = useMemo(
    () => liveBubble.toolEvents.filter((e) => e.done),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- finishedKey is the identity of the finished set
    [finishedKey],
  );

  // Elapsed time of the running turn. A streaming bubble re-forms after every seal (each
  // breadcrumb/diff), so keying on the bubble would reset the clock mid-turn: anchor it to the
  // turn start (turnActive false->true), falling back to the bubble start when no turn flag is set.
  const streamStartRef = useRef<number | null>(null);
  if (state.turnActive || state.streaming) {
    if (streamStartRef.current === null) streamStartRef.current = Date.now();
  } else {
    streamStartRef.current = null;
  }
  const turnRunning = state.turnActive || (!state.inputEnabled && !state.chatAdmission);
  // A breadcrumb (e.g. "Command approved") seals the bubble while its command still runs: the
  // unfinished pill then lives in a sealed message of this turn, and the line must still name it.
  const sealedRunning = useMemo(() => sealedRunningEvents(state.messages), [state.messages]);
  const transientBubble = useMemo(
    () => (sealedRunning.length ? { ...liveBubble, toolEvents: [...sealedRunning, ...liveBubble.toolEvents] } : liveBubble),
    [sealedRunning, liveBubble],
  );
  // A pending main-agent gate (not a sub-agent's or team's card) means the user, not a tool, is being waited on.
  const waitingOnGate = state.liveGates.some((g) => !g.agent && !g.team);
  // Streaming answer text is the live signal once nothing is running.
  const showTransient = !state.retryStatus && turnRunning
    && !(transientBubble.text && !transientBubble.toolEvents.some((e) => !e.done));
  const streamStartedAt = streamStartRef.current ?? Date.now();

  // Auto-scroll on new messages / streaming updates.
  // Guard: scrollIntoView is not available in jsdom (tests).
  useEffect(() => {
    bottomRef.current?.scrollIntoView?.({ behavior: "smooth" });
  }, [
    state.messages.length,
    state.streaming?.text,
    state.streaming?.toolEvents.length,
    state.streaming?.thinkingEntries.length,
    state.thinkingStatus,
    state.retryStatus?.message,
  ]);

  const activeThread = state.threads.find(
    (t) => t.threadId === state.activeThreadId,
  );
  const threadTitle = activeThread?.title ?? "Chat";

  // A voice session's live lines (words heard, an error) are content too.
  const voiceLive = !!voice && (voice.turns.length > 0 || !!voice.state.partial || !!voice.error);
  const isEmpty =
    state.messages.length === 0 &&
    !state.streaming &&
    !state.thinkingStatus &&
    !state.retryStatus &&
    !voiceLive;

  return (
    <AgentsContext.Provider value={agentsUi}>
    <TeamsContext.Provider value={teamsUi}>
    <div className="relative flex h-full overflow-hidden">
      {/* Settings drawer — squeezes the chat column (inline sibling, no overlay). */}
      {chrome === "panel" && <SettingsDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        onSelect={(section) => {
          if (document.documentElement.dataset.host === "desktop") vscode.postMessage({ type: "openSettings", section });
          else setSettingsSection(section);
          setDrawerOpen(false);
        }}
      />}

      {/* ── Chat column ── */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden" style={workspace?.expanded ? { display: "none" } : undefined}>
      {/* ── Header ── */}
      {chrome === "panel" && <div
        className="flex items-center gap-2 px-2 py-2 flex-shrink-0"
        style={{ borderBottom: "1px solid var(--color-border)" }}
      >
        {/* Settings drawer toggle (☰) — available even during a turn. */}
        <button
          type="button"
          onClick={() => setDrawerOpen((o) => !o)}
          ref={settingsButtonRef}
          aria-label="Settings menu"
          title="Settings"
          className={[
            "flex items-center justify-center w-6 h-6 rounded-control",
            "border transition-colors duration-150",
          ].join(" ")}
          style={{ color: "var(--color-text-3)", background: "transparent", borderColor: "transparent" }}
          onMouseEnter={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "var(--accent-bg)";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--accent-brd)";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-accent)";
          }}
          onMouseLeave={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "transparent";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "transparent";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-text-3)";
          }}
        >
          <Icon name="gear" size={14} />
        </button>

        {/* Memory Inspector shortcut — opens the standalone panel (crucible.openMemoryPanel),
            which already degrades gracefully if CRUCIBLE_MEMORY_ENABLED is off. */}
        <button
          type="button"
          onClick={() => vscode.postMessage({ type: "openMemoryPanel" })}
          aria-label="Memory Inspector"
          title="Memory Inspector"
          className={[
            "flex items-center justify-center w-6 h-6 rounded-control",
            "border transition-colors duration-150",
          ].join(" ")}
          style={{ color: "var(--color-text-3)", background: "transparent", borderColor: "transparent" }}
          onMouseEnter={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "var(--accent-bg)";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--accent-brd)";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-accent)";
          }}
          onMouseLeave={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "transparent";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "transparent";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-text-3)";
          }}
        >
          <Icon name="db" size={14} />
        </button>

        {/* Stop every agent in the thread (spec §4.4, §6) — shown while any runs. */}
        {state.agentsRunning > 0 && (
          <button
            type="button"
            onClick={() => vscode.postMessage({ type: "stopAllAgents" })}
            aria-label="Stop all agents"
            title="Stop all agents"
            className="flex items-center justify-center w-6 h-6 rounded-control border transition-colors duration-150"
            style={{ color: "var(--color-red)", background: "transparent", borderColor: "transparent" }}
          >
            <Icon name="stop" size={14} />
          </button>
        )}

        {/* AXON dependency space — 3D knowledge-graph panel (crucible.openGraphPanel);
            degrades to an empty state when no index snapshot exists. */}
        <button
          type="button"
          onClick={() => vscode.postMessage({ type: "openGraphPanel" })}
          aria-label="Dependency Space"
          title="Dependency Space"
          className={[
            "flex items-center justify-center w-6 h-6 rounded-control",
            "border transition-colors duration-150",
          ].join(" ")}
          style={{ color: "var(--color-text-3)", background: "transparent", borderColor: "transparent" }}
          onMouseEnter={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "var(--accent-bg)";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "var(--accent-brd)";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-accent)";
          }}
          onMouseLeave={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background = "transparent";
            (e.currentTarget as HTMLButtonElement).style.borderColor = "transparent";
            (e.currentTarget as HTMLButtonElement).style.color = "var(--color-text-3)";
          }}
        >
          <Icon name="orbit" size={14} />
        </button>

        {/* Back button */}
        <button
          type="button"
          onClick={() => { if (!navLocked) onBack(); }}
          disabled={navLocked}
          title={navLocked ? "A turn is in progress" : undefined}
          aria-label="Back to history"
          className={[
            "flex items-center justify-center w-6 h-6 rounded-control",
            "border transition-colors duration-150",
            "disabled:opacity-40 disabled:cursor-not-allowed",
          ].join(" ")}
          style={{
            color: "var(--color-accent)",
            background: "transparent",
            borderColor: "transparent",
          }}
          onMouseEnter={(e) => {
            if (!navLocked) {
              (e.currentTarget as HTMLButtonElement).style.background =
                "var(--accent-bg)";
              (e.currentTarget as HTMLButtonElement).style.borderColor =
                "var(--accent-brd)";
            }
          }}
          onMouseLeave={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background =
              "transparent";
            (e.currentTarget as HTMLButtonElement).style.borderColor =
              "transparent";
          }}
        >
          <Icon name="chev-l" size={14} />
        </button>

        {/* Thread title */}
        <span className="flex-1 min-w-0 truncate text-meta text-text-2">
          {threadTitle}
        </span>

        {/* New chat button */}
        <button
          type="button"
          onClick={() => { if (!navLocked) vscode.postMessage({ type: "newChat" }); }}
          disabled={navLocked}
          title={navLocked ? "A turn is in progress" : undefined}
          aria-label="New chat"
          className={[
            "flex items-center justify-center w-6 h-6 rounded-control",
            "border transition-colors duration-150",
            "disabled:opacity-40 disabled:cursor-not-allowed",
          ].join(" ")}
          style={{
            color: "var(--color-text-3)",
            background: "transparent",
            borderColor: "transparent",
          }}
          onMouseEnter={(e) => {
            if (!navLocked) {
              (e.currentTarget as HTMLButtonElement).style.background =
                "var(--accent-bg)";
              (e.currentTarget as HTMLButtonElement).style.borderColor =
                "var(--accent-brd)";
              (e.currentTarget as HTMLButtonElement).style.color =
                "var(--color-accent)";
            }
          }}
          onMouseLeave={(e) => {
            (e.currentTarget as HTMLButtonElement).style.background =
              "transparent";
            (e.currentTarget as HTMLButtonElement).style.borderColor =
              "transparent";
            (e.currentTarget as HTMLButtonElement).style.color =
              "var(--color-text-3)";
          }}
        >
          <Icon name="plus" size={13} />
        </button>
      </div>}

      {/* ── Message list ──
          [&>*]:flex-shrink-0 is load-bearing: children with overflow-hidden
          (diff/plan/review cards) have a flex automatic minimum size of ZERO,
          so once the list overflows they silently collapse to a border line
          while plain text rows keep their height. */}
      <div className="flex-1 overflow-y-auto pt-6 pb-8 [&>*]:flex-shrink-0">
        <div data-testid="transcript-column" className="mx-auto flex w-full max-w-[760px] flex-col gap-6 px-4 [&>*]:flex-shrink-0">
        {isEmpty ? (
          historyCurrent ? <EmptyState onPick={setDraft} /> : <div className="min-h-[8rem]" aria-busy={state.historyState?.phase === "loading"} />
        ) : (
          <>
            <TranscriptItems readOnly={!historyCurrent} recordEditSources key={state.activeThreadId} messages={state.messages} turnActive={state.turnActive} turnRunning={turnRunning}
              queuedIds={state.queuedIds} planVersions={planVersionMap} onRewindRequest={historyCurrent ? setRewindMessageId : undefined}
              streamingToolEvents={liveFinishedEvents}
              renderWorkTail={state.retryStatus || showTransient ? () => (
                <>
                  {/* Retry-status bubble — takes precedence over both the thinking
                      status line and the streaming bubble below while a retry is
                      in flight. Ephemeral: never appended to thinkingEntries, no
                      trace left once it clears (see design spec). */}
                  {state.retryStatus && (
                    <div
                      className="flex items-center gap-2 text-caption"
                      style={{ color: "var(--color-text-3)", animation: "pulse 1.5s ease-in-out infinite" }}
                    >
                      <span
                        className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                        style={{ background: "var(--color-accent)" }}
                        aria-hidden="true"
                      />
                      {state.retryStatus.message}
                    </div>
                  )}

                  {/* Transient line (hidden while a retry is in flight — resumes once it clears) */}
                  {showTransient && (
                    <TransientActivity bubble={transientBubble} startedAt={streamStartedAt}
                      fallback={state.thinkingStatus} waiting={waitingOnGate} />
                  )}
                </>
              ) : undefined}
              renderTail={() => <>
                {!state.retryStatus && state.streaming?.text && (
                  <AgentRow content={state.streaming.text} streaming hideThinkingBlock />
                )}
                {voice && <VoiceLiveLines voice={voice} />}
              </>} />
          </>
        )}

        {/* Scroll anchor */}
        <div ref={bottomRef} />
        </div>
      </div>

      <ChatAdmissionStatus admission={state.chatAdmission} />
      {state.historyState && (state.historyState.phase !== "current" || state.historyState.notice) && (
        <div role="status" className="mx-auto w-full max-w-[760px] px-4 py-2 text-caption text-text-2">
          {state.historyState.phase === "current" ? state.historyState.notice
            : state.historyState.cached ? "Showing saved history. Reconnecting…"
            : state.historyState.phase === "unavailable" ? "Conversation history is unavailable. Retrying…" : "Loading saved history…"}
        </div>
      )}

      {/* ── Pinned bottom section ── */}
      {(!state.historyState || state.historyState.phase === "current") && <LiveSlot
        threadId={state.activeThreadId} draftStore={draftStore}
        liveGates={state.liveGates}
        livePlan={state.livePlan}
        liveReview={state.liveReview}
        liveError={liveError}
        liveTodos={state.liveTodos}
        providerAccess={state.providerAccess}
        liveSessions={state.liveSessions}
        sessionTranscripts={state.sessionTranscripts}
        onExpandSession={(sessionId) => vscode.postMessage({ type: "fetchSessionTranscript", sessionId })}
        onDismissError={() => state.liveError && onDismissError(state.liveError.taskId)}
      />}

      {historyCurrent && <ProjectTrustStrip />}
      {/* Tagged here, not in TeamStrip: the workspace overview renders the strip too (below), and
          only this copy sits above the composer for god mode's Bar to clear. */}
      {historyCurrent && <div data-composer-stack="" className="flex-shrink-0"><TeamStrip /></div>}

      <div data-testid="workbar-column" data-composer-stack="" className="mx-auto min-w-0 w-full max-w-[760px] px-4 flex-shrink-0">
        <WorkBar
          workbar={state.workbar}
          liveStatus={state.liveStatus}
          thinkingStatus={state.thinkingStatus}
          tokenProgress={state.tokenProgress}
          visible={workbarVisible}
        />
      </div>

      <div className="mx-auto w-full max-w-[760px] px-4 pb-3 pt-2 flex-shrink-0">
        <InputArea
          draftStore={draftStore}
          registerReviewDraft={registerReviewDraft}
          threadId={state.activeThreadId}
          availability={availability}
          draft={draft}
          onDraftChange={setDraft}
          approval={state.approval}
          planMode={state.planMode}
          stepReview={state.stepReview}
          threadUsage={state.threadUsage}
          contextUsage={state.contextUsage}
          contextUsageStale={state.contextUsageStale}
          teamNames={teamNames}
        />
      </div>
      </div>

      {/* Floating settings popup — over the whole chat, opened at the picked section. */}
      {settingsSection !== null && (
        <ChatSettingsOverlay returnTo={settingsButtonRef} section={settingsSection} onClose={() => setSettingsSection(null)} />
      )}

      {/* Confirm gate for a permanent rewind. */}
      {rewindPreview !== null && (
        <RewindDialog
          preview={rewindPreview}
          onCancel={() => {
            setRewindPreview(null);
            setRewindMessageId(null);
          }}
          onConfirm={() => {
            if (rewindMessageId) {
              vscode.postMessage({ type: "rewindConfirm", messageId: rewindMessageId });
            }
            setRewindPreview(null);
          }}
          onStopAllAgents={() => {
            vscode.postMessage({ type: "stopAllAgents" });
            // Ask again: the dialog clears its refusal once the agents have stopped.
            if (rewindMessageId) {
              vscode.postMessage({ type: "rewindPreview", messageId: rewindMessageId });
            }
          }}
        />
      )}

      {workspace?.render([
        ...(historyCurrent && agentWindow ? [{ id: `agent:${agentWindow.agentId}`, label: state.agents[agentWindow.agentId]?.label ?? "Agent", close: () => setAgentWindow(null),
          content: <AgentWindow presentation="embedded" agentId={agentWindow.agentId} siblings={agentWindow.siblings}
            onSwitch={agentId => setAgentWindow({ ...agentWindow, agentId })} onClose={() => setAgentWindow(null)} /> }] : []),
        ...(historyCurrent && teamWindow ? [{ id: `team:${teamWindow.teamId}`, label: state.teams[teamWindow.teamId]?.name ?? "Team", close: () => setTeamWindow(null),
          content: <TeamWindow presentation="embedded" teamId={teamWindow.teamId} tab={teamWindow.tab}
            onTab={tab => setTeamWindow({ ...teamWindow, tab })} onClose={() => setTeamWindow(null)} /> }] : []),
      ], <div className="desktop-agents-overview min-h-0 overflow-y-auto p-3"><header className="desktop-agents-heading"><h2>Agents and teams</h2><p>Inspect the same agent and team activity shown in your conversation.</p></header>
        {historyCurrent && Object.keys(state.agents).length > 0 ? <AgentRosterCard agentIds={Object.keys(state.agents)} />
          : <CardShell icon="fork" title={historyCurrent?"No agents to inspect":"Saved activity"}><p className="desktop-agents-empty">{historyCurrent?"Open an agent or team from the conversation to inspect its live activity here.":"Reconnect this conversation to inspect current agent and team activity."}</p></CardShell>}
        {historyCurrent && <TeamStrip />}
      </div>)}

      {!workspace && historyCurrent && teamWindow !== null && (
        <TeamWindow
          teamId={teamWindow.teamId}
          tab={teamWindow.tab}
          onTab={(tab) => setTeamWindow({ ...teamWindow, tab })}
          onClose={() => setTeamWindow(null)}
        />
      )}

      {/* Children opened from a team member sit above the retained team board.
          DOM order matches paint order and the shared modal focus handler. */}
      {!workspace && historyCurrent && agentWindow !== null && (
        <AgentWindow
          agentId={agentWindow.agentId}
          siblings={agentWindow.siblings}
          onSwitch={(agentId) => setAgentWindow({ ...agentWindow, agentId })}
          onClose={() => setAgentWindow(null)}
        />
      )}
    </div>
    </TeamsContext.Provider>
    </AgentsContext.Provider>
  );
}
