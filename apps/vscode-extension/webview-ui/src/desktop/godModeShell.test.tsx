import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DesktopApp from "./DesktopApp";
import { DesktopWelcome } from "./DesktopWelcome";

vi.mock("../vscodeApi", () => ({ vscode: { postMessage: vi.fn() } }));
const thread = (id: string) => ({ threadId: id, workspacePath: "/project", title: `Conversation ${id}`, createdAt: "2026-10-21T10:00:00Z" });
const host = (data: unknown) => act(() => { window.dispatchEvent(new MessageEvent("message", { data })); });
const A = "a".repeat(64), B = "b".repeat(64);
let post: ReturnType<typeof vi.fn>;
beforeEach(async () => { window.innerWidth = 1440; post = (await import("../vscodeApi")).vscode.postMessage as ReturnType<typeof vi.fn>; post.mockClear(); });
function ready() {
  host({ type: "desktop/project", name: "crucible" });
  host({ type: "renderThreadList", threads: [thread("a")], activeThreadId: "a" });
  host({ type: "clearThread", threadId: "a" });
  host({ type: "liveStatus", threadId: "a", status: null, turnActive: false, agentsRunning: 0 });
  host({ type: "desktop/projects", selected: A, projects: [{ id: A, root: "/a", name: "crucible", missing: false, state: "idle" }, { id: B, root: "/b", name: "site", missing: false, state: "idle" }] });
}
const god = (patch: Record<string, unknown> = {}) => host({ type: "desktop/godMode", mode: "off", discussed: null, available: true, reason: "", ...patch });
const sidebar = () => screen.getByRole("complementary", { name: "Conversations" });
const row = (name: string) => within(screen.getByRole("region", { name: "Projects" })).getByText(name).closest(".desktop-recent-project")!;

describe("the main window during god mode", () => {
  it("has no God mode control until the app says god mode exists", () => {
    render(<DesktopApp />); ready();
    expect(screen.queryByRole("button", { name: "God mode" })).toBeNull();
    god();
    expect(screen.getByRole("button", { name: "God mode" })).toBeInTheDocument();
  });

  it("asks to enter from the composer", () => {
    render(<DesktopApp />); ready(); god();
    fireEvent.click(screen.getByRole("button", { name: "God mode" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeEnter" });
  });

  it("the stage dims the sidebar, which stays usable", () => {
    render(<DesktopApp />); ready(); god({ mode: "stage" });
    expect(sidebar()).toHaveClass("is-dimmed");
    expect(screen.getByRole("button", { name: "New conversation" })).toBeEnabled();
    god({ mode: "bar" });
    expect(sidebar()).not.toHaveClass("is-dimmed");
  });

  it("the bar lights up the project being discussed and backs the bar", async () => {
    render(<DesktopApp />); ready(); god({ mode: "bar", discussed: B });
    await act(async () => { await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });
    expect(row("site")).toHaveClass("is-discussed");
    expect(row("crucible")).not.toHaveClass("is-discussed");
    expect(screen.getByTestId("god-mode-bar-backing")).toBeInTheDocument();
    god({ mode: "stage", discussed: B });
    expect(row("site")).not.toHaveClass("is-discussed");
    expect(screen.queryByTestId("god-mode-bar-backing")).toBeNull();
    god({ mode: "off" });
    expect(sidebar()).not.toHaveClass("is-dimmed");
    expect(row("site")).not.toHaveClass("is-discussed");
  });

  it("tells the app where its main area and composer are", async () => {
    render(<DesktopApp />); ready(); god();
    await act(async () => { await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });
    const frames = post.mock.calls.map(call => call[0]).filter(message => message.type === "desktop/godModeFrame");
    expect(frames.length).toBeGreaterThan(0);
    expect(frames.at(-1)).toMatchObject({ main: { x: expect.any(Number), y: expect.any(Number), width: expect.any(Number), height: expect.any(Number) } });
    post.mockClear();
    // Nothing moved: nothing is sent again.
    await act(async () => { window.dispatchEvent(new Event("resize")); await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });
    expect(post.mock.calls.some(call => call[0].type === "desktop/godModeFrame")).toBe(false);
    const main = document.querySelector(".desktop-main")!;
    main.getBoundingClientRect = () => ({ left: 260, top: 0, width: 1020, height: 800, right: 1280, bottom: 800, x: 260, y: 0, toJSON() {} });
    await act(async () => { window.dispatchEvent(new Event("resize")); await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeFrame", main: { x: 260, y: 0, width: 1020, height: 800 }, composerTop: null, floating: false });
  });

  it("follows the composer as its draft grows, without the window changing", async () => {
    const watching: Array<{ run: () => void; targets: Set<Element> }> = [], original = globalThis.ResizeObserver;
    vi.stubGlobal("ResizeObserver", class {
      targets = new Set<Element>();
      constructor(run: () => void) { watching.push({ run, targets: this.targets }); }
      observe(target: Element) { this.targets.add(target); }
      unobserve(target: Element) { this.targets.delete(target); }
      disconnect() { this.targets.clear(); }
    });
    const frame = () => act(async () => { await new Promise(resolve => requestAnimationFrame(() => resolve(undefined))); });
    try {
      render(<DesktopApp />); ready(); god({ mode: "bar" });
      await frame();
      const main = document.querySelector<HTMLElement>(".desktop-main")!, composer = main.querySelector<HTMLElement>("[data-composer-root]")!;
      expect(composer).not.toBeNull();
      const rect = (top: number, height: number) => ({ left: 260, top, width: 1020, height, right: 1280, bottom: top + height, x: 260, y: top, toJSON() {} });
      main.getBoundingClientRect = () => rect(0, 800);
      composer.getBoundingClientRect = () => rect(700, 80);
      await act(async () => { window.dispatchEvent(new Event("resize")); }); await frame();
      expect(post).toHaveBeenLastCalledWith(expect.objectContaining({ type: "desktop/godModeFrame", composerTop: 700 }));
      // Three lines typed: the composer is taller and its top higher. Only its own size changed.
      composer.getBoundingClientRect = () => rect(640, 140);
      const observer = watching.find(entry => entry.targets.has(composer));
      expect(observer).toBeDefined();
      await act(async () => { observer!.run(); }); await frame();
      expect(post).toHaveBeenLastCalledWith(expect.objectContaining({ type: "desktop/godModeFrame", composerTop: 640 }));
    } finally { vi.stubGlobal("ResizeObserver", original); }
  });

  // The composer's Voice control itself is covered in GodModeControl.test.tsx.
  it("the God mode control shows it is on while god mode runs", () => {
    render(<DesktopApp />); ready(); god({ mode: "bar" });
    expect(screen.getByRole("button", { name: "God mode" })).toHaveAttribute("aria-pressed", "true");
  });

  it("the command palette offers God mode when it is available", () => {
    render(<DesktopApp />); ready(); god();
    fireEvent.click(screen.getByRole("button", { name: "Search conversations, files and actions" }));
    fireEvent.click(screen.getByRole("option", { name: /God mode/ }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeEnter" });
  });
});

describe("the welcome page", () => {
  it("offers God mode once the app says it is available", () => {
    render(<DesktopWelcome />);
    expect(screen.queryByRole("button", { name: "God mode" })).toBeNull();
    host({ type: "desktop/godMode", mode: "off", discussed: null, available: true, reason: "" });
    fireEvent.click(screen.getByRole("button", { name: "God mode" }));
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeEnter" });
  });

  it("offers God mode before it is set up, saying what it needs", () => {
    render(<DesktopWelcome />);
    const reason = "God mode needs its own provider. Choose God mode to set it up.";
    host({ type: "desktop/godMode", mode: "off", discussed: null, available: false, reason });
    const button = screen.getByRole("button", { name: "God mode" });
    expect(button).toHaveAccessibleDescription(reason);
    expect(screen.getByText(reason)).toBeVisible();
    // Entering before setup opens god mode's own Setup (main.ts openSettings port).
    fireEvent.click(button);
    expect(post).toHaveBeenCalledWith({ type: "desktop/godModeEnter" });
    host({ type: "desktop/godMode", mode: "off", discussed: null, available: true, reason: "" });
    expect(screen.queryByText(reason)).toBeNull();
    expect(screen.getByRole("button", { name: "God mode" })).not.toHaveAccessibleDescription(reason);
  });
});
