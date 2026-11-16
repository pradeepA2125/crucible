import { useCallback, useEffect, useRef, useState } from "react";
import type { GodModeHistoryMessage, GodModeHistoryPage, GodModeState } from "../../../../desktop/src/god-mode-protocol";

export type Send = (message: Record<string, unknown>) => void;
export interface GodModeClient {
  state: GodModeState | undefined;
  /** The exchange with the driver, oldest first. */
  history: GodModeHistoryMessage[];
  canLoadMore: boolean;
  /** A typed request is waiting for the main process's answer. */
  typing: boolean;
  loadMore(): void;
  type(text: string): Promise<void>;
  post: Send;
}

/** The overlay's side of the god mode protocol: state and history in, commands out. */
export function useGodModeClient(send: Send): GodModeClient {
  const [state, setState] = useState<GodModeState>();
  const [history, setHistory] = useState<GodModeHistoryMessage[]>([]);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [typing, setTyping] = useState(false);
  const older = useRef(false);
  /** The newest page has set the cursor; later copies of it (after a restart) must not move it. */
  const cursorSet = useRef(false);
  const typed = useRef(new Map<string, { resolve(): void; reject(error: Error): void }>());

  useEffect(() => {
    const receive = (event: MessageEvent) => {
      const message = event.data;
      if (message?.type === "godMode/state") { const { type: _type, ...next } = message; setState(next as GodModeState); }
      else if (message?.type === "godMode/history" && Array.isArray(message.messages)) {
        const { page, messages } = message as GodModeHistoryPage & { type: string };
        const earlier = page === "older";
        if (earlier) older.current = false;
        // A message already shown is replaced in place (a reply still streaming); new ones
        // go after the newest, or before the oldest when they are the earlier page asked for.
        setHistory(previous => {
          const known = new Map(previous.map((entry, index) => [entry.id, index]));
          const next = [...previous], fresh: GodModeHistoryMessage[] = [];
          for (const entry of messages) { const at = known.get(entry.id); if (at === undefined) fresh.push(entry); else next[at] = entry; }
          return earlier ? [...fresh, ...next] : [...next, ...fresh];
        });
        // Typed lines ("live") move no cursor; the newest page sets it once; each earlier page moves it back.
        if (page !== "live" && (earlier || !cursorSet.current)) {
          cursorSet.current = true;
          setNextBefore(typeof message.nextBefore === "number" ? message.nextBefore : null);
        }
      } else if (message?.type === "godMode/typed" && typeof message.requestId === "string") {
        const waiting = typed.current.get(message.requestId);
        typed.current.delete(message.requestId);
        setTyping(typed.current.size > 0);
        if (message.ok) waiting?.resolve(); else waiting?.reject(new Error(String(message.error || "That could not be sent.")));
      }
    };
    window.addEventListener("message", receive);
    send({ type: "godMode/ready" });
    send({ type: "godMode/history", before: null });
    return () => window.removeEventListener("message", receive);
  }, [send]);
  const loadMore = useCallback(() => {
    if (older.current || nextBefore === null) return;
    older.current = true;
    send({ type: "godMode/history", before: nextBefore });
  }, [send, nextBefore]);
  const type = useCallback((text: string) => new Promise<void>((resolve, reject) => {
    const requestId = crypto.randomUUID();
    typed.current.set(requestId, { resolve, reject });
    setTyping(true);
    send({ type: "godMode/type", requestId, text });
  }), [send]);
  return { state, history, canLoadMore: nextBefore !== null, typing, loadMore, type, post: send };
}
