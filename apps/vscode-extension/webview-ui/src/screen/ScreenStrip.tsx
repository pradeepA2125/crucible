import { useRef } from "react";
import type { StripMessage } from "../../../../desktop/src/screen/messages";
import { BtnGhost, BtnPrimary } from "../components/shared/buttons";
import type { Send } from "./ScreenApp";
import { usePainted } from "./usePainted";

interface Props { strip: StripMessage["strip"]; max: StripMessage["max"]; painted(width: number, height: number): void; send: Send }

/** What Crucible is doing on the screen, and the way to stop it. */
export function ScreenStrip({ strip, max, painted, send }: Props) {
  const root = useRef<HTMLDivElement>(null);
  usePainted(root, painted, strip);
  return (
    <div ref={root} className={`C-strip G-text${strip.state === "driving" ? " is-driving" : ""}`} style={{ maxWidth: max.width }}>
      <span className="C-dot" data-state={strip.state} aria-hidden="true" />
      <span className="C-now" role="status"><strong>{strip.title}</strong>{strip.detail && <span className="C-step">{strip.detail}</span>}</span>
      {strip.state !== "paused" && <span className="C-key">Esc twice</span>}
      {/* A password field ends its own pause, so there is nothing to continue. */}
      {strip.reason === "user_input" && <BtnPrimary onClick={() => send({ type: "screen/continue" })}>Continue</BtnPrimary>}
      <BtnGhost onClick={() => send({ type: "screen/stop" })}>Stop</BtnGhost>
    </div>
  );
}
