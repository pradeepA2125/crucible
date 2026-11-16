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
    phase: "Listening", speaker: "you", line: "What's going on across my projects?", previous: "", tiles: TILES,
    discussed: null, waveMode: "idle", history: [], canLoadMore: false, notice: "", empty: false, announcementsOff: false,
    onLoadMore: vi.fn(), onType: vi.fn(async () => {}), onOpenTile: vi.fn(), onOpenProject: vi.fn(), onLeave: vi.fn(),
    ...overrides,
  };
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

describe("GodModeStage", () => {
  it("shows the pill: name, phase and how to leave", () => {
    render(<GodModeStage {...props({ phase: "Thinking" })} />);
    expect(screen.getByText("God mode")).toBeInTheDocument();
    expect(screen.getByText("Thinking")).toHaveAttribute("role", "status");
    expect(screen.getByText("Esc to leave").tagName).toBe("KBD");
  });

  it("labels the speaker and marks Crucible's label", () => {
    const { rerender } = render(<GodModeStage {...props({ previous: "Crucible: Sent." })} />);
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
    const field = screen.getByLabelText("Type instead");
    expect(field).toHaveAttribute("placeholder", "Type instead");
    fireEvent.change(field, { target: { value: "  status please  " } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(view.onType).toHaveBeenCalledWith("status please");
    expect(field).toHaveValue("");
  });

  it("keeps the text and says why when sending fails", async () => {
    const view = props({ onType: vi.fn(async () => { throw new Error("God mode is not ready yet."); }) });
    render(<GodModeStage {...view} />);
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "status" } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(field).toHaveValue("status");
    expect(screen.getByRole("alert")).toHaveTextContent("God mode is not ready yet.");
  });

  it("sends nothing for an empty field", async () => {
    const view = props();
    render(<GodModeStage {...view} />);
    const field = screen.getByLabelText("Type instead");
    fireEvent.change(field, { target: { value: "   " } });
    await act(async () => { fireEvent.keyDown(field, { key: "Enter" }); });
    expect(view.onType).not.toHaveBeenCalled();
  });

  it("Escape leaves once, from anywhere including the field", () => {
    const view = props();
    render(<GodModeStage {...view} />);
    fireEvent.keyDown(screen.getByLabelText("Type instead"), { key: "Escape" });
    expect(view.onLeave).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(view.onLeave).toHaveBeenCalledTimes(2);
  });

  it("shows the earlier exchange above the previous line and loads more at the top", () => {
    const view = props({ canLoadMore: true, previous: "You: And now?", history: [
      { id: "1", speaker: "you", text: "What is running?" }, { id: "2", speaker: "crucible", text: "Nothing is running." }] });
    render(<GodModeStage {...view} />);
    const region = screen.getByTestId("stage-transcript");
    const lines = within(region).getAllByTestId("stage-history-line").map(line => line.textContent);
    expect(lines).toEqual(["You: What is running?", "Crucible: Nothing is running."]);
    expect(region.textContent!.indexOf("Nothing is running.")).toBeLessThan(region.textContent!.indexOf("And now?"));
    fireEvent.scroll(region);
    expect(view.onLoadMore).toHaveBeenCalledOnce();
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
