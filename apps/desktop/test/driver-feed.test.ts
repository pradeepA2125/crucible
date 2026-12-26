import { describe, expect, it, vi } from "vitest";
import type { DriverProject } from "../src/driver/bridge.js";
import { GodModeFeed } from "../src/driver/feed.js";

const THREAD = { thread_id: "chat-000000000001", title: "Voice latency fix", turn_active: true, pending_gates: 0, gate_kinds: [],
  turn_started_at: "2026-11-15T09:58:00Z", doing: "Running tests", last_turn: null, updated_at: "2026-11-15T09:59:00Z", message_count: 4 };

function project(patch: Partial<DriverProject> & { id: string; name: string }, threads: unknown[] = [THREAD]): DriverProject & { request: ReturnType<typeof vi.fn>; wake: ReturnType<typeof vi.fn> } {
  return { root: `/work/${patch.name}`, open: () => true, running: () => true,
    facts: async () => ({ setUp: true, role: "owner", trusted: true }), wake: vi.fn(async () => {}),
    request: vi.fn(async () => ({ status: 200, body: { threads } })), processId: async () => "p", refreshed() {}, ...patch } as never;
}
const feed = (projects: DriverProject[], reason = "") => new GodModeFeed({ projects: () => projects, now: () => 0,
  admission: async () => ({ read: true, drive: !reason, reason }) });

describe("GodModeFeed", () => {
  it("lists each running project's chats without waking anything", async () => {
    const a = project({ id: "a", name: "crucible" });
    const [row] = await feed([a]).poll();
    expect(a.request).toHaveBeenCalledWith("GET", "/v1/chat/threads", { query: { workspace: "/work/crucible", limit: 50 } });
    expect(a.wake).not.toHaveBeenCalled();
    expect(row).toEqual({ id: "a", name: "crucible", paused: false, readOnly: "", threads: [{
      threadId: "chat-000000000001", title: "Voice latency fix", turnActive: true, pendingGates: 0, gateKinds: [],
      turnStartedAt: "2026-11-15T09:58:00Z", doing: "Running tests", lastTurn: null, updatedAt: "2026-11-15T09:59:00Z", driven: false }] });
  });

  it("reads the last turn's outcome and the cards that are waiting", async () => {
    const a = project({ id: "a", name: "crucible" }, [{ ...THREAD, turn_active: false, pending_gates: 2, gate_kinds: ["command", "edit"],
      turn_started_at: null, doing: "", last_turn: { outcome: "failed", started_at: "2026-11-15T09:00:00Z", ended_at: "2026-11-15T09:30:00Z" } }]);
    const [row] = await feed([a]).poll();
    expect(row!.threads![0]).toMatchObject({ pendingGates: 2, gateKinds: ["command", "edit"],
      lastTurn: { outcome: "failed", endedAt: "2026-11-15T09:30:00Z" } });
  });

  it("reads which kind of turn ended; an unknown kind is null", async () => {
    const row = (kind: unknown) => ({ ...THREAD, turn_active: false,
      last_turn: { outcome: "completed", started_at: "2026-11-15T09:00:00Z", ended_at: "2026-11-15T09:30:00Z", turn_kind: kind } });
    const a = project({ id: "a", name: "crucible" }, [row("continuation"), { ...row("bogus"), thread_id: "chat-000000000002" },
      { ...row(undefined), thread_id: "chat-000000000003" }]);
    const [result] = await feed([a]).poll();
    expect(result!.threads!.map(thread => thread.lastTurn?.turnKind)).toEqual(["continuation", null, null]);
  });

  it("a paused project is not asked and not woken; it shows what was last seen", async () => {
    let running = true;
    const a = project({ id: "a", name: "crucible", running: () => running });
    const subject = feed([a]);
    await subject.poll();
    running = false;
    const [row] = await subject.poll();
    expect(a.request).toHaveBeenCalledOnce();
    expect(a.wake).not.toHaveBeenCalled();
    expect(row).toMatchObject({ paused: true });
    expect(row!.threads).toHaveLength(1);
  });

  it("a paused project never seen has no chats to show", async () => {
    const [row] = await feed([project({ id: "a", name: "crucible", running: () => false })]).poll();
    expect(row).toMatchObject({ paused: true, threads: null });
  });

  it("a failed request keeps the last answer", async () => {
    const a = project({ id: "a", name: "crucible" });
    const subject = feed([a]);
    await subject.poll();
    a.request.mockRejectedValueOnce(new Error("timeout"));
    expect((await subject.poll())[0]!.threads).toHaveLength(1);
    a.request.mockResolvedValueOnce({ status: 503, body: null });
    expect((await subject.poll())[0]!.threads).toHaveLength(1);
  });

  it("says why a project is read-only", async () => {
    const reason = "beta is not trusted yet; trust it in the app before I can drive it.";
    const [row] = await feed([project({ id: "b", name: "beta" })], reason).poll();
    expect(row!.readOnly).toBe(reason);
  });

  it("shows only projects loaded in the app", async () => {
    const rows = await feed([project({ id: "a", name: "crucible" }), project({ id: "c", name: "closed", open: () => false })]).poll();
    expect(rows.map(row => row.id)).toEqual(["a"]);
  });

  it("the project being discussed follows what the driver last did", () => {
    const subject = feed([]);
    expect(subject.discussed()).toBeNull();
    subject.noteOp("send_to_chat", { project: "p1", chat: "chat-000000000001" });
    expect(subject.discussed()).toBe("p1");
    subject.noteOp("list_projects", {});
    expect(subject.discussed()).toBe("p1");
    subject.noteOp("chat_summary", { project: "p2" });
    expect(subject.discussed()).toBe("p2");
    subject.reset();
    expect(subject.discussed()).toBeNull();
  });
});
