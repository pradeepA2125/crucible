import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { CLICK_GUARD_MS, MAX_CHANGE_CHARS, type CardMessage } from "../../../../desktop/src/screen/messages";
import { Icon, type IconName } from "../components/Icon";
import { BtnDanger, BtnGhost, BtnPrimary } from "../components/shared/buttons";
import type { Send } from "./ScreenApp";
import { usePainted } from "./usePainted";

type Card = NonNullable<CardMessage["card"]>;
interface Props {
  card: Card; countdown: CardMessage["countdown"];
  /** Spoken words can approve this card now. */
  voice: boolean;
  /** Words are heard only while the talk key is held. */
  isHoldToTalk: boolean;
  /** Somebody hears what is said. */
  isListening: boolean;
  /** Nobody could tell what the last answer meant. */
  hasMissed: boolean;
  /** How long the approving button is disabled, from when the card is visible. */
  approveInMs: number;
  revision: number; max: CardMessage["max"];
  /** Since when the window has been on screen in its place; null before that. */
  visibleSince: number | null;
  painted(width: number, height: number): void;
  send: Send;
}

const iconFor = (kind: Card["kind"]): IconName => kind === "send" ? "send" : kind === "delete" ? "trash" : "warn";
/** The click that doesn't wait for the countdown, which there never is for buying. */
const NOW: Record<Card["kind"], string> = { send: "Send now", delete: "Delete now", replace: "Replace now", share: "Share now", other: "Go on now", buy: "" };
function hintFor({ kind, needs_click: needsClick }: Card, voice: boolean, isHoldToTalk: boolean, isListening: boolean, hasMissed: boolean): string {
  if (!isListening) return kind === "send" ? "Only a click sends it, or use Change…" : "Only a click approves this.";
  const say = isHoldToTalk ? "hold ⌥ and say" : "say";
  if (hasMissed) return `I didn’t catch that. Click, or ${say} it again.`;
  if (voice && !needsClick) return `Click, or ${say} yes or no.`;
  return kind === "send" ? `Only a click sends it. You can still ${say} “stop”, or use Change…`
    : `Only a click approves this. You can still ${say} “stop”.`;
}
const countdownHint = (phrase: string, isHoldToTalk: boolean) =>
  `Heard “${phrase}”. ${isHoldToTalk ? "Hold ⌥ and say “stop”, or click Cancel," : "Say “stop” or click Cancel"} if that wasn’t you.`;
const isPressKey = (event: KeyboardEvent) => event.key === "Enter" || event.key === " ";
/** Only a click may answer the question, never a key pressed for the app underneath. */
const ignorePressKeys = (event: KeyboardEvent) => { if (isPressKey(event)) event.preventDefault(); };

/** One label with room for the other, so the button and the one beside it stay where they are. */
const either = (label: string, other: string) => <span className="C-swap"><span data-was aria-hidden="true">{other}</span><span>{label}</span></span>;

/** The question before something that can't be taken back. All its text comes from other apps. */
export function ScreenCard({ card, countdown, voice, isHoldToTalk, isListening, hasMissed, approveInMs, revision, max, visibleSince, painted, send }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const [isEditing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [isSent, setSent] = useState(false);
  const [isHeld, setHeld] = useState(approveInMs > 0);
  // Refs, because a second click can come before React has rendered the first.
  const waitsFrom = useRef<number | null>(visibleSince);
  const isAnswered = useRef(false);
  usePainted(root, painted, isEditing);
  useEffect(() => { waitsFrom.current = visibleSince; isAnswered.current = false; setSent(false); }, [visibleSince]);

  // Once: "Change…" and Back show the card again, and the wait goes on meanwhile.
  const hasBeenVisible = visibleSince !== null;
  useEffect(() => {
    if (!hasBeenVisible) return;
    const timer = setTimeout(() => { setHeld(false); }, approveInMs);
    return () => clearTimeout(timer);
  }, [hasBeenVisible, approveInMs]);

  const canClick = () => !isAnswered.current && waitsFrom.current !== null && Date.now() - waitsFrom.current >= CLICK_GUARD_MS;
  const answer = (message: Record<string, unknown>) => {
    if (!canClick()) return;
    isAnswered.current = true;
    setSent(true);
    send({ ...message, revision });
  };
  const edit = (open: boolean) => {
    // Other buttons take the place of the ones just clicked. After closing, the app says when it is back.
    waitsFrom.current = open ? Date.now() : null;
    setEditing(open);
    send({ type: "screen/editing", revision, open });
  };
  const update = () => { if (text.trim()) answer({ type: "screen/change", text: text.trim() }); };

  // Either way something of the user's is lost.
  const isLosing = card.kind === "delete" || card.kind === "replace";
  const danger = isLosing ? " C-delete" : "";
  const Approve = isLosing ? BtnDanger : BtnPrimary;
  const Now = isLosing ? BtnDanger : BtnGhost;
  // Where the facts and the quote don't say what this is about, the question has to stay.
  const keepsQuestion = countdown !== null && (card.kind === "other" || card.content.length === 0);
  const isList = card.kind === "delete" || card.content.length > 1;
  return (
    <div ref={root} role="dialog" aria-labelledby="C-title" className="C-card G-text" style={{ width: max.width, maxHeight: max.height }}>
      <h1 id="C-title" className="C-title" data-kind={card.kind}>
        {!isEditing && <Icon name={iconFor(card.kind)} size={16} />}
        {countdown
          // Read out as it was when it began; only the eye follows the number.
          ? <span><span className="sr-only">{countdown.doing} in 3…</span>
            <span aria-hidden="true">{countdown.doing} in <span className="C-left">{countdown.left}</span>…</span></span>
          : <span>{isEditing ? "What should change?" : card.title}</span>}
      </h1>
      <div className="C-body">
        {keepsQuestion && <p className="C-note C-about">{card.title}</p>}
        {!isEditing && card.note && <p className="C-note">{card.note}</p>}
        {!isEditing && card.facts.length > 0 && <dl className="C-facts">
          {card.facts.map(([label, value], index) => <div key={index}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>}
        {card.content.length > 0 && (isList
          ? <ul className="C-quote">{card.content.map((item, index) => <li key={index}>{item}</li>)}</ul>
          : <div className="C-quote">{card.content[0]}</div>)}
        {isEditing && <input autoFocus className="C-input" aria-label="What to change" placeholder="Type it here" maxLength={MAX_CHANGE_CHARS} value={text}
          onChange={event => setText(event.target.value)}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return;
            if (event.key === "Enter") update();
            else if (event.key === "Escape" && !isAnswered.current) edit(false);
          }} />}
      </div>
      {isEditing
        ? <div className="C-actions">
          <BtnPrimary disabled={isSent || !text.trim()} onClick={update}>Update</BtnPrimary>
          <BtnGhost disabled={isSent} onClick={() => { if (canClick()) edit(false); }}>Back</BtnGhost>
        </div>
        : <>
          <div className="C-actions" onKeyDown={ignorePressKeys} onKeyUp={ignorePressKeys}>
            {countdown ? <>
              {/* Cancel and the refusal never wait: a lost click would let it happen. */}
              <BtnPrimary disabled={isSent} onClick={() => send({ type: "screen/cancelCountdown", revision })}>{either("Cancel", card.approve)}</BtnPrimary>
              <BtnGhost disabled={isSent} onClick={() => send({ type: "screen/reject", revision })}>{card.reject}</BtnGhost>
              <Now disabled={isSent} className={`C-change${danger}`} onClick={() => answer({ type: "screen/approveNow" })}>{NOW[card.kind]}</Now>
            </> : <>
              <Approve disabled={isSent || isHeld} className={danger} onClick={() => answer({ type: "screen/approve" })}>
                {card.needs_click ? card.approve : either(card.approve, "Cancel")}
              </Approve>
              <BtnGhost disabled={isSent} onClick={() => answer({ type: "screen/reject" })}>{card.reject}</BtnGhost>
              {card.kind === "send" && <BtnGhost disabled={isSent} className="C-change" onClick={() => { if (canClick()) edit(true); }}>Change…</BtnGhost>}
            </>}
          </div>
          <p className={`C-hint${voice ? " is-voice" : ""}`}>{countdown ? countdownHint(countdown.phrase, isHoldToTalk) : hintFor(card, voice, isHoldToTalk, isListening, hasMissed)}</p>
        </>}
    </div>
  );
}
