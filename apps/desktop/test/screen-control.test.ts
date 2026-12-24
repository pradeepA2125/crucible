import { afterEach, describe, expect, it, vi } from "vitest";
import type { BackendReply } from "../src/driver/bridge.js";
import { ScreenControl, type ScreenBackendPath, type StripView } from "../src/screen/control.js";
import { ScreenHelperError, ScreenHelperTimeout, type ScreenHelper } from "../src/screen/helper.js";

const rect = { x: 10, y: 20, width: 80, height: 24 };
const ok: BackendReply = { status: 200, body: {} };
const PAUSE = "/v1/driver/screen/pause", RESUME = "/v1/driver/screen/resume", STOP = "/v1/driver/screen/stop";

type Reply = BackendReply | Error;
function harness() {
  /** Everything sent, to the helper and to the backend, in order. */
  const calls: string[] = [];
  const strips: StripView[] = [];
  const state = { running: true, installed: true, isUserThere: true };
  const replies: Partial<Record<string, Reply | Promise<Reply>>> = {}, answers: Partial<Record<string, Error | Promise<Record<string, unknown>>>> = {};
  const request = vi.fn(async (type: string, args: Record<string, unknown>): Promise<Record<string, unknown>> => {
    calls.push(type === "drive" ? `drive ${String(args.state)}` : type);
    const answer = answers[type];
    if (answer instanceof Error) throw answer;
    if (answer) return answer;
    return { type, ok: true };
  });
  const helper = { request, get running() { return state.running; } } as unknown as ScreenHelper;
  const post = vi.fn(async (path: ScreenBackendPath, _body: Record<string, unknown>) => {
    calls.push(`POST ${path.split("/").at(-1)}`);
    const reply = await (replies[path] ?? ok);
    if (reply instanceof Error) throw reply;
    return reply;
  });
  const log = vi.fn();
  const surface = { status: vi.fn((view: StripView) => { strips.push(view); }) };
  const control: ScreenControl = new ScreenControl({ post, helper: () => state.installed ? helper : null, surface, log, isUserThere: () => state.isUserThere });
  const drive = async () => {
    expect(await control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
    await control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "Slack" });
    calls.length = 0;
  };
  return { control, calls, strips, state, replies, answers, request, post, log, surface, drive,
    strip: () => strips.at(-1),
    bodies: (path: string) => post.mock.calls.filter(([to]) => to === path).map(([, body]) => body) };
}
type Harness = ReturnType<typeof harness>;
const press = { observation: 1, action: "press", element: "e1" };
const settle = () => new Promise(resolve => setTimeout(resolve, 0));
const stopped = { ok: false, error: "The task was stopped." };

afterEach(() => { vi.useRealTimers(); });

describe("pictures", () => {
  it("are taken at every step, and never after a stop", async () => {
    const h = harness(); await h.drive();
    h.answers.picture = Promise.resolve({ type: "picture", png: "AQI=", width: 4, height: 3 });
    expect(await h.control.handle("screen.picture", { observation: 1 })).toEqual({ ok: true, result: { png: "AQI=", width: 4, height: 3 } });
    h.replies[STOP] = new Error("offline"); await h.control.stop();
    expect(await h.control.handle("screen.picture", { observation: 1 })).toEqual(stopped);
  });
});

describe("the permission for pictures", () => {
  it("is asked for once, when the first picture is wanted", async () => {
    const h = harness(); await h.drive();
    h.answers.picture = new ScreenHelperError("Crucible needs the Screen Recording permission. Open System Settings.");
    for (const _ of [1, 2]) expect(await h.control.handle("screen.picture", { observation: 1 })).toMatchObject({ ok: false });
    expect(h.calls).toEqual(["picture", "ask_for_pictures", "picture"]);
  });
});

describe("stopping", () => {
  it("esc twice halts the helper before telling the backend", async () => {
    const h = harness(); await h.drive(); h.calls.length = 0;
    h.control.onHelperEvent("esc_twice");
    expect(h.strip()!.state).toBe("idle"); // at once, not after the backend answered
    await settle();
    expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
  });

  it("stop still halts the helper when the backend can't be reached", async () => {
    const h = harness(); await h.drive();
    h.replies[STOP] = new Error("offline");
    await h.control.stop();
    expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
    expect(h.strip()!.state).toBe("idle");
    expect(h.log).toHaveBeenCalledWith(expect.stringContaining("could not be stopped"));
    // The backend may still be running the task: nothing it asks for is done until it says the task is over.
    h.calls.length = 0;
    expect(await h.control.handle("screen.act", press)).toEqual(stopped);
    expect(await h.control.handle("screen.drive", { state: "on" })).toEqual(stopped);
    expect(await h.control.handle("screen.status", { state: "driving", title: "", detail: "" })).toEqual(stopped);
    expect(h.calls).toEqual([]); expect(h.strip()!.state).toBe("idle");
    await h.control.handle("screen.drive", { state: "off" });
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
  });

  it("a refused stop is logged and still counts as stopped here", async () => {
    const h = harness(); await h.drive(); h.replies[STOP] = { status: 500, body: null };
    await h.control.stop();
    expect(h.log).toHaveBeenCalledWith(expect.stringContaining("500"));
    expect(await h.control.handle("screen.act", press)).toEqual(stopped);
  });

  it("nothing acts while the backend is being told, and a new task can start afterwards", async () => {
    const h = harness(); await h.drive();
    let answer!: (reply: Reply) => void;
    h.replies[STOP] = new Promise<Reply>(resolve => { answer = resolve; });
    const stopping = h.control.stop();
    expect(await h.control.handle("screen.act", press)).toEqual(stopped);
    answer(ok); await stopping;
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
  });

  it("a slow stop doesn't switch off the task that came after", async () => {
    const h = harness(); await h.drive();
    let answer!: (reply: Reply) => void;
    h.replies[STOP] = new Promise<Reply>(resolve => { answer = resolve; });
    const stopping = h.control.stop();
    await h.control.handle("screen.drive", { state: "off" });
    await h.drive();
    answer(new Error("timeout")); await stopping;
    expect(h.calls).toEqual([]); expect(h.strip()!.state).toBe("driving");
    expect(await h.control.handle("screen.act", press)).toMatchObject({ ok: true });
  });

  it("a stop the backend didn't hear is sent again until it does, and is done once it did", async () => {
    vi.useFakeTimers();
    const h = harness(); await h.drive(); h.calls.length = 0;
    h.replies[STOP] = new Error("offline");
    await h.control.stop();
    expect(h.bodies(STOP)).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1_000); expect(h.bodies(STOP)).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(2_000); expect(h.bodies(STOP)).toHaveLength(3);
    expect(await h.control.handle("screen.act", press)).toEqual(stopped);
    delete h.replies[STOP];
    await vi.advanceTimersByTimeAsync(5_000); expect(h.bodies(STOP)).toHaveLength(4);
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
    h.control.polled(); await vi.advanceTimersByTimeAsync(60_000);
    expect(h.bodies(STOP)).toHaveLength(4);
    expect(h.log).toHaveBeenCalledTimes(2); // why it stopped, and the first stop that wasn't heard
  });

  it("after the backoff a stop is sent again with the next poll that works", async () => {
    vi.useFakeTimers();
    const h = harness(); await h.drive();
    h.replies[STOP] = { status: 500, body: null };
    await h.control.stop(); await vi.advanceTimersByTimeAsync(60_000);
    expect(h.bodies(STOP)).toHaveLength(4);
    delete h.replies[STOP];
    h.control.polled(); h.control.polled(); await vi.advanceTimersByTimeAsync(0);
    expect(h.bodies(STOP)).toHaveLength(5);
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
  });

  it("an unheard stop is not repeated once the task said goodbye, and never reaches the next one", async () => {
    vi.useFakeTimers();
    const h = harness(); await h.drive(); h.replies[STOP] = new Error("offline");
    await h.control.stop();
    await h.control.handle("screen.status", { state: "idle", title: "", detail: "" });
    await vi.advanceTimersByTimeAsync(1_000); expect(h.bodies(STOP)).toHaveLength(2); // an idle strip is no goodbye
    await h.control.handle("screen.drive", { state: "off" }); await h.drive();
    h.control.polled(); await vi.advanceTimersByTimeAsync(60_000);
    expect(h.bodies(STOP)).toHaveLength(2); expect(h.strip()!.state).toBe("driving");
  });

  it("the backend's drive off halts an action under way first, which then counts as stopped", async () => {
    const h = harness(); await h.drive();
    let answer!: (value: Record<string, unknown>) => void;
    h.answers.act = new Promise(resolve => { answer = resolve; });
    const acting = h.control.handle("screen.act", { observation: 1, action: "type", element: "e1", text: "long" });
    await h.control.handle("screen.drive", { state: "off" });
    expect(h.calls).toEqual(["act", "halt", "clear", "drive off"]);
    answer({ type: "acted", ok: false, reason: "paused" });
    expect(await acting).toEqual(stopped);
  });

  it("an action that gets no answer in time halts the helper and ends the task as stopped", async () => {
    const h = harness(); await h.drive();
    h.answers.act = new ScreenHelperTimeout("The screen helper did not answer in time.");
    expect(await h.control.handle("screen.act", press)).toEqual(stopped);
    await settle();
    expect(h.calls).toEqual(["act", "halt", "clear", "POST stop", "drive off"]);
    expect(h.strip()!.state).toBe("idle");
  });

  it("an old action's timeout doesn't stop the task after it", async () => {
    const h = harness(); await h.drive();
    let fail!: (error: Error) => void;
    h.answers.act = new Promise((_resolve, reject) => { fail = reject; });
    const old = h.control.handle("screen.act", press);
    await h.control.handle("screen.drive", { state: "off" });
    await h.drive();
    fail(new ScreenHelperTimeout("The screen helper did not answer in time."));
    expect(await old).toEqual(stopped);
    await settle();
    expect(h.calls).toEqual([]);
    expect(h.strip()!.state).toBe("driving");
  });

  it("before acting on a control the surface is told where it is, from the latest look", async () => {
    const h = harness(); const target = vi.fn(); Object.assign(h.surface, { target }); await h.drive();
    h.answers.observe = Promise.resolve({ type: "observation", observation: 1, elements: [{ id: "e1", frame: rect, label: "Send" }, { id: "e2" }] });
    await h.control.handle("screen.observe", {});
    target.mockImplementation(() => { expect(h.calls).not.toContain("act"); });
    expect(await h.control.handle("screen.act", press)).toMatchObject({ ok: true });
    expect(target).toHaveBeenCalledExactlyOnceWith(rect);
    await h.control.handle("screen.act", { ...press, element: "e2" });
    await h.control.handle("screen.drive", { state: "off" }); await h.drive();
    await h.control.handle("screen.act", press);
    expect(target).toHaveBeenCalledOnce();
  });

  it("an action the helper fails at for another reason doesn't end the task", async () => {
    const h = harness(); await h.drive(); h.answers.act = new ScreenHelperError("Crucible can't send input on this Mac.");
    expect(await h.control.handle("screen.act", press)).toEqual({ ok: false, error: "Crucible can't send input on this Mac." });
    expect(h.calls).toEqual(["act"]);
  });

  it("stops a task that only looks, without starting a helper", async () => {
    const h = harness(); h.state.running = false;
    await h.control.stop();
    expect(h.calls).toEqual(["POST stop"]);
  });

  it("a dead helper stops the task and clears the strip", async () => {
    const h = harness(); await h.drive(); h.calls.length = 0;
    h.state.running = false;
    h.control.onHelperEvent("stopped"); await settle();
    expect(h.calls).toEqual(["POST stop"]);
    expect(h.strip()!.state).toBe("idle");
    // The task's own goodbye doesn't start a new helper.
    expect(await h.control.handle("screen.drive", { state: "off" })).toEqual({ ok: true, result: {} });
    expect(h.calls).toEqual(["POST stop"]);
  });

  it("a helper that dies while nothing drives stops nothing", async () => {
    const h = harness(); h.control.onHelperEvent("stopped"); h.control.onHelperEvent("esc_twice"); await settle();
    expect(h.calls).toEqual([]);
  });

  it("a strip that can't be shown ends the task: nobody could stop it", async () => {
    const h = harness(); await h.drive();
    h.surface.status.mockImplementation(() => { throw new Error("window gone"); });
    expect(await h.control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "Slack" }))
      .toEqual({ ok: false, error: "The strip could not be shown." });
    await settle();
    expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
  });

  it("a surface that fails doesn't keep the helper going", async () => {
    const h = harness(); await h.drive();
    h.surface.status.mockImplementation(() => { throw new Error("window gone"); });
    await h.control.stop();
    expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
  });
});

describe("the end of a task", () => {
  it("clears a ring the task drew itself", async () => {
    const h = harness(); await h.drive();
    await h.control.handle("screen.point", { rect, note: "", hold: true }); h.calls.length = 0;
    await h.control.handle("screen.drive", { state: "off" });
    expect(h.calls).toEqual(["halt", "clear", "drive off"]);
  });

  it("drive off clears the strip and the ring", async () => {
    const h = harness(); await h.drive(); h.calls.length = 0;
    await h.control.handle("screen.drive", { state: "off" });
    expect(h.calls).toEqual(["halt", "clear", "drive off"]);
    expect(h.strip()!.state).toBe("idle");
  });

  it("an idle status ends it too", async () => {
    const h = harness(); await h.drive(); h.calls.length = 0;
    expect(await h.control.handle("screen.status", { state: "idle", title: "", detail: "" })).toEqual({ ok: true, result: {} });
    expect(h.calls).toEqual(["clear", "drive off"]);
  });

  it("closing halts and switches off without asking the backend", async () => {
    const h = harness(); await h.drive(); h.calls.length = 0;
    h.control.end();
    expect(h.calls).toEqual(["halt", "clear", "drive off"]);
    expect(h.strip()!.state).toBe("idle");
  });

  it("losing the backend stops a driving task only", async () => {
    const h = harness(); h.control.backendLost(); await settle(); expect(h.calls).toEqual([]);
    await h.drive(); h.replies[STOP] = new Error("offline");
    h.control.backendLost(); await settle();
    expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
    // The next backend knows nothing of the stopped task.
    h.control.backendReady();
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
  });
});

describe("taking over", () => {
  it("user input pauses, and Continue resumes the helper, then the backend", async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("user_input"); await settle();
    expect(h.strip()).toMatchObject({ state: "paused", title: "Paused", reason: "user_input" });
    expect(h.bodies(PAUSE)).toEqual([{ reason: "user_input" }]);
    h.calls.length = 0;
    await h.control.resume();
    expect(h.calls).toEqual(["resume", "POST resume"]);
    expect(h.strip()).toMatchObject({ state: "driving", reason: null });
  });

  it("a second click on Continue does nothing", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input"); await settle(); h.calls.length = 0;
    await Promise.all([h.control.resume(), h.control.resume()]); await h.control.resume();
    expect(h.calls).toEqual(["resume", "POST resume"]);
  });

  it("the strip stays paused when a late status says driving", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input");
    await h.control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "Slack" });
    expect(h.strip()!.state).toBe("paused");
  });

  it("a pause for a password field ends by itself; a pause for user input doesn't", async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("secure_input"); await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "secure_input" });
    await h.control.resume(); // there is nothing to continue
    h.control.onHelperEvent("secure_input_ended"); await settle();
    expect(h.calls).toEqual(["POST pause", "POST resume"]); // the helper has nothing to resume
    expect(h.strip()!.state).toBe("driving");
    h.control.onHelperEvent("user_input"); h.control.onHelperEvent("secure_input"); h.control.onHelperEvent("secure_input_ended");
    await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    expect(h.bodies(RESUME)).toHaveLength(1);
  });

  it("Continue while a password field is active waits for it to end", async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("user_input"); h.control.onHelperEvent("secure_input"); await settle();
    await h.control.resume();
    expect(h.bodies(RESUME)).toEqual([]);
    expect(h.bodies(PAUSE).at(-1)).toEqual({ reason: "secure_input" });
    h.control.onHelperEvent("secure_input_ended"); await settle();
    expect(h.bodies(RESUME)).toHaveLength(1);
  });

  it("a Continue that the helper refuses ends the task", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input"); await settle(); h.calls.length = 0;
    h.answers.resume = new ScreenHelperError("The task was stopped.");
    await h.control.resume();
    expect(h.calls).toEqual(["resume", "halt", "clear", "POST stop", "drive off"]);
  });

  it("a Continue the backend didn't hear can be clicked again", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input"); await settle();
    h.replies[RESUME] = new Error("offline");
    await h.control.resume();
    expect(h.strip()!.state).toBe("paused");
    delete h.replies[RESUME];
    await h.control.resume();
    expect(h.strip()!.state).toBe("driving"); expect(h.bodies(RESUME)).toHaveLength(2);
  });

  it("nothing on the lane can end a takeover", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input"); await settle(); h.calls.length = 0;
    expect(await h.control.handle("screen.resume", {})).toEqual({ ok: false, error: "Unknown screen operation." });
    await h.control.handle("screen.drive", { state: "on" });
    await h.control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "" });
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    expect(h.calls).not.toContain("resume"); expect(h.bodies(RESUME)).toEqual([]);
  });

  it("a pause that ended while its message failed is told as ended", async () => {
    const h = harness(); await h.drive();
    let answer!: (reply: Reply) => void;
    h.replies[PAUSE] = new Promise<Reply>(resolve => { answer = resolve; });
    h.control.onHelperEvent("secure_input"); h.control.onHelperEvent("secure_input_ended");
    answer(new Error("timeout")); await settle();
    expect(h.bodies(RESUME)).toHaveLength(1); expect(h.strip()!.state).toBe("driving");
  });
});

describe("input that comes together with something else", () => {
  it("input that arrives together with the helper's answer to a Continue still pauses", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input", "key"); await settle();
    let answer!: (reply: Record<string, unknown>) => void;
    h.answers.resume = new Promise(resolve => { answer = resolve; });
    const going = h.control.resume(); await settle();
    // Both lines in one chunk: nothing awaited runs between them.
    answer({}); h.control.onHelperEvent("user_input", "click"); await going; await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    // The backend waits: it was never told to go on, or was told of the new pause.
    expect(h.bodies(RESUME).length).toBe(h.bodies(PAUSE).length - 1);
    expect(h.log).toHaveBeenLastCalledWith("[god mode] paused: click\n");
  });

  it("logs what kind of input paused the task, once", async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("user_input", "click"); h.control.onHelperEvent("user_input", "key"); await settle();
    expect(h.log.mock.calls).toEqual([["[god mode] paused: click\n"]]);
  });
});

describe("the other operations", () => {
  it("go to the helper as before", async () => {
    const h = harness();
    expect(await h.control.handle("screen.apps", {})).toMatchObject({ ok: true });
    expect(await h.control.handle("screen.point", { rect, note: "Here" })).toMatchObject({ ok: true });
    expect(await h.control.handle("screen.click", {})).toEqual({ ok: false, error: "Unknown screen operation." });
    expect(h.calls).toEqual(["apps", "point"]); expect(h.strips).toEqual([]);
  });

  it("refuse arguments they don't know", async () => {
    const h = harness();
    for (const [op, args] of [["screen.status", { state: "busy", title: "", detail: "" }], ["screen.status", { state: "driving" }],
      ["screen.presence", { mode: "never" }], ["screen.drive", { on: true }]] as const)
      expect(await h.control.handle(op, args)).toEqual({ ok: false, error: "That screen request has arguments the app can't use." });
    expect(h.calls).toEqual([]);
  });

  it("answer without a helper in this build", async () => {
    const h = harness(); h.state.installed = false;
    expect(await h.control.handle("screen.drive", { state: "on" })).toEqual({ ok: false, error: "Screen control isn't installed in this build." });
    await h.control.stop(); expect(h.calls).toEqual(["POST stop"]);
  });
});

describe("before something is sent", () => {
  /** A driving task whose microphone is on, and time in the test's hands. */
  const listening = async () => { vi.useFakeTimers(); const h = harness(); await h.drive(); h.control.listeningStarted(); return h; };
  const asked = (h: Harness) => {
    const seen: { answer?: unknown } = {};
    void h.control.handle("screen.presence", {}).then(answer => { seen.answer = answer; });
    return seen;
  };
  const later = (ms: number) => vi.advanceTimersByTimeAsync(ms);
  const there = { ok: true, result: { is_there: true } };

  it("the backend hears at once whether the user is there, and is refused once the task was stopped", async () => {
    const h = harness(); await h.drive();
    expect(await h.control.handle("screen.presence", {})).toEqual(there);
    h.state.isUserThere = false; expect(await h.control.handle("screen.presence", {})).toEqual({ ok: true, result: { is_there: false } });
    h.replies[STOP] = new Error("offline"); await h.control.stop();
    expect(await h.control.handle("screen.presence", {})).toEqual(stopped); h.control.end();
  });

  it("words just begun are waited for, and half a second more once they are known", async () => {
    const h = await listening(); h.control.speechBegan(); const seen = asked(h);
    await later(2_000); expect(seen.answer).toBeUndefined();
    h.control.speechHeard(); await later(400); expect(seen.answer).toBeUndefined();
    await later(200); expect(seen.answer).toEqual(there);
  });

  it("a stop in them refuses what was announced", async () => {
    const h = await listening(); h.control.speechBegan(); const seen = asked(h);
    await later(1_000); void h.control.stop(); await later(100); expect(seen.answer).toEqual(stopped);
  });

  it("noise holds it up for four seconds at most", async () => {
    const h = await listening(); h.control.speechBegan(); const seen = asked(h);
    await later(3_900); expect(seen.answer).toBeUndefined(); await later(200); expect(seen.answer).toEqual(there);
  });

  it("a held talk key is waited for longer, until it is let go and the words are known", async () => {
    const h = await listening(); h.control.talkKeyDown(); h.control.speechBegan(); const seen = asked(h);
    await later(10_000); expect(seen.answer).toBeUndefined();
    h.control.talkKeyUp(); h.control.speechHeard(); await later(600); expect(seen.answer).toEqual(there);
  });

  it("muted, nothing waits", async () => {
    const h = await listening(); h.control.speechBegan(); h.control.listeningEnded(); h.control.talkKeyDown(); h.control.speechBegan();
    const seen = asked(h); await later(0); expect(seen.answer).toEqual(there);
  });
});

it("talking to god mode is no reason for the task to pause", async () => {
  const h = harness(); await h.drive(); const calls = h.calls.length;
  for (const event of ["talk_down", "talk_up", "talk_cancelled"] as const) h.control.onHelperEvent(event);
  await settle(); expect(h.calls).toHaveLength(calls);
});
