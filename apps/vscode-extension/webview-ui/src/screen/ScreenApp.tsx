import { useCallback, useEffect, useState } from "react";
import type { CardMessage, CountdownMessage, ScreenMessage, StripMessage } from "../../../../desktop/src/screen/messages";
import { ScreenCard } from "./ScreenCard";
import { ScreenStrip } from "./ScreenStrip";

export type Send = (message: Record<string, unknown>) => void;
/** `left`: the seconds of the last tick, if there was one. Kept beside the message, which stays the
 *  same object, so a tick never counts as new content that would have to be painted and measured. */
interface Shown { message: StripMessage | CardMessage | null; visibleSince: number | null; left: CountdownMessage["left"] | null }

/** One document for both windows: the app says which one this is by what it sends. */
export function ScreenApp({ send }: { send: Send }) {
  const [{ message, visibleSince, left }, setShown] = useState<Shown>({ message: null, visibleSince: null, left: null });
  useEffect(() => {
    const receive = (event: MessageEvent<ScreenMessage>) => {
      const next = event.data;
      if (next.type === "screen/strip" || next.type === "screen/card") setShown({ message: next, visibleSince: null, left: null });
      else if (next.type === "screen/countdown") setShown(shown => shown.message?.revision === next.revision ? { ...shown, left: next.left } : shown);
      else if (next.type === "screen/visible") {
        const now = Date.now();
        setShown(shown => shown.message?.revision === next.revision ? { ...shown, visibleSince: now } : shown);
      }
    };
    window.addEventListener("message", receive);
    send({ type: "screen/ready" });
    return () => window.removeEventListener("message", receive);
  }, [send]);
  const revision = message?.revision;
  const painted = useCallback((width: number, height: number) => { send({ type: "screen/painted", revision, width, height }); }, [send, revision]);

  const countdown = message?.countdown ? { ...message.countdown, left: left ?? message.countdown.left } : null;
  if (message?.type === "screen/strip") return <ScreenStrip strip={message.strip} countdown={countdown} revision={message.revision} max={message.max} visibleSince={visibleSince} painted={painted} send={send} />;
  if (message?.type === "screen/card" && message.card)
    return <ScreenCard key={message.revision} card={message.card} countdown={countdown} voice={message.voice} isHoldToTalk={message.isHoldToTalk} isListening={message.isListening} hasMissed={message.hasMissed} approveInMs={message.approveInMs} revision={message.revision} max={message.max} visibleSince={visibleSince} painted={painted} send={send} />;
  return null;
}
