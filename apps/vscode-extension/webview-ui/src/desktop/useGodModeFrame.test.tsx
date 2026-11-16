import { act, render } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useGodModeFrame, composerStack } from "./useGodMode";

vi.mock("../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));

const rect = (top: number, height: number) => ({ left: 260, top, width: 1020, height, right: 1280, bottom: top + height, x: 260, y: top, toJSON() {} });
const frame = () => act(async () => { await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });

function Fixture({ card }: { card: boolean }) {
  const main = useRef<HTMLElement>(null);
  useGodModeFrame(main, () => composerStack(main.current));
  return <main ref={main}>
    <div>transcript</div>
    {card && <div data-composer-stack="" data-testid="card">Run command?</div>}
    <div data-composer-stack="" data-testid="composer">composer</div>
  </main>;
}

let post: ReturnType<typeof vi.fn>, watching: Array<{ run: () => void; targets: Set<Element> }>, original: typeof ResizeObserver;
beforeEach(async () => {
  post = (await import("../vscodeApi")).vscode.postMessage as ReturnType<typeof vi.fn>;
  post.mockClear();
  watching = [];
  original = globalThis.ResizeObserver;
  vi.stubGlobal("ResizeObserver", class {
    targets = new Set<Element>();
    constructor(run: () => void) { watching.push({ run, targets: this.targets }); }
    observe(target: Element) { this.targets.add(target); }
    unobserve(target: Element) { this.targets.delete(target); }
    disconnect() { this.targets.clear(); }
  });
});
afterEach(() => { vi.stubGlobal("ResizeObserver", original); });

function measured(view: ReturnType<typeof render>, tops: { card?: [number, number]; composer: [number, number] }) {
  const main = view.container.querySelector("main")!, card = view.queryByTestId("card"), composer = view.getByTestId("composer");
  main.getBoundingClientRect = () => rect(0, 800);
  if (card && tops.card) card.getBoundingClientRect = () => rect(...tops.card!);
  composer.getBoundingClientRect = () => rect(...tops.composer);
  return { card, composer };
}
const lastTop = () => post.mock.calls.map(call => call[0]).filter(message => message.type === "desktop/godModeFrame").at(-1)?.composerTop;

describe("useGodModeFrame with a card pinned above the composer", () => {
  it("reports the top of the highest pinned element, so the Bar never covers a card's buttons", async () => {
    const view = render(<Fixture card />);
    measured(view, { card: [500, 200], composer: [700, 80] });
    await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
    expect(lastTop()).toBe(500);
  });

  it("follows the card as it grows, without the window changing", async () => {
    const view = render(<Fixture card />);
    const { card } = measured(view, { card: [500, 200], composer: [700, 80] });
    await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
    card!.getBoundingClientRect = () => rect(420, 280);
    const observer = watching.find(entry => entry.targets.has(card!));
    expect(observer).toBeDefined();
    await act(async () => { observer!.run(); }); await frame();
    expect(lastTop()).toBe(420);
  });

  it("goes back to the composer when the card is answered", async () => {
    const view = render(<Fixture card />);
    measured(view, { card: [500, 200], composer: [700, 80] });
    await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
    view.rerender(<Fixture card={false} />);
    measured(view, { composer: [700, 80] });
    await frame();
    expect(lastTop()).toBe(700);
  });

  it("an empty pinned element does not count", async () => {
    const view = render(<Fixture card />);
    measured(view, { card: [700, 0], composer: [700, 80] });
    await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
    expect(lastTop()).toBe(700);
  });

  it("says when a menu or dialog is open anywhere in the window, so the Bar can step aside", async () => {
    const view = render(<Fixture card={false} />);
    measured(view, { composer: [700, 80] });
    await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
    const last = () => post.mock.calls.map(call => call[0]).filter(message => message.type === "desktop/godModeFrame").at(-1);
    expect(last().floating).toBe(false);
    // Menus open in a portal outside the main area.
    const menu = document.createElement("div");
    menu.setAttribute("role", "menu");
    menu.getBoundingClientRect = () => rect(300, 400);
    await act(async () => { document.body.appendChild(menu); }); await frame();
    expect(last().floating).toBe(true);
    await act(async () => { menu.remove(); }); await frame();
    expect(last().floating).toBe(false);
  });
});
