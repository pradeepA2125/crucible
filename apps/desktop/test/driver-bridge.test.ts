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
export function bridge(projects: DriverProject[], openChat = vi.fn(async () => true)) {
  const log = vi.fn();
  return { b: new DriverBridge({ projects: () => projects, openChat, log }), openChat, log };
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
      expect(await b.handle("chat_summary", { project: id, chat_id: CHAT })).toEqual({ ok: false, error: "I don't know that project." });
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
    expect(all).toEqual({ ok: true, result: { remaining: 0, chats: [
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
    const never = project({ id: "n", name: "never-listed", running: false });
    expect(await bridge([never]).b.handle("list_chats", { project: null, limit: 20, offset: 0 }))
      .toEqual({ ok: true, result: { chats: [], remaining: 0 } });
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
