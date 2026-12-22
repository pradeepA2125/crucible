import { readFileSync } from "node:fs";
import { join } from "node:path";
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

  it("offers Continue after the user took over", () => {
    show({ state: "paused", title: "Paused", detail: "You’re using the mouse or keyboard", reason: "user_input" });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(send).toHaveBeenCalledWith({ type: "screen/continue" });
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(screen.queryByText("Esc twice")).toBeNull();
  });

  it("a password field ends by itself, so there is no Continue", () => {
    show({ state: "paused", title: "Paused", detail: "A password field is active. I’ll wait until you’re done", reason: "secure_input" });
    expect(screen.queryByRole("button", { name: "Continue" })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
  });

  it("holds still when the user asked for less motion", () => {
    const css = readFileSync(join(__dirname, "screen.css"), "utf8");
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.C-dot\[data-state="driving"\] \{ animation: none; \}/);
  });
});
