import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import type { GodModeFrame } from "../../../../desktop/src/god-mode-protocol";
import type { GodModeModel } from "../components/godmode/GodModeContext";
import { vscode } from "../vscodeApi";

/** God mode's state in the main window, from the app's `desktop/godMode` messages.
 *  Undefined until the app says god mode exists. */
export function useGodMode(): GodModeModel | undefined {
  const [state, setState] = useState<Omit<GodModeModel, "enter">>();
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      const message = event.data;
      if (message?.type !== "desktop/godMode") return;
      setState({ mode: message.mode === "stage" || message.mode === "bar" ? message.mode : "off", available: message.available === true,
        reason: typeof message.reason === "string" ? message.reason : "", discussed: typeof message.discussed === "string" ? message.discussed : null });
    };
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, []);
  return useMemo(() => (state ? { ...state, enter: () => vscode.postMessage({ type: "desktop/godModeEnter" } as never) } : undefined), [state]);
}

const whole = (value: number) => Math.max(0, Math.round(value));
/** Tells the app where the main area and the composer are, so god mode's overlay can cover
 *  the one and float above the other. Measured after every layout change, sent only when it
 *  changed, at most once per animation frame. Pages without a composer pass `() => null`. */
export function useGodModeFrame(main: RefObject<HTMLElement | null>, composer: () => HTMLElement | null): GodModeFrame | undefined {
  const [frame, setFrame] = useState<GodModeFrame>();
  const sent = useRef(""), pending = useRef(0), find = useRef(composer);
  const sizes = useRef<ResizeObserver>(), watched = useRef<HTMLElement | null>(null);
  find.current = composer;
  const measure = useRef(() => {
    cancelAnimationFrame(pending.current);
    pending.current = requestAnimationFrame(() => {
      const element = main.current;
      if (!element) return;
      const field = find.current();
      // The composer grows with its draft, which renders below this component: watch its size
      // directly, and move the watch when the composer is replaced.
      if (field !== watched.current) {
        if (watched.current) sizes.current?.unobserve(watched.current);
        if (field) sizes.current?.observe(field);
        watched.current = field;
      }
      const box = element.getBoundingClientRect(), input = field?.getBoundingClientRect();
      const next: GodModeFrame = { main: { x: whole(box.left), y: whole(box.top), width: whole(box.width), height: whole(box.height) },
        composerTop: input && input.height > 0 ? whole(input.top) : null };
      const key = JSON.stringify(next);
      if (key === sent.current) return;
      sent.current = key;
      setFrame(next);
      vscode.postMessage({ type: "desktop/godModeFrame", ...next } as never);
    });
  });
  // The composer moves with the workspace panel: look after each commit.
  useEffect(() => { measure.current(); });
  useEffect(() => {
    const run = measure.current, element = main.current;
    window.addEventListener("resize", run);
    sizes.current = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(run);
    // A composer mounted or removed by a child (a thread loading) commits nothing here.
    const added = typeof MutationObserver === "undefined" ? undefined : new MutationObserver(run);
    if (element) { sizes.current?.observe(element); added?.observe(element, { childList: true, subtree: true }); }
    return () => {
      window.removeEventListener("resize", run); sizes.current?.disconnect(); added?.disconnect();
      sizes.current = undefined; watched.current = null; cancelAnimationFrame(pending.current);
    };
  }, [main]);
  return frame;
}
