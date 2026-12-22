import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { StripMessage } from "../../../../desktop/src/screen/messages";
import { ScreenApp } from "./ScreenApp";

type Strip = StripMessage["strip"];
const DRIVING: Strip = { state: "driving", title: "Crucible is driving", detail: "Writing to # team in Slack", reason: null };
let send: ReturnType<typeof vi.fn>;
const show = (strip: Strip) => act(() => { window.dispatchEvent(new MessageEvent("message",
  { data: { type: "screen/strip", revision: 1, strip, max: { width: 760, height: 60 } } })); });
beforeEach(() => { send = vi.fn(); render(<ScreenApp send={send} />); });

describe("ScreenStrip", () => {
  it("says what is happening and how to stop it", () => {
    show(DRIVING);
    expect(screen.getByRole("status")).toHaveTextContent("Crucible is drivingWriting to # team in Slack");
    expect(screen.getByText("Esc twice")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(send).toHaveBeenCalledWith({ type: "screen/stop" });
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
  });

  it("only driving has the coloured edge and the moving dot", () => {
    show(DRIVING);
    const strip = document.querySelector(".C-strip")!, dot = document.querySelector(".C-dot")!;
    expect(strip).toHaveClass("is-driving"); expect(dot).toHaveAttribute("data-state", "driving");
    show({ ...DRIVING, state: "waiting", title: "Waiting for you" });
    expect(strip).not.toHaveClass("is-driving"); expect(dot).toHaveAttribute("data-state", "waiting");
  });

  it("offers Continue after the user took over, but not to a click that was on its way to Stop", () => {
    vi.useFakeTimers();
    try {
      show({ state: "paused", title: "Paused", detail: "You’re using the mouse or keyboard", reason: "user_input" });
      const press = () => fireEvent.click(screen.getByRole("button", { name: "Continue" }));
      const pass = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });
      const continues = () => send.mock.calls.filter(([message]) => message.type === "screen/continue").map(([message]) => message);
      pass(5_000); press(); // not on screen yet, as far as the app has said
      act(() => { window.dispatchEvent(new MessageEvent("message", { data: { type: "screen/visible", revision: 1 } })); });
      pass(599); press();
      expect(continues()).toEqual([]);
      fireEvent.click(screen.getByRole("button", { name: "Stop" }));
      expect(send).toHaveBeenCalledWith({ type: "screen/stop" });
      pass(1); press();
      expect(continues()).toEqual([{ type: "screen/continue", revision: 1 }]);
      expect(screen.queryByText("Esc twice")).toBeNull();
    } finally { vi.useRealTimers(); }
  });

  it("Stop is the last thing in the strip in every state", () => {
    for (const strip of [DRIVING, { ...DRIVING, state: "waiting" as const }, { ...DRIVING, state: "paused" as const, reason: "user_input" as const }, { ...DRIVING, state: "paused" as const, reason: "secure_input" as const }]) {
      show(strip);
      expect(document.querySelector(".C-strip")!.lastElementChild).toBe(screen.getByRole("button", { name: "Stop" }));
    }
  });

  it("a password field ends by itself, so there is no Continue", () => {
    show({ state: "paused", title: "Paused", detail: "A password field is active. I’ll wait until you’re done", reason: "secure_input" });
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });
});
