import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { CLICK_GUARD_MS, COUNTING, MAX_CHANGE_CHARS, type CardMessage } from "../../../../desktop/src/screen/messages";
import { Icon, type IconName } from "../components/Icon";
import { BtnDanger, BtnGhost, BtnPrimary } from "../components/shared/buttons";
import type { Send } from "./ScreenApp";
import { usePainted } from "./usePainted";

type Card = NonNullable<CardMessage["card"]>;
interface Props {
  card: Card; countdown: CardMessage["countdown"];
  /** This card can be approved by voice. */
  voice: boolean;
  revision: number; max: CardMessage["max"];
  /** Since when the window has been on screen in its place; null before that. */
  visibleSince: number | null;
  painted(width: number, height: number): void;
  send: Send;
}

const iconFor = (kind: Card["kind"]): IconName => kind === "send" ? "send" : kind === "delete" ? "trash" : "warn";
/** The click that doesn't wait for the countdown, which there never is for buying. */
const NOW: Record<Card["kind"], string> = { send: "Send now", delete: "Delete now", share: "Share now", other: "Go on now", buy: "" };
function hintFor(kind: Card["kind"], voice: boolean): string {
  if (kind === "send") return voice ? "Click Send, or say “send it”, “approve it” or “go for it”. You can also say what to change."
    : "Only a click sends it. You can still say “stop”, or use Change…";
  return voice && kind !== "buy" ? "Click, or say “approve it” or “go for it”." : "Only a click approves this. You can still say “stop”.";
}
const isPressKey = (event: KeyboardEvent) => event.key === "Enter" || event.key === " ";
/** Only a click may answer the question, never a key pressed for the app underneath. */
const ignorePressKeys = (event: KeyboardEvent) => { if (isPressKey(event)) event.preventDefault(); };

/** The question before something that can't be taken back. All its text comes from other apps. */
export function ScreenCard({ card, countdown, voice, revision, max, visibleSince, painted, send }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const [isEditing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [isSent, setSent] = useState(false);
  // Refs, because a second click can come before React has rendered the first.
  const waitsFrom = useRef<number | null>(visibleSince);
  const isAnswered = useRef(false);
  usePainted(root, painted, isEditing);
  useEffect(() => { waitsFrom.current = visibleSince; isAnswered.current = false; setSent(false); }, [visibleSince]);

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

  const Approve = card.kind === "delete" ? BtnDanger : BtnPrimary;
  const Now = card.kind === "delete" ? BtnDanger : BtnGhost;
  const isList = card.kind === "delete" || card.content.length > 1;
  return (
    <div ref={root} role="dialog" aria-labelledby="C-title" className="C-card G-text" style={{ width: max.width, maxHeight: max.height }}>
      <h1 id="C-title" className="C-title" data-kind={card.kind}>
        {!isEditing && <Icon name={iconFor(card.kind)} size={16} />}
        {countdown
          // The title it replaces keeps its room, so the card and its buttons stay where they are.
          ? <span className="C-swap"><span data-was aria-hidden="true">{card.title}</span><span className="sr-only">{COUNTING[card.kind]} in 3…</span>
            <span aria-hidden="true">{COUNTING[card.kind]} in <span className="C-left">{countdown.left}</span>…</span></span>
          : <span>{isEditing ? "What should change?" : card.title}</span>}
      </h1>
      <div className="C-body">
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
          {countdown ? <div className="C-actions" onKeyDown={ignorePressKeys} onKeyUp={ignorePressKeys}>
            {/* Cancel and the refusal never wait: a lost click would let it happen. */}
            <BtnPrimary disabled={isSent} onClick={() => send({ type: "screen/cancelCountdown", revision })}>
              <span className="C-swap"><span data-was aria-hidden="true">{card.approve}</span><span>Cancel</span></span>
            </BtnPrimary>
            <Now disabled={isSent} className={card.kind === "delete" ? "C-delete" : ""} onClick={() => answer({ type: "screen/approveNow" })}>{NOW[card.kind]}</Now>
            <BtnGhost disabled={isSent} className="C-change" onClick={() => send({ type: "screen/reject", revision })}>{card.reject}</BtnGhost>
          </div>
          : <div className="C-actions" onKeyDown={ignorePressKeys} onKeyUp={ignorePressKeys}>
            <Approve disabled={isSent} className={card.kind === "delete" ? "C-delete" : ""} onClick={() => answer({ type: "screen/approve" })}>{card.approve}</Approve>
            <BtnGhost disabled={isSent} onClick={() => answer({ type: "screen/reject" })}>{card.reject}</BtnGhost>
            {card.kind === "send" && <BtnGhost disabled={isSent} className="C-change" onClick={() => { if (canClick()) edit(true); }}>Change…</BtnGhost>}
          </div>}
          <p className={`C-hint${voice ? " is-voice" : ""}`}>{countdown ? `Heard “${countdown.phrase}”. Say “stop” or click Cancel if that wasn’t you.` : hintFor(card.kind, voice)}</p>
        </>}
    </div>
  );
}
