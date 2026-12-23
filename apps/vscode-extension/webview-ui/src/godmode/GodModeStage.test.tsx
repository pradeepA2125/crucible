import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GodModeStage, type StageProps } from "./GodModeStage";
import type { Tile } from "./tiles";

const TILES: Tile[] = [
  { id: "a", name: "pradeep-site", state: "done", label: "Done", line: "Hero scene rewrite · build passes" },
  { id: "b", name: "crucible", state: "working", label: "Working · 2m", line: "Voice latency fix" },
  { id: "c", name: "indexer-rs", state: "needs", label: "Needs you", line: "Waiting on a command card" },
];

function props(overrides: Partial<StageProps> = {}): StageProps {
  return {
    phase: "Listening", speaker: "you", line: "What's going on across my projects?", previous: null, tiles: TILES,
    discussed: null, waveMode: "idle", history: [], canLoadMore: false, notice: "", empty: false, announcementsOff: false, mute: null, talk: null,
    step: "", onLoadMore: vi.fn(), onType: vi.fn(async () => {}), onOpenTile: vi.fn(), onOpenProject: vi.fn(), onLeave: vi.fn(),
    ...overrides,
  };
}
/** Typing starts folded into a button; most typing tests open it first. */
function openTyping(): HTMLElement {
  fireEvent.click(screen.getByRole("button", { name: "Type a message" }));
  return screen.getByLabelText("Type instead");
}
function reducedMotion(on: boolean) {
  window.matchMedia = ((query: string) => ({ matches: on && query.includes("reduce"), media: query,
    addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
}

beforeEach(() => {
  reducedMotion(false);
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
});
afterEach(() => { vi.restoreAllMocks(); });

const openHistory = () => fireEvent.click(screen.getByRole("button", { name: "Show earlier conversation" }));

describe("GodModeStage", () => {
  it("shows the pill: name, phase and how to leave", () => {
    render(<GodModeStage {...props({ phase: "Thinking" })} />);
    expect(screen.getByText("God mode")).toBeInTheDocument();
    expect(screen.getByText("Thinking")).toHaveAttribute("role", "status");
    expect(screen.getByText("Esc to leave").tagName).toBe("KBD");
  });

  it("labels the speaker and marks Crucible's label", () => {
    const { rerender } = render(<GodModeStage {...props({ previous: { speaker: "crucible", text: "Sent." } })} />);
    expect(screen.getByTestId("stage-who")).toHaveTextContent("You");
    expect(screen.getByTestId("stage-who")).not.toHaveClass("is-crucible");
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("Crucible: Sent.");
    rerender(<GodModeStage {...props({ speaker: "crucible", line: "Sent." })} />);
    expect(screen.getByTestId("stage-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("stage-who")).toHaveClass("is-crucible");
  });

  it("animates each word as its own span", () => {
    render(<GodModeStage {...props({ line: "Tell crucible now" })} />);
    const words = screen.getByTestId("stage-line").querySelectorAll(".G-word");
    expect([...words].map(word => word.textContent)).toEqual(["Tell", "crucible", "now"]);
  });

  it("does not re-animate words already shown when more arrive", () => {
    const { rerender } = render(<GodModeStage {...props({ line: "Tell crucible" })} />);
    const first = screen.getByTestId("stage-line").querySelector(".G-word");
    rerender(<GodModeStage {...props({ line: "Tell crucible now" })} />);
    expect(screen.getByTestId("stage-line").querySelector(".G-word")).toBe(first);
    rerender(<GodModeStage {...props({ speaker: "crucible", line: "Sent." })} />);
    expect(screen.getByTestId("stage-line").querySelector(".G-word")).not.toBe(first);
  });

  it("shows plain words under reduced motion", () => {
    reducedMotion(true);
    render(<GodModeStage {...props({ line: "Tell crucible now" })} />);
    expect(screen.getByTestId("stage-line").querySelector(".G-word")).toBeNull();
    expect(screen.getByTestId("stage-line")).toHaveTextContent("Tell crucible now");
  });

  it("draws one tile per project, lifts the discussed one, and opens a tile on click", () => {
    const view = props({ discussed: "b" });
    render(<GodModeStage {...view} />);
    const tiles = screen.getAllByTestId("stage-tile");
    expect(tiles).toHaveLength(3);
    expect(screen.getByRole("button", { name: "pradeep-site, Done" })).not.toHaveClass("is-discussed");
    const working = screen.getByRole("button", { name: "crucible, Working · 2m" });
    expect(working).toHaveClass("is-discussed");
    expect(within(working).getByText("Voice latency fix")).toBeInTheDocument();
    expect(working.querySelector(".G-dot")).toHaveAttribute("data-state", "working");
    fireEvent.click(working);
    expect(view.onOpenTile).toHaveBeenCalledWith("b");
  });

  it("names a tile without a state by its project alone", () => {
    render(<GodModeStage {...props({ tiles: [{ id: "d", name: "fresh", state: "empty", label: "", line: "No chats yet" }] })} />);
    expect(screen.getByRole("button", { name: "fresh" })).toHaveTextContent("No chats yet");
  });

  it("with no projects, offers to open one", () => {
    const view = props({ empty: true, tiles: [] });
    render(<GodModeStage {...view} />);
    expect(screen.queryAllByTestId("stage-tile")).toHaveLength(0);
    expect(screen.getByText("Open a project to get started")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open project" }));
    expect(view.onOpenProject).toHaveBeenCalledOnce();
  });

  it("sends typed words on Enter and clears the field", async () => {
    const view = props();
    render(<GodModeStage {...view} />);
    const field = openTyping();
    expect(field).toHaveAttribute("placeholder", "Type instead");
    fireEvent.change(field, { target: { value: "  status please  " } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(view.onType).toHaveBeenCalledWith("status please");
  });

  it("keeps the text and says why when sending fails", async () => {
    const view = props({ onType: vi.fn(async () => { throw new Error("God mode is not ready yet."); }) });
    render(<GodModeStage {...view} />);
    const field = openTyping();
    fireEvent.change(field, { target: { value: "status" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(field).toHaveValue("status");
    expect(screen.getByRole("alert")).toHaveTextContent("God mode is not ready yet.");
  });

  it("sends nothing for an empty field", async () => {
    const view = props();
    render(<GodModeStage {...view} />);
    const field = openTyping();
    fireEvent.change(field, { target: { value: "   " } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(view.onType).not.toHaveBeenCalled();
  });

  it("Esc closes the input, not god mode", () => {
    const view = props();
    render(<GodModeStage {...view} />);
    fireEvent.keyDown(openTyping(), { key: "Escape" });
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    expect(view.onLeave).not.toHaveBeenCalled();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(view.onLeave).toHaveBeenCalledTimes(1);
  });

  it("typing starts folded into a button", () => {
    render(<GodModeStage {...props()} />);
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    expect(screen.getByRole("button", { name: "Type a message" })).toBeInTheDocument();
  });

  it("the button opens the input; Enter sends and it folds back", async () => {
    const view = props();
    render(<GodModeStage {...view} />);
    const field = openTyping();
    expect(field).toHaveFocus();
    fireEvent.change(field, { target: { value: "hello" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(view.onType).toHaveBeenCalledOnce();
    expect(view.onType).toHaveBeenCalledWith("hello");
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    expect(screen.getByRole("button", { name: "Type a message" })).toHaveFocus();
  });

  it("after sending, typing a letter reopens the input with it", async () => {
    // Review finding: focus returns to the keyboard button after a send, and the button was
    // exempt like any other control, so a follow-up question's keys were dropped.
    const view = props();
    render(<GodModeStage {...view} />);
    const field = openTyping();
    fireEvent.change(field, { target: { value: "what's in atlas?" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    const opener = screen.getByRole("button", { name: "Type a message" });
    expect(opener).toHaveFocus();
    fireEvent.keyDown(opener, { key: "a" });
    expect(screen.getByLabelText("Type instead")).toHaveValue("a");
  });

  it("leaving the input while empty folds it back", () => {
    render(<GodModeStage {...props()} />);
    fireEvent.blur(openTyping());
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    const field = openTyping();
    fireEvent.change(field, { target: { value: "draft" } });
    fireEvent.blur(field);
    expect(screen.getByLabelText("Type instead")).toHaveValue("draft");
  });

  it("typing opens the input only from the Stage itself", () => {
    render(<GodModeStage {...props()} />);
    fireEvent.keyDown(screen.getByRole("button", { name: /pradeep-site/ }), { key: "h" });
    fireEvent.keyDown(document.body, { key: "k", metaKey: true });
    fireEvent.keyDown(document.body, { key: "k", ctrlKey: true });
    fireEvent.keyDown(document.body, { key: "k", isComposing: true });
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    fireEvent.keyDown(document.body, { key: "w" });
    const field = screen.getByLabelText("Type instead");
    expect(field).toHaveValue("w");
    expect(field).toHaveFocus();
    fireEvent.keyDown(field, { key: "x" });
    expect(field).toHaveValue("w");
  });

  it("shows no speaker label over an empty line", () => {
    // Found live: with voice listening and nothing said yet, a bare "YOU" sat above nothing.
    const { rerender } = render(<GodModeStage {...props({ speaker: null, line: "" })} />);
    expect(screen.queryByTestId("stage-who")).toBeNull();
    rerender(<GodModeStage {...props({ speaker: "you", line: "Hello" })} />);
    expect(screen.getByTestId("stage-who")).toHaveTextContent("You");
  });

  it("the step shows while working", () => {
    const { rerender } = render(<GodModeStage {...props({ step: "Listing chats in atlas…" })} />);
    expect(screen.getByTestId("stage-step")).toHaveTextContent("Listing chats in atlas…");
    rerender(<GodModeStage {...props({ step: "" })} />);
    expect(screen.queryByTestId("stage-step")).toBeNull();
  });

  it("the conversation takes the free space and scrolls", () => {
    // jsdom does no layout: give every element a tall content box, so pinning is observable.
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    const history = Array.from({ length: 30 }, (_, i) => ({ id: String(i), speaker: "you" as const, text: `line ${i}` }));
    render(<GodModeStage {...props({ history })} />);
    openHistory();
    expect(screen.getByTestId("stage-transcript").scrollTop).toBe(1000);
    expect(screen.getAllByRole("button", { name: /pradeep-site|crucible|indexer-rs/ })).toHaveLength(3);
  });

  it("shows the earlier exchange above the previous line and loads more at the top", () => {
    // A room the lines overflow: only scrolling to the top asks for more.
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(1000);
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(200);
    const view = props({ canLoadMore: true, previous: { speaker: "you", text: "And now?" }, history: [
      { id: "1", speaker: "you", text: "What is running?" }, { id: "2", speaker: "crucible", text: "Nothing is running." }] });
    render(<GodModeStage {...view} />);
    openHistory();
    const region = screen.getByTestId("stage-transcript");
    const lines = within(region).getAllByTestId("stage-history-line").map(line => line.textContent);
    expect(lines).toEqual(["You: What is running?", "Crucible: Nothing is running."]);
    expect(region.textContent!.indexOf("Nothing is running.")).toBeLessThan(region.textContent!.indexOf("And now?"));
    expect(view.onLoadMore).not.toHaveBeenCalled();
    fireEvent.scroll(region, { target: { scrollTop: 0 } });
    expect(view.onLoadMore).toHaveBeenCalledOnce();
  });

  it("names the speaker once per run of lines, not on every line", () => {
    render(<GodModeStage {...props({ previous: { speaker: "crucible", text: "Done." }, history: [
      { id: "1", speaker: "you", text: "Is it done?" }, { id: "2", speaker: "crucible", text: "Almost." },
      { id: "3", speaker: "crucible", text: "Still checking." }] })} />);
    openHistory();
    const names = screen.getAllByTestId("stage-history-who");
    expect(names.map(name => name.textContent)).toEqual(["You", "Crucible"]);
    expect(names[1]).toHaveClass("is-crucible");
    // Every line still reads with its speaker for a screen reader and for copied text.
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("Crucible: Done.");
    expect(screen.getAllByTestId("stage-history-line")[2]).toHaveTextContent("Crucible: Still checking.");
  });

  it("keeps the newest words in view when earlier lines grow after they render", () => {
    const observed: Element[] = [];
    let notify = () => {};
    const Original = window.ResizeObserver;
    window.ResizeObserver = class { constructor(callback: () => void) { notify = callback; }
      observe(element: Element) { observed.push(element); } unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
    try {
      render(<GodModeStage {...props({ history: [{ id: "1", speaker: "you", text: "hello" }] })} />);
      const region = screen.getByTestId("stage-transcript");
      // Observing the whole transcript, not only the current line: a font that loads late
      // re-wraps the earlier lines without changing the current line's size.
      expect(observed).toContain(region.firstElementChild);
      Object.defineProperty(region, "scrollHeight", { configurable: true, value: 1400 });
      notify();
      expect(region.scrollTop).toBe(1400);
    } finally { window.ResizeObserver = Original; }
  });

  it("folds the earlier exchange into a button, keeping the live exchange", () => {
    render(<GodModeStage {...props({ previous: { speaker: "crucible", text: "Sent." }, history: [
      { id: "1", speaker: "you", text: "What is running?" }] })} />);
    // Only what was just said and the line being said now show at first.
    expect(screen.queryAllByTestId("stage-history-line")).toHaveLength(0);
    expect(screen.getByTestId("stage-previous")).toHaveTextContent("Crucible: Sent.");
    const button = screen.getByRole("button", { name: "Show earlier conversation" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(screen.getAllByTestId("stage-history-line").map(line => line.textContent)).toEqual(["You: What is running?"]);
    const close = screen.getByRole("button", { name: "Hide earlier conversation" });
    expect(close).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(close);
    expect(screen.queryAllByTestId("stage-history-line")).toHaveLength(0);
  });

  it("groups the wave with the live exchange in the middle until the history opens", () => {
    // jsdom does no layout: the class is what godmode.css centres the wave and the exchange by.
    const { container } = render(<GodModeStage {...props({ history: [{ id: "1", speaker: "you", text: "hi" }] })} />);
    const stage = container.querySelector(".G-stage")!;
    expect(stage).toHaveClass("is-folded");
    openHistory();
    expect(stage).not.toHaveClass("is-folded");
  });

  it("offers no history button when there is nothing earlier", () => {
    const { rerender } = render(<GodModeStage {...props({ previous: { speaker: "you", text: "Hi" } })} />);
    expect(screen.queryByRole("button", { name: /earlier conversation/ })).toBeNull();
    // An earlier page not loaded yet still counts as something earlier.
    rerender(<GodModeStage {...props({ canLoadMore: true })} />);
    expect(screen.getByRole("button", { name: "Show earlier conversation" })).toBeInTheDocument();
  });

  it("does not load earlier pages while the history is folded", () => {
    const view = props({ canLoadMore: true, history: [{ id: "1", speaker: "you", text: "hi" }] });
    render(<GodModeStage {...view} />);
    fireEvent.scroll(screen.getByTestId("stage-transcript"));
    expect(view.onLoadMore).not.toHaveBeenCalled();
  });

  it("opening the history loads an earlier page when nothing fills the room", () => {
    // jsdom does no layout: an empty region is as tall as its content, so nothing can scroll.
    const view = props({ canLoadMore: true, history: [] });
    render(<GodModeStage {...view} />);
    expect(view.onLoadMore).not.toHaveBeenCalled();
    openHistory();
    expect(view.onLoadMore).toHaveBeenCalledOnce();
  });

  it("Esc folds the open history before it leaves god mode", () => {
    const view = props({ history: [{ id: "1", speaker: "you", text: "hi" }] });
    render(<GodModeStage {...view} />);
    openHistory();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(view.onLeave).not.toHaveBeenCalled();
    expect(screen.queryAllByTestId("stage-history-line")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Show earlier conversation" })).toHaveFocus();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(view.onLeave).toHaveBeenCalledOnce();
  });

  it("does not ask for more when there is none", () => {
    const view = props({ canLoadMore: false });
    render(<GodModeStage {...view} />);
    fireEvent.scroll(screen.getByTestId("stage-transcript"));
    expect(view.onLoadMore).not.toHaveBeenCalled();
  });

  it("says a notice in one status sentence under the line", () => {
    render(<GodModeStage {...props({ notice: "Voice is unavailable here: no microphone. Type instead." })} />);
    expect(screen.getByTestId("stage-notice")).toHaveAttribute("role", "status");
    expect(screen.getByTestId("stage-notice")).toHaveTextContent("Voice is unavailable here: no microphone. Type instead.");
  });
});

describe("word timing", () => {
  it("words that arrive together appear one after another, as when spoken", () => {
    reducedMotion(false);
    const { rerender } = render(<GodModeStage {...props({ speaker: "crucible", line: "" })} />);
    rerender(<GodModeStage {...props({ speaker: "crucible", line: "Sent. I'll tell you" })} />);
    const delays = () => [...screen.getByTestId("stage-line").querySelectorAll<HTMLElement>(".G-word")].map(word => word.style.animationDelay);
    expect(delays()).toEqual(["0ms", "205ms", "410ms", "615ms"]);
    rerender(<GodModeStage {...props({ speaker: "crucible", line: "Sent. I'll tell you when" })} />);
    expect(delays()).toEqual(["0ms", "205ms", "410ms", "615ms", "0ms"]);
  });
  it("a sentence already said when the stage appears is not revealed again word by word", () => {
    reducedMotion(false);
    render(<GodModeStage {...props({ speaker: "crucible", line: "Sent. I'll tell you" })} />);
    const delays = [...screen.getByTestId("stage-line").querySelectorAll<HTMLElement>(".G-word")].map(word => word.style.animationDelay);
    expect(delays).toEqual(["0ms", "0ms", "0ms", "0ms"]);
  });
});

describe("mute", () => {
  it("offers no mute button without a voice session", () => {
    render(<GodModeStage {...props()} />);
    expect(screen.queryByRole("button", { name: /microphone/ })).toBeNull();
  });
  it("typing right after muting opens the input; Space stays with the button", () => {
    render(<GodModeStage {...props({ mute: { muted: true, toggle: vi.fn() } })} />);
    const button = screen.getByRole("button", { name: "Turn microphone on" });
    button.focus();
    fireEvent.keyDown(button, { key: " " });
    expect(screen.queryByLabelText("Type instead")).toBeNull();
    fireEvent.keyDown(button, { key: "h" });
    expect(screen.getByLabelText("Type instead")).toHaveValue("h");
  });
});
