import { describe, expect, it, vi } from "vitest";
import { CHAT_ID, DriverBridge, type BackendReply, type DriverProject, type ProjectFacts } from "../src/driver/bridge.js";

type Reply = BackendReply | Error;
type Script = (method: string, path: string, options?: { query?: Record<string, unknown>; body?: unknown; detach?: boolean }) => Reply;
export interface FakeProject extends DriverProject {
  requests: Array<{ method: string; path: string; query?: Record<string, unknown>; body?: unknown; detach?: boolean }>;
  woken: number; refreshes: number; isRunning: boolean; isOpen: boolean;
}
const OWNER: ProjectFacts = { setUp: true, role: "owner", trusted: true };
export function project(over: Partial<{ id: string; name: string; open: boolean; running: boolean; facts: ProjectFacts;
  script: Script; wake: () => Promise<void> }> = {}): FakeProject {
  const fake: FakeProject = {
    id: over.id ?? "a", name: over.name ?? "crucible", root: `/work/${over.name ?? "crucible"}`,
    requests: [], woken: 0, refreshes: 0, isRunning: over.running ?? true, isOpen: over.open ?? true,
    open: () => fake.isOpen, running: () => fake.isRunning,
    facts: async () => over.facts ?? OWNER,
    wake: over.wake ?? (async () => { fake.woken++; fake.isRunning = true; }),
    request: async (method, path, options) => {
      fake.requests.push({ method, path, ...options });
      const reply = (over.script ?? (() => ({ status: 200, body: {} })))(method, path, options);
      if (reply instanceof Error) throw reply;
      return reply;
    },
    processId: async () => "proc-1", refreshed: () => { fake.refreshes++; },
  };
  return fake;
}
export function bridge(projects: DriverProject[], openChat = vi.fn(async () => true), setAnnouncements = vi.fn((_on: boolean) => true)) {
  const log = vi.fn();
  return { b: new DriverBridge({ projects: () => projects, openChat, log, setAnnouncements }), openChat, log, setAnnouncements };
}
const CHAT = "chat-0123456789ab";

describe("god mode bridge: projects and admission", () => {
  it("lists projects with state and why one cannot be driven", async () => {
    const { b } = bridge([
      project({ id: "a", name: "crucible" }),
      project({ id: "b", name: "docs", running: false }),
      project({ id: "c", name: "site", open: false }),
      project({ id: "d", name: "api", facts: { setUp: true, role: "observer", trusted: true } }),
      project({ id: "e", name: "lab", facts: { setUp: true, role: "owner", trusted: false } }),
      project({ id: "f", name: "new", facts: { setUp: false, role: "unknown", trusted: false } }),
    ]);
    expect(await b.handle("list_projects", {})).toEqual({ ok: true, result: { projects: [
      { id: "a", name: "crucible", state: "loaded", drivable: true, reason: "" },
      { id: "b", name: "docs", state: "paused", drivable: true, reason: "" },
      { id: "c", name: "site", state: "not_loaded", drivable: false, reason: "site is not open; open it in the app first." },
      { id: "d", name: "api", state: "loaded", drivable: false, reason: "api is open in another Crucible client; I can read it but not drive it." },
      { id: "e", name: "lab", state: "loaded", drivable: false, reason: "lab is not trusted yet; trust it in the app before I can drive it." },
      { id: "f", name: "new", state: "loaded", drivable: false, reason: "new is not set up yet." },
    ] } });
  });

  it("admission: what may be read and what may be driven", async () => {
    const { b } = bridge([]);
    const cases: Array<[Parameters<typeof project>[0], boolean, boolean]> = [
      [{}, true, true],
      [{ open: false }, false, false],
      [{ facts: { setUp: false, role: "owner", trusted: true } }, false, false],
      [{ facts: { setUp: true, role: "observer", trusted: true } }, true, false],
      [{ facts: { setUp: true, role: "unknown", trusted: true } }, true, false],
      [{ facts: { setUp: true, role: "owner", trusted: false } }, true, false],
    ];
    for (const [over, read, drive] of cases) {
      const got = await b.admission(project(over));
      expect([got.read, got.drive]).toEqual([read, drive]);
      expect(got.reason === "").toBe(drive);
    }
  });

  it("does not ask a closed project for its facts", async () => {
    const closed = project({ open: false });
    closed.facts = vi.fn(async () => { throw new Error("no host"); });
    const { b } = bridge([closed]);
    expect((await b.admission(closed)).reason).toBe("crucible is not open; open it in the app first.");
    expect(closed.facts).not.toHaveBeenCalled();
  });

  it("refuses ids that are not ids before any request", async () => {
    const p = project({ id: "a" });
    const { b } = bridge([p]);
    expect(CHAT_ID.test(CHAT)).toBe(true);
    for (const chat_id of ["../../v1/tasks", "chat-1/stop", `${CHAT}?x=1`, `${CHAT}\n`, "", 7, null])
      expect(await b.handle("chat_summary", { project: "a", chat_id })).toEqual({ ok: false, error: "I don't know that chat." });
    for (const id of ["nope", "", 7, undefined, "a/../b"])
      expect(await b.handle("chat_summary", { project: id, chat_id: CHAT }))
        .toEqual({ ok: false, error: "I don't know that project. Open projects: crucible (a)." });
    expect(p.requests).toEqual([]);
  });

  it("never throws: an unknown op and an internal error are sentences", async () => {
    const broken = project();
    broken.facts = async () => { throw new Error("boom"); };
    const { b, log } = bridge([broken]);
    expect(await b.handle("format_disk", {})).toEqual({ ok: false, error: "God mode cannot do that." });
    expect(await b.handle("list_projects", {})).toEqual({ ok: false, error: "Something went wrong in the app while doing that." });
    expect(log).toHaveBeenCalledWith(expect.stringContaining("boom"));
  });
});

const thread = (id: string, over: Record<string, unknown> = {}) => ({
  thread_id: `chat-${id.padStart(12, "0")}`, title: `Chat ${id}`, message_count: 3, turn_active: false,
  pending_gates: 0, gate_kinds: [], updated_at: "2026-11-14T10:00:00Z", last_turn: null, ...over });
const threads = (...items: object[]): Script => (_m, path) =>
  path === "/v1/chat/threads" ? { status: 200, body: { threads: items } } : { status: 500, body: {} };

describe("god mode bridge: reading chats", () => {
  it("lists chats across running projects, newest first, with paging and state", async () => {
    const a = project({ id: "a", name: "crucible", script: threads(
      thread("1", { updated_at: "2026-11-14T10:03:00Z", pending_gates: 1, gate_kinds: ["command"], turn_active: true }),
      thread("2", { updated_at: "2026-11-14T10:01:00Z", last_turn: { outcome: "failed" } })) });
    const d = project({ id: "d", name: "docs", script: threads(
      thread("3", { updated_at: "2026-11-14T10:02:00Z", turn_active: true })) });
    const { b } = bridge([a, d]);
    const all = await b.handle("list_chats", { project: null, limit: 20, offset: 0 });
    expect(all).toEqual({ ok: true, result: { remaining: 0, unchecked: [], chats: [
      { project: "a", project_name: "crucible", chat_id: "chat-000000000001", title: "Chat 1", state: "waiting",
        gate_kinds: ["command"], last_outcome: null, updated_at: "2026-11-14T10:03:00Z", message_count: 3 },
      { project: "d", project_name: "docs", chat_id: "chat-000000000003", title: "Chat 3", state: "working",
        gate_kinds: [], last_outcome: null, updated_at: "2026-11-14T10:02:00Z", message_count: 3 },
      { project: "a", project_name: "crucible", chat_id: "chat-000000000002", title: "Chat 2", state: "idle",
        gate_kinds: [], last_outcome: "failed", updated_at: "2026-11-14T10:01:00Z", message_count: 3 },
    ] } });
    expect(a.requests[0]).toEqual({ method: "GET", path: "/v1/chat/threads", query: { workspace: "/work/crucible" } });
    const page = await b.handle("list_chats", { project: null, limit: 1, offset: 1 });
    expect(page.ok && [(page.result.chats as Array<{ chat_id: string }>).map(c => c.chat_id), page.result.remaining])
      .toEqual([["chat-000000000003"], 1]);
  });

  it("a paused project's chats come from the last listing, and it is not woken", async () => {
    const a = project({ id: "a", script: threads(thread("1")) });
    const { b } = bridge([a]);
    await b.handle("list_chats", { project: null, limit: 20, offset: 0 });
    a.isRunning = false;
    const again = await b.handle("list_chats", { project: null, limit: 20, offset: 0 });
    expect(again.ok && (again.result.chats as unknown[]).length).toBe(1);
    expect([a.woken, a.requests.length]).toEqual([0, 1]);
  });

  it("a paused project with no listing yet is named as unchecked, not silently left out", async () => {
    const never = project({ id: "n", name: "never-listed", running: false });
    const listed = project({ id: "a", name: "crucible", script: threads(thread("1")) });
    const { b } = bridge([listed, never]);
    expect(await b.handle("list_chats", { project: null, limit: 20, offset: 0 })).toEqual({ ok: true, result: {
      chats: [expect.objectContaining({ chat_id: "chat-000000000001" })], remaining: 0,
      unchecked: [{ project: "n", project_name: "never-listed" }] } });
    expect([never.woken, never.requests.length]).toEqual([0, 0]);
    // Once it has been listed, its last listing stands in for it while paused.
    never.isRunning = true;
    await b.handle("list_chats", { project: "n", limit: 20, offset: 0 });
    never.isRunning = false;
    const later = await b.handle("list_chats", { project: null, limit: 20, offset: 0 });
    expect(later.ok && later.result.unchecked).toEqual([]);
  });

  it("a page is never asked for more messages than the backend serves", async () => {
    const a = project({ id: "a", script: () => ({ status: 200, body: { messages: [] } }) });
    const { b } = bridge([a]);
    for (const limit of [30, 0, null]) await b.handle("read_chat", { project: "a", chat_id: CHAT, limit });
    expect(a.requests.map(r => r.query?.limit)).toEqual([20, 1, 10]);
  });

  it("naming a paused project wakes it for a list, a search, a summary and a page", async () => {
    for (const [op, args] of [
      ["list_chats", { limit: 20, offset: 0 }], ["search_chats", { query: "x", limit: 8 }],
      ["chat_summary", { chat_id: CHAT }], ["read_chat", { chat_id: CHAT, before: null, limit: 10 }]] as const) {
      const p = project({ id: "a", running: false, script: () => ({ status: 200, body: { threads: [], hits: [] } }) });
      expect((await bridge([p]).b.handle(op, { project: "a", ...args })).ok).toBe(true);
      expect(p.woken).toBe(1);
    }
  });

  it("search merges hits from running projects only and adds the project", async () => {
    const hit = (chat: string, timestamp: string) => ({ chat_id: chat, title: "T", index: 1, role: "user", snippet: "needle", timestamp });
    const a = project({ id: "a", name: "crucible", script: () => ({ status: 200, body: { hits: [hit("chat-000000000001", "2026-11-14T09:00:00Z")] } }) });
    const d = project({ id: "d", name: "docs", script: () => ({ status: 200, body: { hits: [hit("chat-000000000002", "2026-11-14T10:00:00Z")] } }) });
    const paused = project({ id: "p", name: "paused", running: false });
    const { b } = bridge([a, d, paused]);
    const found = await b.handle("search_chats", { query: "needle", project: null, limit: 8 });
    expect(found).toEqual({ ok: true, result: { hits: [
      { ...hit("chat-000000000002", "2026-11-14T10:00:00Z"), project: "d", project_name: "docs" },
      { ...hit("chat-000000000001", "2026-11-14T09:00:00Z"), project: "a", project_name: "crucible" }] } });
    expect(a.requests[0]).toEqual({ method: "GET", path: "/v1/chat/history/search", query: { workspace: "/work/crucible", query: "needle", limit: 8 } });
    expect([paused.woken, paused.requests.length]).toEqual([0, 0]);
    const one = await b.handle("search_chats", { query: "needle", project: null, limit: 1 });
    expect(one.ok && (one.result.hits as unknown[]).length).toBe(1);
    expect(await b.handle("search_chats", { query: "  ", project: null, limit: 8 })).toEqual({ ok: false, error: "That request was not complete." });
  });

  it("summary and page pass through, and a missing chat is a plain sentence", async () => {
    const summary = { title: "Auth", state_label: "working", text: "First request:\nfix auth" };
    const page = { title: "Auth", messages: [], next_before: null, tool_calls_omitted: 0 };
    const a = project({ id: "a", script: (_m, path) => path.endsWith("/summary") ? { status: 200, body: summary } : { status: 200, body: page } });
    const { b } = bridge([a]);
    expect(await b.handle("chat_summary", { project: "a", chat_id: CHAT })).toEqual({ ok: true, result: summary });
    expect(await b.handle("read_chat", { project: "a", chat_id: CHAT, before: 7, limit: 5 })).toEqual({ ok: true, result: page });
    expect(a.requests.map(r => [r.path, r.query])).toEqual([
      [`/v1/chat/threads/${CHAT}/summary`, undefined], [`/v1/chat/threads/${CHAT}/page`, { before: 7, limit: 5 }]]);
    const gone = project({ id: "a", script: () => ({ status: 404, body: {} }) });
    for (const op of ["chat_summary", "read_chat"])
      expect(await bridge([gone]).b.handle(op, { project: "a", chat_id: CHAT })).toEqual({ ok: false, error: "That chat no longer exists." });
  });

  it("a project that may not be read answers why; one that fails is skipped or named", async () => {
    const closed = project({ id: "c", name: "site", open: false });
    const failing = project({ id: "f", name: "flaky", script: () => new Error("ECONNREFUSED") });
    const fine = project({ id: "a", script: threads(thread("1")) });
    const { b, log } = bridge([closed, failing, fine]);
    expect(await b.handle("list_chats", { project: "c", limit: 20, offset: 0 })).toEqual({ ok: false, error: "site is not open; open it in the app first." });
    expect(await b.handle("chat_summary", { project: "f", chat_id: CHAT })).toEqual({ ok: false, error: "flaky did not answer." });
    const all = await b.handle("list_chats", { project: null, limit: 20, offset: 0 });
    expect(all.ok && (all.result.chats as unknown[]).length).toBe(1);
    expect(log).toHaveBeenCalledWith(expect.stringContaining("flaky"));
    expect(closed.requests).toEqual([]);
  });
});

const SEND = { project: "a", chat_id: CHAT, utterance: "tell it to run tests", reading: "Run pytest", marked: true };
const UNCLEAR = "I couldn't confirm that crucible got it. It may have been delivered: check the chat before sending again.";
const active = (turn = "turn-1"): BackendReply => ({ status: 409, body: { detail: { code: "turn_active", active_turn_id: turn } } });
const ended: BackendReply = { status: 409, body: { detail: { code: "turn_not_active" } } };
/** Answers each request in order from a list. */
const sequence = (...replies: Reply[]): Script => { let n = 0; return () => replies[Math.min(n++, replies.length - 1)]!; };

describe("god mode bridge: actions", () => {
  it("a send starts a turn with the user's words and the reading as advice", async () => {
    const a = project({ id: "a", script: () => ({ status: 200, body: null }) });
    const { b } = bridge([a]);
    expect(await b.handle("send_to_chat", SEND)).toEqual({ ok: true, result: { delivered: "started" } });
    expect(a.requests).toEqual([{ method: "POST", path: `/v1/chat/threads/${CHAT}/message`, detach: true,
      body: { content: "tell it to run tests", driver: { reading: "Run pytest", marked: true }, expected_process_id: "proc-1" } }]);
    expect(a.refreshes).toBe(1);
  });

  it("a send to a running chat becomes a correction for exactly that turn", async () => {
    const a = project({ id: "a", script: sequence(active("turn-9"), { status: 200, body: {} }) });
    const { b } = bridge([a]);
    expect(await b.handle("send_to_chat", SEND)).toEqual({ ok: true, result: { delivered: "correction" } });
    const correction = a.requests[1]!;
    expect(correction.path).toBe(`/v1/chat/threads/${CHAT}/conversation`);
    expect(correction.body).toMatchObject({ text: "tell it to run tests", intent: "steer", expected_turn_id: "turn-9",
      expected_process_id: "proc-1", driver: { reading: "Run pytest", marked: true } });
    expect((correction.body as { message_id: string }).message_id).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("a turn that ended in between gets one more send, not a loop", async () => {
    const lucky = project({ id: "a", script: sequence(active(), ended, { status: 200, body: null }) });
    expect(await bridge([lucky]).b.handle("send_to_chat", SEND)).toEqual({ ok: true, result: { delivered: "started" } });
    expect(lucky.requests.map(r => r.path.split("/").pop())).toEqual(["message", "conversation", "message"]);
    const busy = project({ id: "a", script: sequence(active(), ended, active()) });
    expect(await bridge([busy]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: "crucible is busy; try again in a moment." });
    expect(busy.requests.length).toBe(3);
  });

  it("an unclear outcome says it may have been delivered and is not retried", async () => {
    for (const reply of [new Error("socket hang up"), { status: 500, body: {} }]) {
      const a = project({ id: "a", script: () => reply });
      expect(await bridge([a]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: UNCLEAR });
      expect(a.requests.length).toBe(1);
      expect(a.refreshes).toBe(0);
    }
    const lostCorrection = project({ id: "a", script: sequence(active(), new Error("timeout")) });
    expect(await bridge([lostCorrection]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: UNCLEAR });
    const gone = project({ id: "a", script: () => ({ status: 404, body: {} }) });
    expect(await bridge([gone]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: "That chat no longer exists." });
  });

  it("starting a chat creates it, sends to it, and titles it from the reading", async () => {
    const a = project({ id: "a", script: (_m, path) => path === "/v1/chat/threads"
      ? { status: 200, body: { thread_id: "chat-00000000beef" } } : { status: 200, body: null } });
    const { b } = bridge([a]);
    const reading = "Add a hello\nfunction to util.py and cover it with a unit test please";
    expect(await b.handle("start_chat", { project: "a", utterance: "start one that adds hello", reading, marked: false }))
      .toEqual({ ok: true, result: { chat_id: "chat-00000000beef", title: "Add a hello function to util.py and cover it with " } });
    expect(a.requests[0]).toEqual({ method: "POST", path: "/v1/chat/threads", body: { workspace: "/work/crucible", title: "New Chat" } });
    expect(a.requests[1]).toMatchObject({ path: "/v1/chat/threads/chat-00000000beef/message",
      body: { content: "start one that adds hello", driver: { reading, marked: false } } });
    const odd = project({ id: "a", script: () => ({ status: 200, body: { thread_id: "../x" } }) });
    expect((await bridge([odd]).b.handle("start_chat", { project: "a", utterance: "u", reading: "r", marked: false })).ok).toBe(false);
    expect(odd.requests.length).toBe(1);
  });

  it("actions on a project that cannot be driven make no request", async () => {
    const cases: Array<[Parameters<typeof project>[0], string]> = [
      [{ facts: { setUp: true, role: "observer", trusted: true } }, "crucible is open in another Crucible client; I can read it but not drive it."],
      [{ facts: { setUp: true, role: "owner", trusted: false } }, "crucible is not trusted yet; trust it in the app before I can drive it."],
      [{ facts: { setUp: false, role: "owner", trusted: true } }, "crucible is not set up yet."],
      [{ open: false }, "crucible is not open; open it in the app first."]];
    for (const [over, reason] of cases) {
      const a = project({ id: "a", ...over });
      const { b } = bridge([a]);
      for (const [op, args] of [["send_to_chat", SEND], ["start_chat", SEND], ["stop_chat", { ...SEND, utterance: "stop it" }]] as const)
        expect(await b.handle(op, args)).toEqual({ ok: false, error: reason });
      expect(a.requests).toEqual([]);
    }
  });

  it("an action wakes a paused project first, and a project that cannot start says so", async () => {
    const paused = project({ id: "a", running: false, script: () => ({ status: 200, body: null }) });
    expect((await bridge([paused]).b.handle("send_to_chat", SEND)).ok).toBe(true);
    expect(paused.woken).toBe(1);
    const removed = project({ id: "a", running: false, wake: async () => { throw new Error("crucible was removed."); } });
    expect(await bridge([removed]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: "crucible was removed." });
    expect(removed.requests).toEqual([]);
  });

  it("a marked stop needs the user's own stop word", async () => {
    const a = project({ id: "a", script: () => ({ status: 200, body: { ok: true } }) });
    const { b } = bridge([a]);
    const stop = (utterance: string, marked: boolean) => b.handle("stop_chat", { project: "a", chat_id: CHAT, utterance, marked });
    expect(await stop("what's going on?", true)).toEqual({ ok: false, error: "I can only stop a chat when you ask me to stop it." });
    expect(await stop("unstoppable progress, nice", true)).toEqual({ ok: false, error: "I can only stop a chat when you ask me to stop it." });
    expect(a.requests).toEqual([]);
    expect(await stop("please STOP the crucible one", true)).toEqual({ ok: true, result: { stopped: true } });
    expect(await stop("what's going on?", false)).toEqual({ ok: true, result: { stopped: true } });
    expect(a.requests.map(r => [r.method, r.path])).toEqual([["POST", `/v1/chat/threads/${CHAT}/stop`], ["POST", `/v1/chat/threads/${CHAT}/stop`]]);
    const idle = project({ id: "a", script: () => ({ status: 200, body: { ok: false } }) });
    expect(await bridge([idle]).b.handle("stop_chat", { project: "a", chat_id: CHAT, utterance: "cancel that", marked: true }))
      .toEqual({ ok: true, result: { stopped: false } });
  });

  it("open asks the app and needs only read access", async () => {
    const observer = project({ id: "a", facts: { setUp: true, role: "observer", trusted: true } });
    const { b, openChat } = bridge([observer]);
    expect(await b.handle("open_chat", { project: "a", chat_id: CHAT, utterance: "open it", marked: true })).toEqual({ ok: true, result: { opened: true } });
    expect(openChat).toHaveBeenCalledWith("a", CHAT);
    const closed = project({ id: "a", open: false });
    const second = bridge([closed], vi.fn(async () => false));
    expect((await second.b.handle("open_chat", { project: "a", chat_id: CHAT, utterance: "open it", marked: false })).ok).toBe(false);
    expect(second.openChat).not.toHaveBeenCalled();
  });

  it("an incomplete request makes no request", async () => {
    const a = project({ id: "a" });
    const { b } = bridge([a]);
    for (const bad of [{ utterance: "" }, { reading: "  " }, { marked: "yes" }, { utterance: 7 }])
      expect(await b.handle("send_to_chat", { ...SEND, ...bad })).toEqual({ ok: false, error: "That request was not complete." });
    expect(await b.handle("stop_chat", { project: "a", chat_id: CHAT })).toEqual({ ok: false, error: "That request was not complete." });
    expect(a.requests).toEqual([]);
  });
});

describe("god mode bridge: after waking", () => {
  it("checks again once a paused project is running: what was remembered may be stale", async () => {
    let role: "owner" | "observer" = "owner";
    const paused = project({ id: "a", running: false, script: () => ({ status: 200, body: null }),
      wake: async () => { paused.woken++; paused.isRunning = true; role = "observer"; } });
    paused.facts = async () => ({ setUp: true, role, trusted: true });
    expect(await bridge([paused]).b.handle("send_to_chat", SEND))
      .toEqual({ ok: false, error: "crucible is open in another Crucible client; I can read it but not drive it." });
    expect([paused.woken, paused.requests.length]).toEqual([1, 0]);
  });

  it("a project that has not confirmed its approval mode is named, not reported as maybe delivered", async () => {
    const a = project({ id: "a", script: () => ({ status: 409, body: { detail: { code: "approval_not_confirmed" } } }) });
    expect(await bridge([a]).b.handle("send_to_chat", SEND))
      .toEqual({ ok: false, error: "crucible is not ready for god mode yet; open it in the app once, then try again." });
    expect(a.requests.length).toBe(1);
  });
});

describe("god mode bridge: review fixes", () => {
  const NOT_READY = "crucible is not ready for god mode yet; open it in the app once, then try again.";
  const NOT_SENT = "crucible did not accept that request; it was not sent.";

  it("a project whose approval mode this app has not confirmed is refused before anything is created", async () => {
    const a = project({ id: "a" });
    a.processId = async () => { throw new Error("approval is not confirmed"); };
    const { b } = bridge([a]);
    expect(await b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: NOT_READY });
    expect(await b.handle("start_chat", SEND)).toEqual({ ok: false, error: NOT_READY });
    expect(a.requests).toEqual([]);   // in particular no empty chat was created
  });

  it("a definite refusal says it was not sent; only an unknown outcome says it may have been", async () => {
    for (const reply of [{ status: 422, body: { detail: "driver is not valid" } },
      { status: 409, body: { detail: { code: "driver_unsupported" } } },
      { status: 409, body: { detail: { code: "project_owner_required" } } },
      { status: 403, body: {} }]) {
      const a = project({ id: "a", script: () => reply });
      expect(await bridge([a]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: NOT_SENT });
      expect(a.requests.length).toBe(1);
    }
    const preflight = Object.assign(new Error("401"), { name: "BackendAuthError" });
    expect(await bridge([project({ id: "a", script: () => preflight })]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: NOT_SENT });
    for (const reply of [new Error("socket hang up"), { status: 500, body: {} }, { status: 502, body: {} }])
      expect(await bridge([project({ id: "a", script: () => reply })]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: UNCLEAR });
    const badCorrection = project({ id: "a", script: sequence(active(), { status: 422, body: {} }) });
    expect(await bridge([badCorrection]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: NOT_SENT });
  });

  it("a running chat that names no turn is busy, with no correction attempted", async () => {
    const a = project({ id: "a", script: () => ({ status: 409, body: { detail: { code: "turn_active", active_turn_id: null } } }) });
    expect(await bridge([a]).b.handle("send_to_chat", SEND)).toEqual({ ok: false, error: "crucible is busy; try again in a moment." });
    expect(a.requests.length).toBe(1);
  });

  it("a stop needs the user's words even when unmarked", async () => {
    const a = project({ id: "a" });
    for (const utterance of ["", "   "])
      expect(await bridge([a]).b.handle("stop_chat", { project: "a", chat_id: CHAT, utterance, marked: false }))
        .toEqual({ ok: false, error: "That request was not complete." });
    expect(a.requests).toEqual([]);
  });

  it("still answers when writing the log fails", async () => {
    const broken = project();
    broken.facts = async () => { throw new Error("boom"); };
    const b = new DriverBridge({ projects: () => [broken], openChat: async () => true, log: () => { throw new Error("disk full"); },
      setAnnouncements: () => true });
    expect(await b.handle("list_projects", {})).toEqual({ ok: false, error: "Something went wrong in the app while doing that." });
  });
});

describe("god mode bridge: announcements (plan 6)", () => {
  it("set_announcements turns them off and on", async () => {
    const { b, setAnnouncements } = bridge([]);
    expect(await b.handle("set_announcements", { on: false })).toEqual({ ok: true, result: { on: false } });
    expect(await b.handle("set_announcements", { on: true })).toEqual({ ok: true, result: { on: true } });
    expect(setAnnouncements.mock.calls).toEqual([[false], [true]]);
  });

  it("refuses a non-boolean", async () => {
    const { b, setAnnouncements } = bridge([]);
    expect(await b.handle("set_announcements", { on: "no" })).toEqual({ ok: false, error: "on must be true or false." });
    expect(setAnnouncements).not.toHaveBeenCalled();
  });

  it("says god mode is not on", async () => {
    const { b } = bridge([], undefined, vi.fn(() => false));
    expect(await b.handle("set_announcements", { on: false })).toEqual({ ok: false, error: "God mode is not on." });
  });
});

describe("god mode bridge: project names (plan 7)", () => {
  const listed = (p: FakeProject) => p.requests.filter(r => r.path === "/v1/chat/threads").length;

  it("a project's name works where its id is expected", async () => {
    const a = project({ id: "a", name: "crucible", script: () => ({ status: 200, body: { threads: [] } }) });
    const { b } = bridge([a, project({ id: "b", name: "docs" })]);
    expect((await b.handle("list_chats", { project: "Crucible" })).ok).toBe(true);
    expect(listed(a)).toBe(1);
  });

  it("a name two projects share is refused", async () => {
    const { b } = bridge([project({ id: "a", name: "api" }), project({ id: "b", name: "api" })]);
    expect(await b.handle("list_chats", { project: "api" }))
      .toEqual({ ok: false, error: "I don't know that project. Open projects: api (a), api (b)." });
  });

  it("an unknown project lists the open ones", async () => {
    const { b } = bridge([project({ id: "a", name: "crucible" }), project({ id: "b", name: "docs" })]);
    expect(await b.handle("list_chats", { project: "nope" }))
      .toEqual({ ok: false, error: "I don't know that project. Open projects: crucible (a), docs (b)." });
  });
});
