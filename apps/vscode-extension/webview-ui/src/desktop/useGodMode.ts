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
const FLOATING = "[role=menu],[role=listbox],[role=dialog],[aria-modal=true]";
/** A menu, dropdown or dialog is showing anywhere in the window. */
function floatingOpen(document: Document): boolean {
  return [...document.querySelectorAll<HTMLElement>(FLOATING)].some(layer => layer.getBoundingClientRect().height > 0);
}
/** Everything pinned above the chat's composer and the composer itself: live cards, the trust
 *  and team strips, the WorkBar. God mode's Bar floats above the highest of them, so it never
 *  covers a card's buttons (live run, 2026-11-16: it hid a command card's Accept). */
export function composerStack(root: HTMLElement | null): HTMLElement[] {
  return root ? [...root.querySelectorAll<HTMLElement>("[data-composer-stack]")] : [];
}
/** Tells the app where the main area and the composer are, so god mode's overlay can cover
 *  the one and float above the other. Measured after every layout change, sent only when it
 *  changed, at most once per animation frame. `composer` lists what is pinned above the composer
 *  and the composer itself (`composerStack`); pages without one pass `() => []`. */
export function useGodModeFrame(main: RefObject<HTMLElement | null>, composer: () => HTMLElement[]): GodModeFrame | undefined {
  const [frame, setFrame] = useState<GodModeFrame>();
  const sent = useRef(""), pending = useRef(0), find = useRef(composer);
  const sizes = useRef<ResizeObserver>(), watched = useRef<Set<HTMLElement>>(new Set());
  find.current = composer;
  const measure = useRef(() => {
    cancelAnimationFrame(pending.current);
    pending.current = requestAnimationFrame(() => {
      const element = main.current;
      if (!element) return;
      const stack = find.current(), now = new Set(stack);
      // The composer grows with its draft and a card with its content, both rendered below
      // this component: watch their sizes directly, and follow them as they come and go.
      for (const old of watched.current) if (!now.has(old)) sizes.current?.unobserve(old);
      for (const piece of now) if (!watched.current.has(piece)) sizes.current?.observe(piece);
      watched.current = now;
      const tops = stack.map(piece => piece.getBoundingClientRect()).filter(box => box.height > 0).map(box => box.top);
      const box = element.getBoundingClientRect();
      const next: GodModeFrame = { main: { x: whole(box.left), y: whole(box.top), width: whole(box.width), height: whole(box.height) },
        composerTop: tops.length ? whole(Math.min(...tops)) : null, floating: floatingOpen(element.ownerDocument) };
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
    // A composer mounted or removed by a child (a thread loading) commits nothing here, and a
    // menu or dialog opens in a portal outside the main area: watch the whole document.
    const added = typeof MutationObserver === "undefined" ? undefined : new MutationObserver(run);
    if (element) { sizes.current?.observe(element); added?.observe(element.ownerDocument.body, { childList: true, subtree: true }); }
    return () => {
      window.removeEventListener("resize", run); sizes.current?.disconnect(); added?.disconnect();
      sizes.current = undefined; watched.current = new Set(); cancelAnimationFrame(pending.current);
    };
  }, [main]);
  return frame;
}
