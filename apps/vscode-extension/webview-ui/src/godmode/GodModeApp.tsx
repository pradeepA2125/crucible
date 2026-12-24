import { useEffect, useMemo, useState } from "react";
import type { VoiceBridge } from "../desktop/voice/voiceBridge";
import { INITIAL_VOICE_STATE } from "../desktop/voice/voiceSession";
import { GodModeBar } from "./GodModeBar";
import { GodModeStage, type HistoryLine } from "./GodModeStage";
import { useGodModeClient, type Send } from "./godModeClient";
import { overlayQuiet, stageLines, stagePhase, typedAcknowledgement, type StageVoice } from "./stageText";
import { discussedProject, projectTile } from "./tiles";
import { useGodModeVoice } from "./useGodModeVoice";
import type { WaveMode } from "./wave";

/** How long the wave rests at the mockup's "after a line" level before going quiet. */
const SETTLE_MS = 2600;

export function GodModeApp({ send, bridge = window.crucibleVoice }: { send: Send; bridge?: VoiceBridge }) {
  const client = useGodModeClient(send);
  const { state, history } = client;
  // Voice starts once god mode's conversation is known and its backend can answer.
  const voice = useGodModeVoice({ bridge, threadId: state && !state.unavailable ? state.driverThreadId : null, microphone: state?.microphone ?? "open" });
  const lines = useMemo<HistoryLine[]>(() => history.map(message => ({
    id: message.id, speaker: message.role === "user" ? "you" : "crucible", text: message.text })), [history]);

  const session = voice?.state ?? INITIAL_VOICE_STATE;
  // The driver works on a request after the voice session has handed it over: the pill
  // says Thinking from the user's words until Crucible answers.
  const awaiting = !!state?.busy && voice?.said.at(-1)?.speaker === "you";
  // Until the session can hear, saying Listening loses the user's first words.
  const muted = !!voice?.active && session.microphone === "off";
  const isHold = state?.microphone === "hold";
  const stageVoice: StageVoice = voice?.active ? (muted ? "muted" : !isHold ? "on" : session.microphone === "on" ? "hold" : "starting")
    : voice && !voice.error && voice.status?.available !== false ? "starting" : "off";
  const phase = stagePhase(session, client.typing || awaiting, stageVoice);
  const live: WaveMode | null = session.capturing ? "you" : phase === "Speaking" ? "crucible" : phase === "Thinking" ? "thinking" : null;
  const [resting, setResting] = useState<"settle" | "idle">("idle");
  const [listened, setListened] = useState(false);
  // The app waits for this before it speaks up about other chats (plan 6).
  const quiet = overlayQuiet(session, client.typing) && !voice?.starting;
  useEffect(() => { send({ type: "godMode/quiet", quiet }); }, [send, quiet]);
  useEffect(() => { if (voice?.active) setListened(true); }, [voice?.active]);
  useEffect(() => {
    if (live) { setResting("settle"); return; }
    const timer = setTimeout(() => setResting("idle"), SETTLE_MS);
    return () => clearTimeout(timer);
  }, [live]);
  if (!state) return <div className="G-root" />;
  const waveMode: WaveMode = live ?? resting;

  // This session's speech is the transcript once anything was heard or said; before that
  // (and with no voice at all) it is the saved exchange with the driver.
  const spokenNow = !!voice && (voice.said.length > 0 || !!session.partial.trim());
  const current = lines.at(-1), before = lines.at(-2);
  const acknowledging = !spokenNow && !voice?.active && typedAcknowledgement(client.typing || state.screenTask, current);
  const lastSaid = voice?.said.at(-1);
  // With voice, only once nothing more is said about it: until then the user sees their own words.
  const acknowledgingInSession = !session.partial.trim() && phase !== "Thinking"
    && typedAcknowledgement(state.screenTask && !!lastSaid?.isRequest, lastSaid);
  const shown = acknowledgingInSession ? { speaker: "crucible" as const, line: "On it.", previous: lastSaid! }
    : spokenNow ? stageLines(voice!.said, session.partial)
    : voice?.active ? { speaker: null, line: "", previous: null }
    : acknowledging ? { speaker: "crucible" as const, line: "On it.", previous: current! }
    : { speaker: current?.speaker ?? null, line: current?.text ?? "", previous: before ?? null };
  const earlier = spokenNow || voice?.active ? lines : lines.slice(0, acknowledging ? -1 : -2);
  const projects = state.projects ?? [];
  const tiles = projects.map(feed => projectTile(feed, Date.now()));
  const discussed = shown.speaker === "crucible" ? discussedProject(shown.line, projects, state.discussed) : state.discussed;
  const unavailable = voice?.status && !voice.status.available
    ? `Voice is unavailable here: ${(voice.status.reason ?? "it could not start").replace(/[.\s]+$/, "")}. Type instead.` : "";
  // A session that ended after listening is not restarted behind the user's back
  // (useGodModeVoice); the host's sentence speaks of a conversation view, so god mode says what
  // the user can do instead. An error before listening (no microphone) keeps its own reason.
  const voiceEnded = listened && !!voice?.error && !voice.active && !voice.starting;
  const notice = state.unavailable || state.notice || unavailable
    || (voice?.download ? `Downloading ${voice.download.label}…` : "")
    || (voiceEnded ? "Voice stopped. Leave God mode and enter again to listen; typing still works."
      : voice?.error || (isHold && voice?.isHoldTooLong ? "That was too long. Hold again." : ""));
  const mute = voice?.active ? { muted, toggle: voice.toggleMicrophone } : null;
  const talk = voice?.active && isHold ? { isReady: session.microphone === "on", isHeld: session.holding,
    begin: voice.beginHold, send: voice.sendNow, cancel: voice.cancelHold } : null;
  const onType = (text: string) => (voice?.active ? voice.submitText(text) : client.type(text));

  return <div className="G-root">
    {state.mode === "bar"
      ? <GodModeBar speaker={shown.speaker} line={shown.line} tiles={tiles} discussed={discussed} waveMode={waveMode} mute={mute} talk={talk}
          onExpand={() => send({ type: "godMode/expand" })} />
      : <GodModeStage phase={phase} speaker={shown.speaker} line={shown.line} previous={shown.previous} tiles={tiles}
          discussed={discussed} waveMode={waveMode} history={earlier} canLoadMore={client.canLoadMore} notice={notice} step={state.step ?? ""}
          empty={state.projects !== null && state.projects.length === 0} announcementsOff={state.announcements === false} mute={mute} talk={talk}
          onLoadMore={client.loadMore} onType={onType}
          onOpenTile={projectId => send({ type: "godMode/openTile", projectId })}
          onOpenProject={() => send({ type: "godMode/openProjectPicker" })}
          onLeave={() => send({ type: "godMode/leave" })} />}
  </div>;
}
