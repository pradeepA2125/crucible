import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "../components/Icon";
import { BtnPrimary } from "../components/shared/buttons";
import { AnimatedWords } from "./AnimatedWords";
import { GodModeTile } from "./GodModeTile";
import { MuteButton, type Mute } from "./MuteButton";
import type { StagePhase } from "./stageText";
import { TalkButton, type Talk } from "./TalkButton";
import type { Tile } from "./tiles";
import { useWave } from "./useWave";
import type { WaveMode } from "./wave";

export interface HistoryLine { id: string; speaker: "you" | "crucible"; text: string }
type Speaker = HistoryLine["speaker"];
export interface StageProps {
  phase: StagePhase; speaker: Speaker | null; line: string;
  /** What was said just before the line, shown as the transcript's newest entry. */
  previous: { speaker: Speaker; text: string } | null; tiles: Tile[];
  discussed: string | null; waveMode: WaveMode; history: HistoryLine[]; canLoadMore: boolean; notice: string;
  /** What god mode is doing while it works ("Listing chats in atlas…"); "" otherwise. */
  step: string;
  /** The projects were read and there are none (not merely unread yet). */
  empty: boolean;
  /** The user asked god mode to be quiet: it no longer speaks up about other chats. */
  announcementsOff: boolean;
  /** Null while there is no voice session to mute. */
  mute: Mute | null;
  /** Null unless god mode hears only while the talk key or this button is held. */
  talk: Talk | null;
  onLoadMore(): void; onType(text: string): Promise<void>; onOpenTile(id: string): void; onOpenProject(): void; onLeave(): void;
}
export const speakerName = (speaker: Speaker | null): string => (speaker === "crucible" ? "Crucible" : "You");

/** One earlier line of the conversation. The speaker is named above the first line of each
 *  run, as the current line is; later lines of the run keep the name for screen readers and
 *  copied text only. */
function TranscriptEntry({ speaker, text, named, testId }: { speaker: Speaker; text: string; named: boolean; testId: string }) {
  return <div className={`G-entry is-${speaker}${named ? " is-named" : ""}`} data-testid={testId}>
    {named
      ? <span className={`G-who${speaker === "crucible" ? " is-crucible" : ""}`} data-testid="stage-history-who">{speakerName(speaker)}</span>
      : <span className="sr-only">{speakerName(speaker)}</span>}
    <span className="sr-only">: </span>
    <p className="G-entry-text">{text}</p>
  </div>;
}

const PREVIOUS_ID = "previous";
const HISTORY_ID = "god-mode-history";

export function GodModeStage(props: StageProps) {
  const { phase, speaker, line, previous, tiles, discussed, waveMode, history, canLoadMore, notice, step, empty, announcementsOff, mute, talk,
    onLoadMore, onType, onOpenTile, onOpenProject, onLeave } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  useWave(canvas, 5, waveMode);
  const region = useRef<HTMLDivElement>(null), flow = useRef<HTMLDivElement>(null), pinned = useRef(true);
  const [draft, setDraft] = useState(""), [sending, setSending] = useState(false), [error, setError] = useState("");
  // Typing is folded into a button until wanted; voice is the main way in.
  const [typing, setTyping] = useState(false);
  const field = useRef<HTMLInputElement>(null), opener = useRef<HTMLButtonElement>(null), refocus = useRef(false);
  const muteButton = useRef<HTMLButtonElement>(null), talkButton = useRef<HTMLButtonElement>(null);
  const typingNow = useRef(typing);
  typingNow.current = typing;
  const fold = (focusButton: boolean) => { refocus.current = focusButton; setTyping(false); setError(""); };
  // The earlier exchange is folded behind its own button, as typing is: the Stage shows only
  // what was just said and the line being said now.
  const [showHistory, setShowHistory] = useState(false);
  const historyButton = useRef<HTMLButtonElement>(null);
  const showHistoryNow = useRef(showHistory);
  showHistoryNow.current = showHistory;
  const hasEarlier = history.length > 0 || canLoadMore;

  const leave = useRef(onLeave);
  leave.current = onLeave;
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        // Esc folds whatever is open first (the input, then the history); only with both
        // closed does it leave god mode.
        event.preventDefault();
        if (typingNow.current) fold(true);
        else if (showHistoryNow.current) { setShowHistory(false); historyButton.current?.focus(); }
        else leave.current();
        return;
      }
      // A printable key typed on the Stage itself opens the input with that character.
      if (typingNow.current || event.key.length !== 1 || event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return;
      const target = event.target as HTMLElement | null;
      // The keyboard button counts as the Stage: focus returns there after a send, and the
      // follow-up question must not be dropped. So does the mute button, since typing is what
      // follows muting, and the talk button; Space still presses those two.
      const isStage = target === opener.current
        || ((target === muteButton.current || target === talkButton.current) && event.key !== " ");
      if (target && target !== document.body && !isStage
        && target.closest("button, a, input, textarea, select, [contenteditable]")) return;
      event.preventDefault();
      setDraft(event.key);
      setTyping(true);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (typing) field.current?.focus();
    else if (refocus.current) { refocus.current = false; opener.current?.focus(); }
  }, [typing]);

  // The transcript fills the room between the wave and the typing control; the newest words
  // stay at its bottom unless the user scrolled up to read the earlier exchange. The whole
  // transcript is watched, not only the current line: a font that loads late re-wraps the
  // earlier lines and left the newest words a few pixels below the fold.
  useLayoutEffect(() => {
    const element = region.current, content = flow.current;
    if (!element || !content) return;
    const pin = () => { if (pinned.current) element.scrollTop = element.scrollHeight; };
    pin();
    const observer = new ResizeObserver(pin);
    observer.observe(content);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const element = region.current;
    if (element && pinned.current) element.scrollTop = element.scrollHeight;
  }, [line, previous, notice, step, history.length, showHistory]);
  // Opened with too little to scroll, the earlier page would never be asked for: ask for it
  // until the room fills or there is none left.
  useLayoutEffect(() => {
    const element = region.current;
    if (showHistory && canLoadMore && element && element.scrollHeight <= element.clientHeight) onLoadMore();
  }, [showHistory, canLoadMore, history.length]);
  const onScroll = () => {
    const element = region.current;
    if (!element) return;
    pinned.current = element.scrollHeight - element.scrollTop - element.clientHeight < 4;
    if (showHistory && element.scrollTop <= 0 && canLoadMore) onLoadMore();
  };

  const submit = async (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing || sending) return;
    const text = draft.trim();
    if (!text) return;
    setSending(true); setError("");
    try { await onType(text); setDraft(""); fold(true); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "That could not be sent."); }
    finally { setSending(false); }
  };

  const shown = showHistory ? history : [];
  const entries = previous ? [...shown, { speaker: previous.speaker, text: previous.text, id: PREVIOUS_ID }] : shown;
  // Folded, the live exchange sits in the middle of the room; open, it is pinned to the bottom
  // with the earlier lines scrolling above it.
  const centered = !showHistory;

  return <div className={`G-stage${centered ? " is-folded" : ""}`}>
    <div className="G-pill"><b>God mode</b><span className="G-phase" role="status">{phase}</span>{announcementsOff && <span className="G-quiet">Updates off</span>}<kbd>Esc to leave</kbd></div>
    <canvas ref={canvas} className="G-wave" aria-hidden="true" />
    <div ref={region} id={HISTORY_ID} className={`G-say${centered ? " is-empty" : ""}`} data-testid="stage-transcript" onScroll={onScroll}
      tabIndex={showHistory ? 0 : undefined} aria-label={showHistory ? "Conversation with God mode" : undefined}>
      <div ref={flow} className="G-flow">
        {entries.length > 0 && <div className="G-history">
          {entries.map((entry, index) => <TranscriptEntry key={entry.id} speaker={entry.speaker} text={entry.text}
            named={entries[index - 1]?.speaker !== entry.speaker}
            testId={entry.id === PREVIOUS_ID ? "stage-previous" : "stage-history-line"} />)}
        </div>}
        <div className="G-now">
          {(speaker !== null || line) && <div className={`G-who${speaker === "crucible" ? " is-crucible" : ""}`} data-testid="stage-who">{speakerName(speaker)}</div>}
          <div className="G-line" data-testid="stage-line"><AnimatedWords text={line} /></div>
          {step && <p className="G-step" data-testid="stage-step">{step}</p>}
          {notice && <p className="G-notice" role="status" data-testid="stage-notice">{notice}</p>}
        </div>
      </div>
    </div>
    <div className={`G-type${typing ? " is-open" : ""}`}>
      <div className="G-controls">
        {talk && <TalkButton ref={talkButton} {...talk} isCompact={typing} />}
        {mute && <MuteButton ref={muteButton} {...mute} />}
        {hasEarlier && <button ref={historyButton} type="button" className={`G-round${showHistory ? " is-on" : ""}`}
          aria-expanded={showHistory} aria-controls={HISTORY_ID}
          aria-label={showHistory ? "Hide earlier conversation" : "Show earlier conversation"}
          title={showHistory ? "Hide earlier conversation" : "Show earlier conversation"}
          onClick={() => setShowHistory(open => !open)}><Icon name="clock" size={16} /></button>}
        {typing
          ? <input ref={field} type="text" aria-label="Type instead" placeholder="Type instead" value={draft} disabled={sending}
              onChange={event => setDraft(event.target.value)} onKeyDown={event => { void submit(event); }}
              onBlur={() => { if (!draft.trim() && !sending) fold(false); }} />
          : <button ref={opener} type="button" className="G-round" aria-label="Type a message" title="Type a message"
              onClick={() => setTyping(true)}><Icon name="keyboard" size={16} /></button>}
      </div>
      {error && <p role="alert" className="G-type-error">{error}</p>}
    </div>
    {empty ? <div className="G-empty">
      <p>Open a project to get started</p>
      <BtnPrimary icon="folder" onClick={onOpenProject}>Open project</BtnPrimary>
    </div> : <div className="G-tiles">
      {tiles.map(tile => <GodModeTile key={tile.id} tile={tile} discussed={tile.id === discussed} onOpen={onOpenTile} />)}
    </div>}
  </div>;
}
