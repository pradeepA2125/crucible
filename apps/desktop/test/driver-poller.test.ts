import { describe, expect, it, vi } from "vitest";
import type { Answer, BackendReply } from "../src/driver/bridge.js";
import { DriverPoller, RETRY_DELAYS_MS, SCREEN_PATHS, TAKE_WAIT_SEC, type PollerPaths } from "../src/driver/poller.js";

type Take = BackendReply | Error | "hang";
function harness(takes: Take[], handle = vi.fn(async (): Promise<Answer> => ({ ok: true, result: {} })),
  options: { handleTimeoutMs?: number; resultStatus?: number; logThrows?: boolean; paths?: PollerPaths; overtakes?: (op: string) => boolean } = {}) {
  const calls: Array<{ path: string; body: unknown }> = [], delays: number[] = [];
  const log = vi.fn((_text: string) => { if (options.logThrows) throw new Error("disk full"); });
  let n = 0;
  const idle = { status: 200, body: { requests: [] } };
  const unreachable = vi.fn(), polled = vi.fn();
  const poller = new DriverPoller({
    unreachable, polled, ...(options.overtakes ? { overtakes: options.overtakes } : {}),
    request: async (_method, path, body, signal) => {
      calls.push({ path, body });
      if (!path.endsWith("/take")) return { status: options.resultStatus ?? 200, body: {} };
      const next = n < takes.length ? takes[n++]! : "hang";
      if (next === "hang") return new Promise<BackendReply>((_resolve, reject) =>
        signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true }));
      if (next instanceof Error) throw next;
      return next;
    },
    handle, log,
    delay: async ms => { delays.push(ms); },
  }, options.handleTimeoutMs, options.paths);
  return { poller, calls, delays, log, handle, idle, unreachable, polled };
}
const take = (...requests: Array<{ id: string; op: string; args?: object }>): BackendReply =>
  ({ status: 200, body: { requests: requests.map(r => ({ args: {}, ...r })) } });
const settle = () => new Promise(resolve => setTimeout(resolve, 5));

describe("god mode poller", () => {
  it("takes, handles in order, and answers each request", async () => {
    const order: string[] = [];
    const handle = vi.fn(async (op: string): Promise<Answer> => { order.push(op); return op === "stop_chat"
      ? { ok: false, error: "That chat no longer exists." } : { ok: true, result: { op } }; });
    const { poller, calls } = harness([take({ id: "a1", op: "list_chats", args: { project: null } }, { id: "a2", op: "stop_chat" })], handle);
    poller.start(); await settle(); await poller.stop();
    expect(calls[0]).toEqual({ path: "/v1/driver/requests/take", body: { wait: TAKE_WAIT_SEC } });
    expect(order).toEqual(["list_chats", "stop_chat"]);
    expect(handle).toHaveBeenNthCalledWith(1, "list_chats", { project: null });
    expect(calls.slice(1, 3)).toEqual([
      { path: "/v1/driver/requests/a1/result", body: { ok: true, result: { op: "list_chats" } } },
      { path: "/v1/driver/requests/a2/result", body: { ok: false, error: "That chat no longer exists." } }]);
  });

  it("takes and answers on the paths it was given", async () => {
    const { poller, calls } = harness([take({ id: "a1", op: "screen.apps" })], undefined, { paths: SCREEN_PATHS });
    poller.start(); await settle(); await poller.stop();
    expect(calls.slice(0, 2).map(c => c.path)).toEqual([
      "/v1/driver/screen/requests/take", "/v1/driver/screen/requests/a1/result"]);
  });

  it("an overtaking request interrupts the one under way; the others wait, and what waited before it is given up", async () => {
    const order: string[] = [];
    let finish!: () => void;
    const handle = vi.fn(async (op: string): Promise<Answer> => {
      order.push(op);
      if (op === "act") await new Promise<void>(resolve => { finish = resolve; });
      if (op === "off") finish();
      order.push(`${op} done`);
      return { ok: true, result: { op } };
    });
    const { poller, calls } = harness([take({ id: "a1", op: "act" }), take({ id: "a2", op: "on" }),
      take({ id: "a3", op: "off" }), take({ id: "a4", op: "look" })], handle, { overtakes: op => op === "off" });
    poller.start(); await settle(); await poller.stop();
    expect(order).toEqual(["act", "off", "off done", "act done", "look", "look done"]);
    const answers = Object.fromEntries(calls.filter(c => c.path.endsWith("/result")).map(c => [c.path.split("/").at(-2), c.body]));
    expect(answers.a2).toEqual({ ok: false, error: "The task was stopped." });
    expect(answers.a1).toMatchObject({ ok: true }); expect(answers.a4).toMatchObject({ ok: true });
  });

  it("requests taken while one is under way wait their turn", async () => {
    let running = 0, most = 0;
    const handle = vi.fn(async (): Promise<Answer> => { most = Math.max(most, ++running); await settle(); running--; return { ok: true, result: {} }; });
    const { poller, calls } = harness([take({ id: "a1", op: "x" }), take({ id: "a2", op: "y" })], handle, { overtakes: () => false });
    poller.start(); await settle();
    expect(calls.filter(c => c.path.endsWith("/take")).length).toBe(3); // still taking
    await settle(); await settle(); await settle(); await poller.stop();
    expect(handle).toHaveBeenCalledTimes(2); expect(most).toBe(1);
  });

  it("without overtaking, nothing is taken while a request is under way", async () => {
    let finish!: (answer: Answer) => void;
    const { poller, calls } = harness([take({ id: "a1", op: "x" })], vi.fn(() => new Promise<Answer>(resolve => { finish = resolve; })));
    poller.start(); await settle();
    expect(calls).toHaveLength(1);
    finish({ ok: true, result: {} }); await settle(); await poller.stop();
    expect(calls).toHaveLength(3);
  });

  it("stopping waits for the request under way, answers it to nobody and starts none that waited", async () => {
    let finish!: (answer: Answer) => void;
    const handle = vi.fn(() => new Promise<Answer>(resolve => { finish = resolve; }));
    const { poller, calls } = harness([take({ id: "a1", op: "x" }), take({ id: "a2", op: "y" })], handle, { overtakes: () => false });
    poller.start(); await settle();
    const ended = vi.fn(); const stopping = poller.stop().then(ended);
    await settle(); expect(ended).not.toHaveBeenCalled();
    finish({ ok: true, result: {} }); await stopping;
    expect(handle).toHaveBeenCalledOnce(); expect(calls.some(c => c.path.endsWith("/result"))).toBe(false);
  });

  it("tells of each poll that worked", async () => {
    const { poller, polled } = harness([new Error("down"), take(), take()]);
    poller.start(); await settle(); await poller.stop();
    expect(polled).toHaveBeenCalledTimes(2);
  });

  it("tells once per run of failures that the backend is gone, not when it is stopped", async () => {
    const down = new Error("ECONNREFUSED");
    const { poller, unreachable } = harness([down, down, take({ id: "a1", op: "list_projects" }), down]);
    poller.start(); await settle(); await poller.stop();
    expect(unreachable).toHaveBeenCalledTimes(2);
  });

  it("backs off on failures, logs once per run of failures, and recovers", async () => {
    const down = new Error("ECONNREFUSED");
    const { poller, delays, log, handle } = harness([down, { status: 503, body: {} }, down, down, down,
      take({ id: "a1", op: "list_projects" }), down]);
    poller.start(); await settle(); await poller.stop();
    expect(delays).toEqual([1000, 2000, 5000, 5000, 5000, 1000]);
    expect(RETRY_DELAYS_MS).toEqual([1000, 2000, 5000]);
    expect(handle).toHaveBeenCalledOnce();
    expect(log).toHaveBeenCalledTimes(2);   // one per run of failures
  });

  it("a failed answer is logged and the loop goes on", async () => {
    const { poller, calls, log } = harness([take({ id: "a1", op: "a" }), take({ id: "a2", op: "b" })]);
    const original = calls.push.bind(calls);
    let failed = false;
    calls.push = (entry: { path: string; body: unknown }) => { const n = original(entry);
      if (entry.path.endsWith("/a1/result") && !failed) { failed = true; throw new Error("reset"); } return n; };
    poller.start(); await settle(); await poller.stop();
    expect(calls.map(c => c.path)).toContain("/v1/driver/requests/a2/result");
    expect(log).toHaveBeenCalledWith(expect.stringContaining("a1"));
  });

  it("ignores requests that are not well formed and ids that are not ids", async () => {
    const { poller, calls, handle } = harness([{ status: 200, body: { requests: [
      { id: "../x", op: "list_chats", args: {} }, { id: "a1", op: 7, args: {} }, { id: "a2", op: "list_chats", args: "x" }, { id: "r1", op: "list_chats", args: {} }, null,
      { id: "0f3a", op: "list_projects", args: {} }] } }]);
    poller.start(); await settle(); await poller.stop();
    expect(handle).toHaveBeenCalledTimes(1);
    expect(calls.filter(c => c.path.endsWith("/result")).map(c => c.path)).toEqual(["/v1/driver/requests/0f3a/result"]);
  });

  it("stop aborts the open poll and posts nothing for work in flight", async () => {
    let release!: () => void;
    const handle = vi.fn(() => new Promise<Answer>(resolve => { release = () => resolve({ ok: true, result: {} }); }));
    const { poller, calls } = harness([take({ id: "a1", op: "send_to_chat" })], handle);
    poller.start(); await settle();
    expect(poller.running).toBe(true);
    const stopping = poller.stop();
    release(); await stopping;
    expect(poller.running).toBe(false);
    expect(calls.filter(c => c.path.endsWith("/result"))).toEqual([]);
    const hung = harness([]);
    hung.poller.start(); await settle(); await hung.poller.stop();   // the hanging take is aborted
    expect(hung.poller.running).toBe(false);
  });

  it("start is idempotent, stop on a stopped poller is a no-op, and it can start again", async () => {
    const { poller, calls } = harness([]);
    await poller.stop();
    poller.start(); poller.start(); await settle();
    expect(calls.filter(c => c.path.endsWith("/take")).length).toBe(1);
    await poller.stop(); await poller.stop();
    poller.start(); await settle();
    expect(poller.running).toBe(true);
    await poller.stop();
  });
});

describe("god mode poller: review fixes", () => {
  it("a handler that throws is answered as a failure and the loop goes on", async () => {
    const handle = vi.fn(async (op: string): Promise<Answer> => { if (op === "bad") throw new Error("boom"); return { ok: true, result: {} }; });
    const { poller, calls, log } = harness([take({ id: "a1", op: "bad" }, { id: "a2", op: "good" })], handle);
    poller.start(); await settle(); await poller.stop();
    expect(calls.filter(c => c.path.endsWith("/result"))).toEqual([
      { path: "/v1/driver/requests/a1/result", body: { ok: false, error: "Something went wrong in the app while doing that." } },
      { path: "/v1/driver/requests/a2/result", body: { ok: true, result: {} } }]);
    expect(log).toHaveBeenCalledWith(expect.stringContaining("boom"));
  });

  it("a handler that never finishes is given up on, so later requests are not blocked", async () => {
    const handle = vi.fn((op: string) => op === "stuck" ? new Promise<Answer>(() => {}) : Promise.resolve<Answer>({ ok: true, result: {} }));
    const { poller, calls } = harness([take({ id: "a1", op: "stuck" }, { id: "a2", op: "good" })], handle, { handleTimeoutMs: 10 });
    poller.start(); await new Promise(resolve => setTimeout(resolve, 60)); await poller.stop();
    expect(calls.filter(c => c.path.endsWith("/result"))).toEqual([
      { path: "/v1/driver/requests/a1/result", body: { ok: false, error: "That took too long in the app. It may still have been done: check before trying again." } },
      { path: "/v1/driver/requests/a2/result", body: { ok: true, result: {} } }]);
  });

  it("an answer the driver backend refuses is logged", async () => {
    const { poller, log } = harness([take({ id: "a1", op: "x" })], undefined, { resultStatus: 404 });
    poller.start(); await settle(); await poller.stop();
    expect(log).toHaveBeenCalledWith(expect.stringContaining("a1"));
  });

  it("survives a handler that throws while the log is failing too", async () => {
    const handle = vi.fn(async (op: string): Promise<Answer> => { if (op === "bad") throw new Error("boom"); return { ok: true, result: {} }; });
    const { poller, calls } = harness([take({ id: "a1", op: "bad" }), take({ id: "a2", op: "good" })], handle, { logThrows: true });
    poller.start(); await settle();
    expect(poller.running).toBe(true);
    expect(calls.filter(c => c.path.endsWith("/result")).map(c => c.path)).toEqual([
      "/v1/driver/requests/a1/result", "/v1/driver/requests/a2/result"]);
    await poller.stop();
  });
});
