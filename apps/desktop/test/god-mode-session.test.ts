import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { parsePayload } from "../src/contract.js";
import { GodModePreferences } from "../src/god-mode-preferences.js";
import { GodModeSession, tileThread, type GodModeSessionPorts } from "../src/god-mode-session.js";
import { godModeCommands, type ProjectFeed, type FeedThread } from "../src/god-mode-protocol.js";
import { JsonState } from "../src/store.js";

const P1 = "1".repeat(64), P2 = "2".repeat(64);
const thread = (patch: Partial<FeedThread>): FeedThread => ({ threadId: "chat-000000000001", title: "t", turnActive: false, pendingGates: 0,
  gateKinds: [], turnStartedAt: null, doing: "", lastTurn: null, updatedAt: "2026-11-15T09:00:00Z", ...patch });
const FEED: ProjectFeed[] = [
  { id: P1, name: "crucible", paused: false, readOnly: "", threads: [thread({ threadId: "chat-00000000000a" }),
    thread({ threadId: "chat-00000000000b", pendingGates: 1, gateKinds: ["command"] })] },
  { id: P2, name: "site", paused: false, readOnly: "", threads: [] }];

function fixture(patch: { setUp?: boolean; running?: boolean } = {}) {
  let mode: "off" | "stage" | "bar" = "off", running = patch.running ?? true, tick: (() => void) | undefined;
  const overlay: any[] = [], window: any[] = [];
  const idle = { hooks: undefined as { chunk(text: string): void; finish(): void; recover(): void } | undefined };
  // As the real thread does, a send settles only when its stream finishes or fails.
  const voiceThread = { snapshot: vi.fn(async (): Promise<{ active: boolean; turnId: string | null; processId: string | null }> => ({ active: false, turnId: null, processId: "p" })),
    submit: vi.fn(async () => ({})), sendIdle: vi.fn((_text: string, _request: string | undefined, hooks: NonNullable<typeof idle.hooks>) => new Promise<void>(resolve => {
      idle.hooks = { chunk: hooks.chunk, finish: () => { hooks.finish(); resolve(); }, recover: () => { hooks.recover(); resolve(); } }; })) };
  const driver = { backendRunning: () => running, setUp: vi.fn(async () => patch.setUp ?? true),
    wake: vi.fn(async () => { running = true; }), driverThreadId: vi.fn(async () => "chat-00000000dddd"),
    driverVoiceThread: vi.fn(async () => voiceThread), stopScreen: vi.fn(async () => {}),
    request: vi.fn(async (_method: string, path: string) => path.endsWith("/live") ? { status: 200, body: { turn_active: busy, driver_step: liveStep, screen_task: screenTask } } : ({ status: 200, body: { next_before: 4, messages: [
      { index: 6, role: "assistant", text: "Nothing is running." }, { index: 5, role: "user", text: "status" }] } })) };
  let microphone: "open" | "hold" = "open";
  let busy = false, clock = 0, liveStep: unknown = null, screenTask: unknown = null;
  const ports: GodModeSessionPorts = {
    view: { mode: () => mode, show: vi.fn(async next => { mode = next; }), hide: vi.fn(() => { mode = "off"; }), post: vi.fn(payload => { overlay.push(payload); }) },
    feed: { poll: vi.fn(async () => FEED), discussed: vi.fn(() => null), reset: vi.fn() },
    driver: () => driver as never, keep: vi.fn(), endVoice: vi.fn(), endViewVoice: vi.fn(),
    openChat: vi.fn(async () => {}), openProjectPicker: vi.fn(async () => {}), openSettings: vi.fn(),
    postWindow: vi.fn(payload => { window.push(payload); }),
    every: vi.fn((_ms, run) => { tick = run; return () => { tick = undefined; }; }), log: vi.fn(),
    say: vi.fn(() => true), replying: vi.fn(() => false), onScreen: vi.fn(() => null), now: () => clock,
    microphone: () => microphone, followTalkKey: vi.fn(),
  };
  const session = new GodModeSession(ports);
  const states = () => overlay.filter(payload => payload.type === "godMode/state");
  return { session, ports, driver, voiceThread, idle, overlay, window, states, tick: () => tick, stop: () => { running = false; }, start: () => { running = true; }, at: (ms: number) => { clock = ms; }, work: (on: boolean) => { busy = on; }, step: (value: unknown) => { liveStep = value; }, screen: (value: unknown) => { screenTask = value; },
    choose: (mode: "open" | "hold") => { microphone = mode; session.microphoneChanged(); }, talkKey: () => vi.mocked(ports.followTalkKey).mock.calls.map(([isWanted]) => isWanted) };
}

describe("tileThread", () => {
  it("opens the chat that needs you, else the running one, else the newest", () => {
    expect(tileThread(FEED[0]!)).toBe("chat-00000000000b");
    expect(tileThread({ ...FEED[0]!, threads: [thread({ threadId: "old", updatedAt: "2026-11-15T08:00:00Z" }), thread({ threadId: "run", turnActive: true, updatedAt: "2026-11-15T07:00:00Z" })] })).toBe("run");
    expect(tileThread({ ...FEED[0]!, threads: [thread({ threadId: "old", updatedAt: "2026-11-15T08:00:00Z" }), thread({ threadId: "new", updatedAt: "2026-11-15T09:30:00Z" })] })).toBe("new");
    expect(tileThread(FEED[1]!)).toBeUndefined();
  });
  it("opens the chat the tile's words are about: the one that finished last over a newer idle one", () => {
    expect(tileThread({ ...FEED[0]!, threads: [
      thread({ threadId: "done", updatedAt: "2026-11-15T08:00:00Z", lastTurn: { outcome: "completed", endedAt: "2026-11-15T08:00:00Z", turnKind: "user" } }),
      thread({ threadId: "renamed", updatedAt: "2026-11-15T09:30:00Z" })] })).toBe("done");
  });
});

describe("GodModeSession", () => {
  it("entering shows the stage, keeps the driver running and starts the feed", async () => {
    const h = fixture();
    await h.session.enter();
    expect(h.ports.endViewVoice).toHaveBeenCalledWith("God mode started.");
    expect(h.ports.keep).toHaveBeenCalledWith(true);
    expect(h.ports.view.show).toHaveBeenCalledWith("stage");
    expect(h.states().at(-1)).toMatchObject({ mode: "stage", driverThreadId: "chat-00000000dddd", unavailable: "", projects: FEED, notice: "" });
    expect(h.window.at(-1)).toMatchObject({ type: "desktop/godMode", mode: "stage" });
    expect(h.ports.every).toHaveBeenCalledWith(2000, expect.any(Function));
  });

  it("entering without a provider opens its settings instead of a silent stage", async () => {
    const h = fixture({ setUp: false });
    await h.session.enter();
    expect(h.ports.openSettings).toHaveBeenCalledOnce();
    expect(h.ports.view.show).not.toHaveBeenCalled();
    expect(h.ports.keep).not.toHaveBeenCalled();
    expect(await h.session.availability()).toEqual({ available: false, reason: "God mode needs its own provider. Choose God mode to set it up." });
  });

  it("a paused driver is started, and the stage says so meanwhile", async () => {
    const h = fixture({ running: false });
    let release!: () => void;
    h.driver.wake.mockImplementationOnce(() => new Promise<void>(resolve => { release = () => { resolve(); }; }));
    const entering = h.session.enter();
    await vi.waitFor(() => expect(h.states().length).toBeGreaterThan(0));
    expect(h.states().at(-1)).toMatchObject({ driverThreadId: null, unavailable: "God mode is starting." });
    release(); await entering;
  });

  it("a driver that cannot start says why and the tiles still show", async () => {
    const h = fixture({ running: false });
    h.driver.wake.mockRejectedValueOnce(new Error("God mode could not be started."));
    await h.session.enter();
    expect(h.states().at(-1)).toMatchObject({ driverThreadId: null, unavailable: "God mode could not be started.", projects: FEED });
  });

  it("a driver that stops mid-session is reported on the next tick", async () => {
    const h = fixture();
    await h.session.enter();
    h.stop();
    h.tick()!(); await vi.waitFor(() => expect(h.states().at(-1)).toMatchObject({ driverThreadId: null,
      unavailable: "God mode's backend stopped. Leave God mode and enter again to restart it." }));
    expect(h.states().at(-1).projects).toEqual(FEED);
  });

  it("says when the driver is working on a request", async () => {
    const h = fixture();
    await h.session.enter();
    expect(h.states().at(-1)).toMatchObject({ busy: false });
    h.work(true);
    await h.session.refresh();
    expect(h.driver.request).toHaveBeenCalledWith("GET", "/v1/chat/threads/chat-00000000dddd/live");
    expect(h.states().at(-1)).toMatchObject({ busy: true });
  });

  it("the step follows the driver's live turn", async () => {
    const h = fixture();
    await h.session.enter();
    expect(h.states().at(-1)).toMatchObject({ busy: false, step: "" });
    h.work(true); h.step({ tool: "list_chats", project: "crucible" });
    await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ busy: true, step: "Listing chats in crucible…" });
  });

  it("the step clears when the turn ends", async () => {
    const h = fixture();
    await h.session.enter();
    h.work(true); h.step({ tool: "read_chat", project: "site" });
    await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ step: "Reading a chat in site…" });
    h.work(false);
    await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ busy: false, step: "" });
  });

  it("a tile opens its project's chat and shrinks to the bar", async () => {
    const h = fixture();
    await h.session.enter();
    await h.session.command("godMode/openTile", { projectId: P1 });
    expect(h.ports.openChat).toHaveBeenCalledWith(P1, "chat-00000000000b");
    expect(h.ports.view.show).toHaveBeenLastCalledWith("bar");
    expect(h.window.at(-1)).toMatchObject({ type: "desktop/godMode", mode: "bar" });
  });

  it("a tile that cannot open leaves the stage up and passes the reason on", async () => {
    const h = fixture();
    await h.session.enter();
    (h.ports.openChat as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error("Project folder is missing or its identity changed. Use Locate to choose its folder again."));
    await expect(h.session.command("godMode/openTile", { projectId: P1 })).rejects.toThrow("Project folder is missing");
    expect(h.ports.view.show).toHaveBeenLastCalledWith("stage");
    await expect(h.session.command("godMode/openTile", { projectId: "9".repeat(64) })).rejects.toThrow("That project is no longer open.");
  });

  it("the driver opening a chat by voice also shrinks to the bar", async () => {
    const h = fixture();
    await h.session.enter();
    h.session.observed("open_chat", true);
    await vi.waitFor(() => expect(h.ports.view.show).toHaveBeenLastCalledWith("bar"));
    h.session.observed("list_chats", true);
    expect((h.ports.view.show as ReturnType<typeof vi.fn>).mock.calls.filter(call => call[0] === "bar")).toHaveLength(1);
  });

  it("the bar expands back to the stage", async () => {
    const h = fixture();
    await h.session.enter();
    await h.session.command("godMode/openTile", { projectId: P1 });
    await h.session.command("godMode/expand", {});
    expect(h.ports.view.show).toHaveBeenLastCalledWith("stage");
    expect(h.window.at(-1)).toMatchObject({ mode: "stage" });
  });

  it("leaving ends god mode's voice, lets the driver pause again and stops the feed", async () => {
    const h = fixture();
    await h.session.enter();
    await h.session.command("godMode/leave", {});
    expect(h.ports.endVoice).toHaveBeenCalledOnce();
    expect(h.ports.keep).toHaveBeenLastCalledWith(false);
    expect(h.ports.view.hide).toHaveBeenCalledOnce();
    expect(h.ports.feed.reset).toHaveBeenCalledOnce();
    expect(h.tick()).toBeUndefined();
    expect(h.window.at(-1)).toMatchObject({ type: "desktop/godMode", mode: "off" });
  });

  it("typed words reach an idle driver and its answer streams back", async () => {
    const h = fixture();
    await h.session.enter();
    const typing = h.session.command("godMode/type", { requestId: "r1", text: "what is running?" });
    await vi.waitFor(() => expect(h.idle.hooks).toBeDefined());
    expect(h.voiceThread.sendIdle).toHaveBeenCalledWith("what is running?", undefined, expect.anything());
    h.idle.hooks!.chunk("Nothing "); h.idle.hooks!.chunk("is running.");
    const history = h.overlay.filter(payload => payload.type === "godMode/history").at(-1);
    expect(history.page).toBe("live");
    expect(history).not.toHaveProperty("nextBefore");
    expect(history.messages).toEqual([{ id: "typed-r1-you", role: "user", text: "what is running?" },
      { id: "typed-r1-crucible", role: "agent", text: "Nothing is running." }]);
    h.idle.hooks!.finish(); await typing;
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/typed", requestId: "r1", ok: true });
  });

  it("typed words that only started a screen task: the overlay knows of it before the request ends", async () => {
    const h = fixture();
    await h.session.enter();
    expect(h.states().at(-1)).toMatchObject({ screenTask: false });
    const typing = h.session.command("godMode/type", { requestId: "r1", text: "open Slack" });
    await vi.waitFor(() => expect(h.idle.hooks).toBeDefined());
    for (const state of ["running", "waiting", "paused"]) {
      h.screen({ id: "scr-1", state, step: "", summary: "", card: null });
      await h.session.refresh();
      expect(h.states().at(-1)).toMatchObject({ screenTask: true });
    }
    h.screen(null); await h.session.refresh();
    h.screen({ id: "scr-2", state: "running", step: "", summary: "", card: null });
    h.idle.hooks!.finish(); await typing;
    expect(h.overlay.slice(-2)).toEqual([expect.objectContaining({ type: "godMode/state", screenTask: true }),
      { type: "godMode/typed", requestId: "r1", ok: true }]);
    h.screen({ id: "scr-2", state: "done", step: "", summary: "Slack is open.", card: null });
    await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ screenTask: false });
  });

  it("typed words correct a driver that is already working", async () => {
    const h = fixture();
    await h.session.enter();
    h.voiceThread.snapshot.mockResolvedValueOnce({ active: true, turnId: "turn-1", processId: "p" });
    await h.session.command("godMode/type", { requestId: "r2", text: "also run the tests" });
    expect(h.voiceThread.sendIdle).not.toHaveBeenCalled();
    expect(h.voiceThread.submit).toHaveBeenCalledWith(expect.objectContaining({ text: "also run the tests", intent: "steer" }), expect.anything());
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/typed", requestId: "r2", ok: true });
  });

  it("typed words that cannot be sent say so", async () => {
    const h = fixture();
    await h.session.enter();
    const typing = h.session.command("godMode/type", { requestId: "r3", text: "status" });
    await vi.waitFor(() => expect(h.idle.hooks).toBeDefined());
    h.idle.hooks!.recover(); await typing;
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/typed", requestId: "r3", ok: false, error: "God mode could not take that. Try again." });
  });

  it("serves the earlier exchange oldest first", async () => {
    const h = fixture();
    await h.session.enter();
    await h.session.command("godMode/history", { before: null });
    expect(h.driver.request).toHaveBeenCalledWith("GET", "/v1/chat/threads/chat-00000000dddd/page", { query: { limit: 20 } });
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/history", page: "newest", nextBefore: 4, messages: [
      { id: "m5", role: "user", text: "status" }, { id: "m6", role: "agent", text: "Nothing is running." }] });
    await h.session.command("godMode/history", { before: 4 });
    expect(h.driver.request).toHaveBeenLastCalledWith("GET", "/v1/chat/threads/chat-00000000dddd/page", { query: { limit: 20, before: 4 } });
  });

  it("the folder picker is the app's own", async () => {
    const h = fixture();
    await h.session.enter();
    await h.session.command("godMode/openProjectPicker", {});
    expect(h.ports.openProjectPicker).toHaveBeenCalledOnce();
    await expect(h.session.command("godMode/openSettings", {})).rejects.toThrow("God mode does not know that command.");
  });

  it("the stage shows before the first read of the projects has finished", async () => {
    const h = fixture();
    let release!: () => void;
    (h.ports.feed.poll as ReturnType<typeof vi.fn>).mockImplementationOnce(() => new Promise(resolve => { release = () => resolve(FEED); }));
    const entering = h.session.enter();
    await vi.waitFor(() => expect(h.states().length).toBeGreaterThan(0));
    expect(h.states()[0]).toMatchObject({ mode: "stage", projects: null, notice: "" });
    release(); await entering;
    expect(h.states().at(-1)).toMatchObject({ projects: FEED });
  });

  it("a tile that cannot open says why on every tick until the user's next action", async () => {
    const h = fixture();
    await h.session.enter();
    (h.ports.openChat as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error("crucible is not set up yet."));
    await expect(h.session.command("godMode/openTile", { projectId: P1 })).rejects.toThrow();
    expect(h.states().at(-1)).toMatchObject({ mode: "stage", notice: "crucible is not set up yet." });
    await h.session.refresh(); await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ notice: "crucible is not set up yet." });
    await h.session.command("godMode/history", { before: null });
    expect(h.states().at(-1)).toMatchObject({ notice: "crucible is not set up yet." });
    await h.session.command("godMode/openProjectPicker", {});
    expect(h.states().at(-1)).toMatchObject({ notice: "" });
  });

  it("an overlay that fails to load lets the driver pause again", async () => {
    const h = fixture();
    (h.ports.view.show as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error("load failed"));
    await expect(h.session.enter()).rejects.toThrow("load failed");
    expect(h.ports.keep).toHaveBeenLastCalledWith(false);
  });

  it("the earlier exchange asked for before the driver runs arrives once it does", async () => {
    const h = fixture({ running: false });
    let release!: () => void;
    h.driver.wake.mockImplementationOnce(async () => { await new Promise<void>(resolve => { release = resolve; }); h.start(); });
    const entering = h.session.enter();
    await vi.waitFor(() => expect(h.states().length).toBeGreaterThan(0));
    await h.session.command("godMode/history", { before: null });
    expect(h.overlay.some(payload => payload.type === "godMode/history")).toBe(false);
    // An earlier page asked for meanwhile is answered at once, with the cursor unchanged.
    await h.session.command("godMode/history", { before: 9 });
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/history", page: "older", messages: [], nextBefore: 9 });
    release(); await entering;
    expect(h.overlay.filter(payload => payload.type === "godMode/history").at(-1)).toMatchObject({ page: "newest", nextBefore: 4 });
  });

  it("an earlier page that cannot be read is answered with nothing and logged", async () => {
    const h = fixture();
    await h.session.enter();
    h.driver.request.mockRejectedValueOnce(new Error("timeout"));
    await h.session.command("godMode/history", { before: 4 });
    expect(h.overlay.at(-1)).toEqual({ type: "godMode/history", page: "older", messages: [], nextBefore: 4 });
    expect(h.ports.log).toHaveBeenCalledWith(expect.stringContaining("timeout"));
  });
});


describe("announcements (god mode plan 6)", () => {
  const A = "chat-00000000000a", B = "chat-00000000000b";
  const finished = (threadId: string, endedAt = "2026-11-16T09:05:00Z", title = "Hero scene rewrite") =>
    thread({ threadId, title, lastTurn: { outcome: "completed", endedAt, turnKind: "user" } });
  const feedOf = (...threads: FeedThread[]): ProjectFeed[] => [{ id: P1, name: "crucible", paused: false, readOnly: "", threads }];
  async function entered(first: ProjectFeed[] = feedOf(thread({ threadId: A }), thread({ threadId: B }))) {
    const h = fixture();
    let current = first;
    (h.ports.feed.poll as ReturnType<typeof vi.fn>).mockImplementation(async () => current);
    await h.session.enter();
    return { ...h, show: async (next: ProjectFeed[]) => { current = next; await h.session.refresh(); } };
  }
  const said = (h: { ports: GodModeSessionPorts }) => (h.ports.say as ReturnType<typeof vi.fn>).mock.calls.map(call => call[0]);

  it("a finished chat is said after the batch window when quiet", async () => {
    const h = await entered();
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    expect(said(h)).toEqual([]);
    h.at(3000);
    await h.session.refresh();
    expect(said(h)).toEqual(['crucible finished "Hero scene rewrite".']);
    await h.session.refresh();
    expect(said(h)).toHaveLength(1);
  });

  it("events close together become one sentence", async () => {
    const h = await entered();
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(1000);
    await h.show(feedOf(finished(A), finished(B, "2026-11-16T09:06:00Z", "Footer")));
    h.at(3000);
    await h.session.refresh();
    expect(said(h)).toEqual(["crucible: 2 chats finished."]);
  });

  it("nothing is said while the user talks, the driver works or a reply is in progress", async () => {
    const h = await entered();
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(3000);
    await h.session.command("godMode/quiet", { quiet: false });
    await h.session.refresh();
    h.work(true);
    await h.session.refresh(); // the 2 s read learns the driver is busy
    await h.session.command("godMode/quiet", { quiet: true });
    expect(said(h)).toEqual([]);
    h.work(false);
    (h.ports.replying as ReturnType<typeof vi.fn>).mockReturnValue(true);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    (h.ports.replying as ReturnType<typeof vi.fn>).mockReturnValue(false);
    await h.session.refresh();
    expect(said(h)).toEqual(['crucible finished "Hero scene rewrite".']);
  });

  it("a quiet that arrives after the window says what was waiting", async () => {
    const h = await entered();
    await h.session.command("godMode/quiet", { quiet: false });
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(3000);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    await h.session.command("godMode/quiet", { quiet: true });
    expect(said(h)).toEqual(['crucible finished "Hero scene rewrite".']);
  });

  it("an answered card is not said", async () => {
    const h = await entered();
    await h.show(feedOf(thread({ threadId: A, pendingGates: 1, gateKinds: ["command"] }), thread({ threadId: B })));
    h.at(3000);
    await h.show(feedOf(thread({ threadId: A }), thread({ threadId: B })));
    expect(said(h)).toEqual([]);
  });

  it("an item older than five minutes is dropped", async () => {
    const h = await entered();
    await h.session.command("godMode/quiet", { quiet: false });
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(300_001);
    await h.session.command("godMode/quiet", { quiet: true });
    expect(said(h)).toEqual([]);
  });

  it("the chat on screen with the Bar up is not said; on the Stage it is", async () => {
    const h = await entered();
    await h.session.command("godMode/openTile", { projectId: P1 });
    (h.ports.onScreen as ReturnType<typeof vi.fn>).mockReturnValue({ projectId: P1, threadId: A });
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(3000);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    await h.session.command("godMode/expand", {});
    await h.show(feedOf(finished(A, "2026-11-16T09:30:00Z"), thread({ threadId: B })));
    h.at(6000);
    await h.session.refresh();
    expect(said(h)).toEqual(['crucible finished "Hero scene rewrite".']);
  });

  it("with no voice session it is shown as Crucible's line", async () => {
    const h = await entered();
    (h.ports.say as ReturnType<typeof vi.fn>).mockReturnValue(false);
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(3000);
    await h.session.refresh();
    expect(h.overlay.filter(payload => payload.type === "godMode/history").at(-1)).toEqual({ type: "godMode/history", page: "live",
      messages: [{ id: expect.stringMatching(/^announce-/), role: "agent", text: 'crucible finished "Hero scene rewrite".' }] });
  });

  it("announcements off: nothing is queued, and turning them on starts fresh", async () => {
    const h = await entered();
    expect(h.session.setAnnouncements(false)).toBe(true);
    expect(h.states().at(-1)).toMatchObject({ announcements: false });
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.at(3000);
    await h.session.refresh();
    expect(h.session.setAnnouncements(true)).toBe(true);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    expect(h.states().at(-1)).toMatchObject({ announcements: true });
  });

  it("turning announcements off or on needs god mode to be on", () => {
    expect(fixture().session.setAnnouncements(false)).toBe(false);
  });

  it("leaving clears the queue and the detector", async () => {
    const h = await entered();
    await h.show(feedOf(finished(A), thread({ threadId: B })));
    h.session.setAnnouncements(false);
    h.session.leave();
    await h.session.enter();
    expect(h.states().at(-1)).toMatchObject({ announcements: true });
    h.at(3000);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
  });

  it("the quiet message does not clear a tile's notice", async () => {
    const h = await entered();
    (h.ports.openChat as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error("crucible is not set up yet."));
    await expect(h.session.command("godMode/openTile", { projectId: P1 })).rejects.toThrow();
    await h.session.command("godMode/quiet", { quiet: false });
    expect(h.states().at(-1)).toMatchObject({ notice: "crucible is not set up yet." });
  });
});

describe("screen tasks (god mode eyes plan 1)", () => {
  const SUMMARY = "Safari shows the sign-in page.";
  const task = (state: string, id = "scr-00000001", summary = state === "running" ? "" : SUMMARY) =>
    ({ id, goal: "read Safari", mode: "read", state, step: "Looking at Safari", summary });
  async function entered(first: unknown = null) {
    const h = fixture();
    h.screen(first);
    await h.session.enter();
    return { ...h, read: async (next: unknown) => { h.screen(next); await h.session.refresh(); } };
  }
  const said = (h: { ports: GodModeSessionPorts }) => (h.ports.say as ReturnType<typeof vi.fn>).mock.calls.map(call => call[0]);

  it("screen step shows while running, with or without a driver turn", async () => {
    const h = await entered(task("running"));
    expect(h.states().at(-1)).toMatchObject({ busy: false, step: "Looking at Safari…" });
    h.work(true); h.step({ tool: "list_chats", project: "crucible" });
    await h.session.refresh();
    expect(h.states().at(-1)).toMatchObject({ busy: true, step: "Looking at Safari…" });
    await h.read(task("done"));
    expect(h.states().at(-1)).toMatchObject({ step: "Listing chats in crucible…" });
  });

  it("speaks the summary once when the task ends, done or failed", async () => {
    const h = await entered(task("running"));
    await h.read(task("done"));
    await h.read(task("done"));
    await h.read(task("running"));
    await h.read(task("done"));
    expect(said(h)).toEqual([SUMMARY]);
    await h.read(task("failed", "scr-00000002", "I could not read the screen."));
    expect(said(h)).toEqual([SUMMARY, "I could not read the screen."]);
  });

  it("a task already finished when first seen is not spoken", async () => {
    const h = await entered(task("done"));
    await h.session.refresh();
    expect(said(h)).toEqual([]);
  });

  it("a quick task that starts and ends between two reads is spoken", async () => {
    const h = await entered();
    await h.read(task("done"));
    expect(said(h)).toEqual([SUMMARY]);
  });

  it("a missed read changes nothing, on entering too", async () => {
    const h = fixture();
    h.screen(task("done"));
    h.driver.request.mockRejectedValueOnce(new Error("timeout"));
    await h.session.enter();
    await h.session.refresh(); // the first successful read: the task had already finished
    expect(said(h)).toEqual([]);
    h.screen(task("running", "scr-00000002"));
    await h.session.refresh();
    h.driver.request.mockRejectedValueOnce(new Error("timeout"));
    h.screen(task("done", "scr-00000002"));
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    await h.session.refresh();
    expect(said(h)).toEqual([SUMMARY]);
  });

  it("a stopped task is not spoken", async () => {
    const h = await entered(task("running"));
    await h.read(task("stopped"));
    expect(said(h)).toEqual([]);
  });

  it("a malformed task is ignored", async () => {
    const h = await entered();
    await h.read({ id: "scr-00000001", state: "done", summary: 7, step: "" });
    await h.read({ ...task("running"), step: null });
    expect(h.states().at(-1)).toMatchObject({ step: "" });
    expect(said(h)).toEqual([]);
  });

  it("waits for quiet, a newer summary replacing one still waiting, and announcements off does not silence it", async () => {
    const h = await entered();
    h.session.setAnnouncements(false);
    await h.session.command("godMode/quiet", { quiet: false });
    await h.read(task("done"));
    await h.read(task("done", "scr-00000002", "The build passed."));
    h.at(600_000);
    h.work(true);
    await h.session.refresh();
    await h.session.command("godMode/quiet", { quiet: true });
    h.work(false);
    (h.ports.replying as ReturnType<typeof vi.fn>).mockReturnValue(true);
    await h.session.refresh();
    expect(said(h)).toEqual([]);
    (h.ports.replying as ReturnType<typeof vi.fn>).mockReturnValue(false);
    await h.session.refresh();
    expect(said(h)).toEqual(["The build passed."]);
  });

  it("goes before queued announcements", async () => {
    const h = fixture();
    const feed = (threads: FeedThread[]): ProjectFeed[] => [{ id: P1, name: "crucible", paused: false, readOnly: "", threads }];
    const poll = h.ports.feed.poll as ReturnType<typeof vi.fn>;
    poll.mockResolvedValue(feed([thread({})]));
    await h.session.enter();
    await h.session.command("godMode/quiet", { quiet: false });
    poll.mockResolvedValue(feed([thread({ title: "Footer", lastTurn: { outcome: "completed", endedAt: "2026-11-16T09:05:00Z", turnKind: "user" } })]));
    h.screen(task("done"));
    await h.session.refresh();
    h.at(3000);
    await h.session.command("godMode/quiet", { quiet: true });
    expect(said(h)).toEqual([SUMMARY]);
    await h.session.refresh();
    expect(said(h)).toEqual([SUMMARY, 'crucible finished "Footer".']);
  });

  it("falls back to a history line when voice can't speak", async () => {
    const h = await entered(task("running"));
    (h.ports.say as ReturnType<typeof vi.fn>).mockReturnValue(false);
    await h.read(task("done"));
    expect(h.overlay.filter(payload => payload.type === "godMode/history").at(-1)).toEqual({ type: "godMode/history", page: "live",
      messages: [{ id: expect.stringMatching(/^announce-/), role: "agent", text: SUMMARY }] });
  });

  it("leaving drops a summary still waiting", async () => {
    const h = await entered();
    await h.session.command("godMode/quiet", { quiet: false });
    await h.read(task("done"));
    h.session.leave();
    await h.session.enter();
    await h.session.command("godMode/quiet", { quiet: true });
    expect(said(h)).toEqual([]);
  });

  describe("a task that needs the user", () => {
    const NEEDED = "I need your approval. Send this message? It's on the card.";
    const card = (id = "card-1", title = "Send this message?") => ({ id, kind: "send", title });
    const drive = (state: string, open: unknown = null, id = "scr-00000009") => ({ ...task("running", id), mode: "drive", state,
      running: true, step: "Pressing Send", card: open });
    const speaking = (h: { session: GodModeSession }, on: boolean) => h.session.command("godMode/quiet", { quiet: !on });

    it("the step says who it waits for, with or without a driver turn", async () => {
      const h = await entered();
      await h.read(drive("running"));
      expect(h.states().at(-1)).toMatchObject({ step: "Pressing Send…" });
      h.work(true); h.step({ tool: "list_chats", project: null });
      await h.read(drive("waiting", card()));
      expect(h.states().at(-1)).toMatchObject({ step: "Waiting for you" });
      await h.read(drive("paused"));
      expect(h.states().at(-1)).toMatchObject({ step: "Paused" });
    });

    it("asks once per card, and again for the next one", async () => {
      const h = await entered();
      await h.read(drive("running"));
      await h.read(drive("waiting", card()));
      await h.read(drive("waiting", card()));
      await h.read(drive("running"));
      expect(said(h)).toEqual([NEEDED]);
      await h.read(drive("waiting", card("card-2", "Go on with this step?")));
      expect(said(h)).toEqual([NEEDED, "I need your approval. Go on with this step? It's on the card."]);
      expect((h.ports.say as ReturnType<typeof vi.fn>).mock.calls.map(call => call[1])).toEqual([true, true]);
    });

    it("says only the title, whatever else the card holds", async () => {
      const h = await entered();
      await h.read(drive("waiting", { ...card(), content: ["Running late, Dana"], facts: [["To", "Anna"]] }));
      expect(said(h)).toEqual([NEEDED]);
      expect(JSON.stringify(h.overlay)).not.toMatch(/Dana|Anna/);
    });

    it("waits until the user stops speaking, with updates off too", async () => {
      const h = await entered();
      h.session.setAnnouncements(false);
      await speaking(h, true);
      await h.read(drive("waiting", card()));
      expect(said(h)).toEqual([]);
      await speaking(h, false);
      expect(said(h)).toEqual([NEEDED]);
    });

    it("says nothing when the card closed while the user spoke, even before the next read", async () => {
      const h = await entered();
      await speaking(h, true);
      await h.read(drive("waiting", card()));
      h.screen(drive("running"));
      await speaking(h, false);
      expect(said(h)).toEqual([]);
    });

    it("says nothing when it can't check whether the card is still open", async () => {
      const h = await entered();
      await speaking(h, true);
      await h.read(drive("waiting", card()));
      h.driver.request.mockRejectedValueOnce(new Error("timeout"));
      await speaking(h, false);
      expect(said(h)).toEqual([]);
      await h.session.refresh();
      expect(said(h)).toEqual([NEEDED]);
    });

    it("goes before an older answer still waiting", async () => {
      const h = await entered();
      await speaking(h, true);
      await h.read(task("done"));
      await h.read(drive("waiting", card()));
      await speaking(h, false);
      await h.session.refresh();
      expect(said(h)).toEqual([NEEDED, SUMMARY]);
    });

    it("the summary is still said once after a card", async () => {
      const h = await entered();
      await h.read(drive("waiting", card()));
      await h.read({ ...drive("done"), running: false, summary: "I sent it." });
      await h.session.refresh();
      expect(said(h)).toEqual([NEEDED, "I sent it."]);
    });

    it("leaving, and coming back before the task has stopped, says nothing about its card", async () => {
      const h = await entered();
      await speaking(h, true);
      await h.read(drive("waiting", card()));
      h.session.leave();
      await h.session.enter();
      await speaking(h, false);
      await h.session.refresh();
      expect(said(h)).toEqual([]);
    });

    it("a driver that stopped, or a new conversation, leaves no line behind", async () => {
      const stopped = await entered();
      await speaking(stopped, true);
      await stopped.read(drive("waiting", card()));
      stopped.stop();
      await speaking(stopped, false);
      stopped.start();
      await stopped.read(null);
      expect(said(stopped)).toEqual([]);
      const reset = await entered();
      await speaking(reset, true);
      await reset.read(drive("waiting", card()));
      reset.driver.driverThreadId.mockResolvedValue("chat-00000000eeee");
      reset.screen(null);
      await speaking(reset, false);
      expect(said(reset)).toEqual([]);
    });

    it("a card it can't read is not announced, and the step still shows", async () => {
      const h = await entered();
      await h.read(drive("waiting", { id: "card-1", kind: "send", title: 7 }));
      await h.read(drive("waiting", "card-1"));
      await h.read(drive("waiting", card("card-1", " ")));
      expect(said(h)).toEqual([]);
      expect(h.states().at(-1)).toMatchObject({ step: "Waiting for you" });
    });
  });

  it("leaving stops the screen task without waiting for the answer", async () => {
    const h = await entered(task("running"));
    h.driver.stopScreen.mockImplementation(() => new Promise<never>(() => {}));
    h.session.leave();
    expect(h.driver.stopScreen).toHaveBeenCalledOnce();
    expect(h.ports.view.hide).toHaveBeenCalledOnce();
    expect(h.window.at(-1)).toMatchObject({ mode: "off" });
  });

  it("leaving stops a screen task that was never seen: the last read can be out of date or have failed", async () => {
    const idle = await entered();
    idle.session.leave();
    expect(idle.driver.stopScreen).toHaveBeenCalledOnce();
    const unread = fixture();
    unread.driver.request.mockRejectedValue(new Error("offline"));
    await unread.session.enter();
    unread.session.leave();
    expect(unread.driver.stopScreen).toHaveBeenCalledOnce();
  });
});

describe("hold to talk", () => {
  it("turns the key on when god mode is entered with hold to talk, and off on leaving", async () => {
    const h = fixture(); h.choose("hold");
    expect(h.talkKey()).toEqual([]); // god mode is off: nothing is watched for it
    await h.session.enter();
    expect(h.states().every(state => state.microphone === "hold")).toBe(true);
    expect(new Set(h.talkKey())).toEqual(new Set([true]));
    const asked = h.talkKey().length; h.tick()!(); await vi.waitFor(() => expect(h.talkKey().length).toBeGreaterThan(asked)); // the helper may have stopped
    h.session.leave(); expect(h.talkKey().at(-1)).toBe(false);
    const { followTalkKey, view } = h.ports;
    // While the overlay is still there to be told that a hold ended.
    expect(vi.mocked(followTalkKey).mock.invocationCallOrder.at(-1)!).toBeLessThan(vi.mocked(view.hide).mock.invocationCallOrder[0]!);
  });

  it("always listening, the key is never asked for", async () => {
    const h = fixture(); await h.session.enter(); h.tick()!(); await h.session.refresh(); h.session.leave();
    expect(h.talkKey()).not.toContain(true);
    expect(h.states().at(-1)).toMatchObject({ microphone: "open" });
  });

  it("changing the setting applies to the running session", async () => {
    const h = fixture(); await h.session.enter();
    h.choose("hold"); expect(h.states().at(-1)).toMatchObject({ microphone: "hold" }); expect(h.talkKey().at(-1)).toBe(true);
    h.choose("open"); expect(h.states().at(-1)).toMatchObject({ microphone: "open" }); expect(h.talkKey().at(-1)).toBe(false);
  });
});

describe("the choices under Settings › God mode", () => {
  const withFile = async (run: (file: string) => Promise<void>) => {
    const directory = mkdtempSync(join(tmpdir(), "god-mode-choices-"));
    try { await run(join(directory, "preferences.json")); } finally { rmSync(directory, { recursive: true, force: true }); }
  };
  const OFF = { approvals: "click", microphone: "open", pictures: "off", approvalsError: "", microphoneError: "", picturesError: "" };

  it("asks for a click, with an open microphone, until the user changes it, and stays changed", () => withFile(async file => {
    const choices = new GodModePreferences(new JsonState(file)); expect(choices.read()).toEqual(OFF);
    await choices.change({ approvals: "voice" }); expect(choices.read()).toEqual({ ...OFF, approvals: "voice" });
    await choices.change({ microphone: "hold" });
    expect(new GodModePreferences(new JsonState(file)).read()).toEqual({ ...OFF, approvals: "voice", microphone: "hold" });
    expect(JSON.parse(readFileSync(file, "utf8"))).toEqual({ "godMode.approvals": "voice", "godMode.microphone": "hold" });
  }));

  it("shows no pictures until the user switches them on; off counts even when it can't be saved", () => withFile(async file => {
    const choices = new GodModePreferences(new JsonState(file)); await choices.change({ pictures: "on" });
    expect(new GodModePreferences(new JsonState(file)).read()).toEqual({ ...OFF, pictures: "on" });
    writeFileSync(file, JSON.stringify({ "godMode.pictures": true }));
    expect(new GodModePreferences(new JsonState(file)).read().pictures).toBe("off");
  }));

  it.each(["true", 1, null, {}, "held"])("what can't be read (%j) is the default", value => withFile(async file => {
    writeFileSync(file, JSON.stringify({ "godMode.approvals": value, "godMode.microphone": value }));
    expect(new GodModePreferences(new JsonState(file)).read()).toEqual(OFF);
  }));

  it("\"click\" that can't be saved counts now, says so, and is saved with the next change", async () => {
    const saved: Record<string, unknown> = { "godMode.approvals": "voice" }; let isFull = true;
    const state = { get: (key: string) => saved[key], update: async (key: string, value: unknown) => { if (isFull) throw new Error("The disk is full."); saved[key] = value; } } as unknown as JsonState;
    const choices = new GodModePreferences(state), untilRestart = "Counts until Crucible restarts. The change could not be saved.";
    await expect(choices.change({ approvals: "click" })).rejects.toThrow("The disk is full.");
    expect(choices.read()).toEqual({ ...OFF, approvalsError: untilRestart });
    await expect(choices.change({ approvals: "voice" })).rejects.toThrow("The disk is full."); // never on unsaved
    expect(choices.read()).toEqual({ ...OFF, approvalsError: untilRestart });
    isFull = false; await choices.change({ microphone: "hold" });
    expect(saved).toEqual({ "godMode.approvals": "click", "godMode.microphone": "hold" });
    expect(choices.read()).toEqual({ ...OFF, microphone: "hold" });
  });

  it("the old switch for approving by voice was never released and counts for nothing", () => withFile(async file => {
    writeFileSync(file, JSON.stringify({ "godMode.voiceApproval": true }));
    expect(new GodModePreferences(new JsonState(file)).read()).toEqual(OFF);
  }));

  it("from \"never\" to \"voice\" counts at once too, and \"never\" only once saved", async () => {
    const saved: Record<string, unknown> = { "godMode.approvals": "never" };
    const state = { get: (key: string) => saved[key], update: async () => { throw new Error("The disk is full."); } } as unknown as JsonState;
    const choices = new GodModePreferences(state); expect(choices.read().approvals).toBe("never");
    await expect(choices.change({ approvals: "voice" })).rejects.toThrow(); expect(choices.read().approvals).toBe("voice");
    await expect(choices.change({ approvals: "never" })).rejects.toThrow(); expect(choices.read().approvals).toBe("voice");
  });

  it("more that can't be saved doesn't count, says so until a save works, and does not begin later by itself", async () => {
    const saved: Record<string, unknown> = {}; let isFull = true;
    const state = { get: (key: string) => saved[key], update: async (key: string, value: unknown) => { if (isFull) throw new Error("The disk is full."); saved[key] = value; } } as unknown as JsonState;
    const choices = new GodModePreferences(state);
    await expect(choices.change({ approvals: "voice" })).rejects.toThrow("The disk is full.");
    expect(choices.read()).toEqual({ ...OFF, approvalsError: "The change could not be saved." });
    isFull = false; await choices.change({ microphone: "hold" });
    expect(saved).toEqual({ "godMode.microphone": "hold" }); expect(choices.read()).toEqual({ ...OFF, microphone: "hold" });
  });

  it("a microphone choice that can't be saved says so in its own place; hold counts at once, open only once saved", async () => {
    const saved: Record<string, unknown> = {}; let isFull = true;
    const state = { get: (key: string) => saved[key], update: async (key: string, value: unknown) => { if (isFull) throw new Error("The disk is full."); saved[key] = value; } } as unknown as JsonState;
    const choices = new GodModePreferences(state), untilRestart = "Counts until Crucible restarts. The change could not be saved.";
    await expect(choices.change({ microphone: "hold" })).rejects.toThrow("The disk is full.");
    expect(choices.read()).toEqual({ ...OFF, microphone: "hold", microphoneError: untilRestart });
    isFull = false; await choices.change({ approvals: "voice" });
    expect(saved).toEqual({ "godMode.approvals": "voice", "godMode.microphone": "hold" });
    expect(choices.read()).toEqual({ ...OFF, approvals: "voice", microphone: "hold" });
    isFull = true; await expect(choices.change({ microphone: "open" })).rejects.toThrow("The disk is full.");
    expect(choices.read()).toEqual({ ...OFF, approvals: "voice", microphone: "hold", microphoneError: "The change could not be saved." });
  });

  it("the command takes only those two, as they are meant", () => {
    const type = "desktop/godModeSettingsChange";
    expect(parsePayload({ type, approvals: "voice" })).toEqual({ type, approvals: "voice" });
    expect(parsePayload({ type, microphone: "hold" })).toEqual({ type, microphone: "hold" });
    for (const wrong of [{ approvals: "always" }, { microphone: "off" }, { approvals: "voice", other: 1 }]) expect(() => parsePayload({ type, ...wrong })).toThrow();
    expect(godModeCommands).not.toHaveProperty([type]);
  });
});
