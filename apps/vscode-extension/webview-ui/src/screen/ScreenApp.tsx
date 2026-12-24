import { useCallback, useEffect, useState } from "react";
import type { ScreenMessage, StripMessage } from "../../../../desktop/src/screen/messages";
import { ScreenStrip } from "./ScreenStrip";

export type Send = (message: Record<string, unknown>) => void;
interface Shown { message: StripMessage | null; visibleSince: number | null }

export function ScreenApp({ send }: { send: Send }) {
  const [{ message, visibleSince }, setShown] = useState<Shown>({ message: null, visibleSince: null });
  useEffect(() => {
    const receive = (event: MessageEvent<ScreenMessage>) => {
      const next = event.data;
      if (next.type === "screen/strip") setShown({ message: next, visibleSince: null });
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

  return message && <ScreenStrip strip={message.strip} revision={message.revision} max={message.max} visibleSince={visibleSince} painted={painted} send={send} />;
}
