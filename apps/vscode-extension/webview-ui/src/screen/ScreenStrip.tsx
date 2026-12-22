import { useRef } from "react";
import { CLICK_GUARD_MS, type StripMessage } from "../../../../desktop/src/screen/messages";
import { BtnGhost, BtnPrimary } from "../components/shared/buttons";
import type { Send } from "./ScreenApp";
import { usePainted } from "./usePainted";

interface Props {
  strip: StripMessage["strip"]; revision: number; max: StripMessage["max"];
  /** Since when this content has been on screen in its place; null before that. */
  visibleSince: number | null;
  painted(width: number, height: number): void; send: Send;
}

/** What Crucible is doing on the screen, and the way to stop it. Stop is always the last thing in it
 *  and never waits: the window keeps its right edge, so Stop stays where the user aims. */
export function ScreenStrip({ strip, revision, max, visibleSince, painted, send }: Props) {
  const root = useRef<HTMLDivElement>(null);
  usePainted(root, painted, strip);
  // The mouse on its way to Stop is what pauses the task and brings up Continue.
  const resume = () => { if (visibleSince !== null && Date.now() - visibleSince >= CLICK_GUARD_MS) send({ type: "screen/continue", revision }); };
  return (
    <div ref={root} className={`C-strip G-text${strip.state === "driving" ? " is-driving" : ""}`} style={{ maxWidth: max.width }}>
      <span className="C-dot" data-state={strip.state} aria-hidden="true" />
      <span className="C-now" role="status"><strong>{strip.title}</strong>{strip.detail && <span className="C-step">{strip.detail}</span>}</span>
      {strip.state !== "paused" && <span className="C-key">Esc twice</span>}
      {/* A password field ends its own pause, so there is nothing to continue. */}
      {strip.reason === "user_input" && <BtnPrimary onClick={resume}>Continue</BtnPrimary>}
      <BtnGhost onClick={() => send({ type: "screen/stop" })}>Stop</BtnGhost>
    </div>
  );
}
