import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { GodModeBar } from "./GodModeBar";
import type { Tile } from "./tiles";

const TILES: Tile[] = [
  { id: "a", name: "pradeep-site", state: "done", label: "Done", line: "Hero scene rewrite" },
  { id: "b", name: "crucible", state: "working", label: "Working · 2m", line: "Voice latency fix" },
  { id: "c", name: "indexer-rs", state: "needs", label: "Needs you", line: "Waiting on a command card" },
];

beforeEach(() => {
  HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
  window.matchMedia = ((query: string) => ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
});

describe("GodModeBar", () => {
  it("is one button that brings the stage back", () => {
    const onExpand = vi.fn();
    render(<GodModeBar speaker="crucible" line="Sent. I'll tell you when it's done." tiles={TILES} discussed="b" waveMode="crucible" mute={null} talk={null} onExpand={onExpand} />);
    const buttons = screen.getAllByRole("button");
    expect(buttons).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Show God mode" }));
    expect(onExpand).toHaveBeenCalledOnce();
  });

  it("shows who is speaking and one line", () => {
    render(<GodModeBar speaker="crucible" line="Sent. I'll tell you when it's done." tiles={TILES} discussed={null} waveMode="crucible" mute={null} talk={null} onExpand={vi.fn()} />);
    expect(screen.getByTestId("bar-who")).toHaveTextContent("Crucible");
    expect(screen.getByTestId("bar-who")).toHaveClass("is-crucible");
    expect(screen.getByTestId("bar-line").querySelector("bdi")).toHaveTextContent("Sent. I'll tell you when it's done.");
  });

  it("draws a dot per project and lights the discussed one", () => {
    render(<GodModeBar speaker="you" line="" tiles={TILES} discussed="b" waveMode="idle" mute={null} talk={null} onExpand={vi.fn()} />);
    const dots = [...screen.getByTestId("bar-dots").querySelectorAll(".G-dot")];
    expect(dots.map(dot => dot.getAttribute("data-state"))).toEqual(["done", "working", "needs"]);
    expect(dots.map(dot => dot.classList.contains("is-on"))).toEqual([false, true, false]);
    expect(screen.getByTestId("bar-dots")).toHaveAttribute("aria-hidden", "true");
  });

  it("names every project's state for a screen reader", () => {
    render(<GodModeBar speaker="you" line="" tiles={TILES} discussed={null} waveMode="idle" mute={null} talk={null} onExpand={vi.fn()} />);
    expect(screen.getAllByRole("listitem").map(item => item.textContent)).toEqual(
      ["pradeep-site: Done", "crucible: Working · 2m", "indexer-rs: Needs you"]);
  });

  it("has its own mute button, which does not open the stage", () => {
    const onExpand = vi.fn(), toggle = vi.fn();
    const bar = (muted: boolean) => <GodModeBar speaker={null} line="" tiles={TILES} discussed={null} waveMode="idle" mute={{ muted, toggle }} talk={null} onExpand={onExpand} />;
    const { rerender } = render(bar(false));
    fireEvent.click(screen.getByRole("button", { name: "Mute microphone" }));
    expect(toggle).toHaveBeenCalledOnce();
    expect(onExpand).not.toHaveBeenCalled();
    rerender(bar(true));
    expect(screen.getByRole("button", { name: "Turn microphone on" })).toHaveClass("is-muted");
  });
});
