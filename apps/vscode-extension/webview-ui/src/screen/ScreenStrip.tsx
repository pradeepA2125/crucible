import { useRef } from "react";
import { CLICK_GUARD_MS, type StripMessage } from "../../../../desktop/src/screen/messages";
import { BtnGhost, BtnPrimary } from "../components/shared/buttons";
import type { Send } from "./ScreenApp";
import { usePainted } from "./usePainted";

interface Props {
  strip: StripMessage["strip"]; countdown: StripMessage["countdown"]; revision: number; max: StripMessage["max"];
  /** Since when this content has been on screen in its place; null before that. */
  visibleSince: number | null;
  painted(width: number, height: number): void; send: Send;
}

/** What Crucible is doing on the screen, and the way to stop it. Stop is always the last thing in it
 *  and never waits: the window keeps its right edge, so Stop stays where the user aims. Cancel stands beside it, so that when a
 *  countdown ends under the pointer, a second click finds no button there. */
export function ScreenStrip({ strip, countdown, revision, max, visibleSince, painted, send }: Props) {
  const root = useRef<HTMLDivElement>(null);
  usePainted(root, painted, strip);
  // The mouse on its way to Stop is what pauses the task and brings up Continue.
  const resume = () => { if (visibleSince !== null && Date.now() - visibleSince >= CLICK_GUARD_MS) send({ type: "screen/continue", revision }); };
  return (
    <div ref={root} className={`C-strip G-text${strip.state === "driving" ? " is-driving" : ""}`} style={{ maxWidth: max.width }}>
      <span className="C-dot" data-state={strip.state} aria-hidden="true" />
      <span className="C-now" role="status">{countdown
        // Read out once, as it was when it began; only the eye follows the number.
        ? <><strong className="sr-only">{strip.title} </strong><strong aria-hidden="true">{strip.title.replace(/\d$/, "")}<span className="C-left">{countdown.left}</span></strong></>
        : <strong>{strip.title}</strong>}{strip.detail && <span className="C-step">{strip.detail}</span>}</span>
      {strip.state !== "paused" && !countdown && <span className="C-key">Esc twice</span>}
      {/* A password field ends its own pause, so there is nothing to continue. */}
      {strip.reason === "user_input" && <BtnPrimary onClick={resume}>Continue</BtnPrimary>}
      {countdown && <BtnPrimary onClick={() => send({ type: "screen/cancelCountdown", revision })}>Cancel</BtnPrimary>}
      <BtnGhost onClick={() => send({ type: "screen/stop" })}>Stop</BtnGhost>
    </div>
  );
}
