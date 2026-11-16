import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { BtnPrimary } from "../components/shared/buttons";
import { AnimatedWords } from "./AnimatedWords";
import { GodModeTile } from "./GodModeTile";
import type { StagePhase } from "./stageText";
import type { Tile } from "./tiles";
import { useWave } from "./useWave";
import type { WaveMode } from "./wave";

export interface HistoryLine { id: string; speaker: "you" | "crucible"; text: string }
export interface StageProps {
  phase: StagePhase; speaker: "you" | "crucible" | null; line: string; previous: string; tiles: Tile[];
  discussed: string | null; waveMode: WaveMode; history: HistoryLine[]; canLoadMore: boolean; notice: string;
  /** The projects were read and there are none (not merely unread yet). */
  empty: boolean;
  /** The user asked god mode to be quiet: it no longer speaks up about other chats. */
  announcementsOff: boolean;
  onLoadMore(): void; onType(text: string): Promise<void>; onOpenTile(id: string): void; onOpenProject(): void; onLeave(): void;
}
export const speakerName = (speaker: "you" | "crucible" | null): string => (speaker === "crucible" ? "Crucible" : "You");

export function GodModeStage(props: StageProps) {
  const { phase, speaker, line, previous, tiles, discussed, waveMode, history, canLoadMore, notice, empty, announcementsOff, onLoadMore, onType,
    onOpenTile, onOpenProject, onLeave } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  useWave(canvas, 5, waveMode);
  const region = useRef<HTMLDivElement>(null), now = useRef<HTMLDivElement>(null), pinned = useRef(true);
  const [draft, setDraft] = useState(""), [sending, setSending] = useState(false), [error, setError] = useState("");

  const leave = useRef(onLeave);
  leave.current = onLeave;
  useEffect(() => {
    const onKey = (event: globalThis.KeyboardEvent) => { if (event.key === "Escape") { event.preventDefault(); leave.current(); } };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // As in the mockup, the transcript is as tall as what is being said now (118px at least);
  // the earlier exchange sits above it, out of view until the user scrolls up.
  useLayoutEffect(() => {
    const element = region.current, current = now.current;
    if (!element || !current) return;
    const fit = () => {
      element.style.maxHeight = `${Math.max(118, current.offsetHeight)}px`;
      if (pinned.current) element.scrollTop = element.scrollHeight;
    };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(current);
    return () => observer.disconnect();
  }, []);
  // The newest words stay in view unless the user scrolled up to read the earlier exchange.
  useLayoutEffect(() => {
    const element = region.current;
    if (element && pinned.current) element.scrollTop = element.scrollHeight;
  }, [line, previous, notice, history.length]);
  const onScroll = () => {
    const element = region.current;
    if (!element) return;
    pinned.current = element.scrollHeight - element.scrollTop - element.clientHeight < 4;
    if (element.scrollTop <= 0 && canLoadMore) onLoadMore();
  };

  const submit = async (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing || sending) return;
    const text = draft.trim();
    if (!text) return;
    setSending(true); setError("");
    try { await onType(text); setDraft(""); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "That could not be sent."); }
    finally { setSending(false); }
  };

  return <div className="G-stage">
    <div className="G-pill"><b>God mode</b><span className="G-phase" role="status">{phase}</span>{announcementsOff && <span className="G-quiet">Updates off</span>}<kbd>Esc to leave</kbd></div>
    <canvas ref={canvas} className="G-wave" aria-hidden="true" />
    <div ref={region} className="G-say" data-testid="stage-transcript" onScroll={onScroll} tabIndex={history.length ? 0 : undefined}
      aria-label={history.length ? "Conversation with God mode" : undefined}>
      {history.length > 0 && <div className="G-history">
        {history.map(entry => <div key={entry.id} className="G-prev" data-testid="stage-history-line">{speakerName(entry.speaker)}: {entry.text}</div>)}
      </div>}
      <div ref={now} className="G-now">
        <div className="G-prev" data-testid="stage-previous">{previous}</div>
        <div className={`G-who${speaker === "crucible" ? " is-crucible" : ""}`} data-testid="stage-who">{speakerName(speaker)}</div>
        <div className="G-line" data-testid="stage-line"><AnimatedWords text={line} /></div>
        {notice && <p className="G-notice" role="status" data-testid="stage-notice">{notice}</p>}
      </div>
    </div>
    <div className="G-type">
      <input type="text" aria-label="Type instead" placeholder="Type instead" value={draft} disabled={sending}
        onChange={event => setDraft(event.target.value)} onKeyDown={event => { void submit(event); }} />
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
