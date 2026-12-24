import { afterEach, describe, expect, it, vi } from "vitest";
import type { BackendReply } from "../src/driver/bridge.js";
import { ScreenControl, type CardView, type Countdown, type ScreenBackendPath, type StripView } from "../src/screen/control.js";
import { ScreenHelperError, ScreenHelperTimeout, type ScreenHelper } from "../src/screen/helper.js";

const rect = { x: 10, y: 20, width: 80, height: 24 };
const card: CardView = { id: "card-1", kind: "send", title: "Send this message?", approve: "Send", reject: "Don't send",
  app: "Slack", facts: [["Window", "Dana"]], content: ["See you at five"], rect, note: "", needs_click: false };
const ok: BackendReply = { status: 200, body: {} };
const PAUSE = "/v1/driver/screen/pause", RESUME = "/v1/driver/screen/resume", STOP = "/v1/driver/screen/stop",
  DECISION = "/v1/driver/screen/decision";

type Reply = BackendReply | Error;
function harness() {
  /** Everything sent, to the helper and to the backend, in order. */
  const calls: string[] = [];
  const strips: StripView[] = [], cards: Array<CardView | null> = [], countdowns: Array<Countdown | null> = [];
  const state = { running: true, installed: true, approvals: "click" as "click" | "voice" | "never", isHoldToTalk: false, isPainting: true };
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
  const surface = { status: vi.fn((view: StripView) => { strips.push(view); }),
    card: vi.fn((view: CardView | null, countdown: Countdown | null, _voice: boolean, _isHoldToTalk: boolean, _isListening: boolean, _hasMissed: boolean) => { cards.push(view); countdowns.push(countdown);
      if (view && countdown && state.isPainting) control.countdownPainted(view.id); }) };
  const control: ScreenControl = new ScreenControl({ post, helper: () => state.installed ? helper : null, surface, log, approvals: () => state.approvals, isHoldToTalk: () => state.isHoldToTalk });
  const drive = async () => {
    expect(await control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
    await control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "Slack" });
    calls.length = 0;
  };
  return { control, calls, strips, cards, state, replies, answers, request, post, log, surface, drive,
    strip: () => strips.at(-1), card: () => cards.at(-1), countdown: () => countdowns.at(-1),
    show: () => control.handle("screen.card", { card }),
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
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    h.control.onHelperEvent("esc_twice");
    expect(h.strip()!.state).toBe("idle"); expect(h.card()).toBeNull(); // at once, not after the backend answered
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
    expect(await h.show()).toEqual(stopped);
    expect(await h.control.handle("screen.status", { state: "driving", title: "", detail: "" })).toEqual(stopped);
    expect(h.calls).toEqual([]); expect(h.card() ?? null).toBeNull(); expect(h.strip()!.state).toBe("idle");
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
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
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
    expect(h.log).toHaveBeenCalledOnce();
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

  it("a dead helper stops the task and clears the strip and card", async () => {
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    h.state.running = false;
    h.control.onHelperEvent("stopped"); await settle();
    expect(h.calls).toEqual(["POST stop"]);
    expect(h.strip()!.state).toBe("idle"); expect(h.card()).toBeNull();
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

  it("drive off clears the strip, the card and the ring", async () => {
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    await h.control.handle("screen.drive", { state: "off" });
    expect(h.calls).toEqual(["halt", "clear", "drive off"]);
    expect(h.strip()!.state).toBe("idle"); expect(h.card()).toBeNull();
  });

  it("an idle status ends it too", async () => {
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    expect(await h.control.handle("screen.status", { state: "idle", title: "", detail: "" })).toEqual({ ok: true, result: {} });
    expect(h.calls).toEqual(["clear", "drive off"]); expect(h.card()).toBeNull();
  });

  it("closing halts and switches off without asking the backend", async () => {
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    h.control.end();
    expect(h.calls).toEqual(["halt", "clear", "drive off"]);
    expect(h.strip()!.state).toBe("idle"); expect(h.card()).toBeNull();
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
    await h.control.handle("screen.drive", { state: "resting" });
    await h.show(); await h.control.handle("screen.card_clear", {});
    await h.control.handle("screen.drive", { state: "on" });
    await h.control.handle("screen.status", { state: "driving", title: "Crucible is driving", detail: "" });
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    expect(h.calls).not.toContain("resume"); expect(h.bodies(RESUME)).toEqual([]);
  });

  it("a takeover while a card waits is kept when the card closes unanswered: Continue appears once acting would go on", async () => {
    const h = harness(); await h.drive();
    await h.show(); // before resting, so the helper still watches
    h.control.onHelperEvent("user_input"); await settle();
    await h.control.handle("screen.drive", { state: "resting" }); h.calls.length = 0;
    expect(h.strip()!.state).toBe("driving"); expect(h.bodies(PAUSE)).toEqual([]);
    await h.control.handle("screen.card_clear", {});
    expect(h.bodies(PAUSE)).toEqual([]);
    await h.control.handle("screen.drive", { state: "on" }); await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    expect(h.bodies(PAUSE)).toEqual([{ reason: "user_input" }]);
    await h.control.resume();
    expect(h.calls.slice(-2)).toEqual(["resume", "POST resume"]); expect(h.strip()!.state).toBe("driving");
  });

  it("Continue between resting and the card would wake the helper, so it does nothing", async () => {
    const h = harness(); await h.drive(); h.control.onHelperEvent("user_input"); await settle();
    await h.control.handle("screen.drive", { state: "resting" }); h.calls.length = 0;
    await h.control.resume(); await h.show(); await h.control.resume();
    expect(h.calls).toEqual(["point"]);
  });

  it("a password field that is active while a card waits pauses afterwards, if it still is", async () => {
    const h = harness(); await h.drive(); await h.show();
    h.control.onHelperEvent("secure_input"); h.control.onHelperEvent("secure_input_ended"); h.control.onHelperEvent("secure_input");
    await settle(); expect(h.bodies(PAUSE)).toEqual([]);
    await h.control.handle("screen.card_clear", {}); await settle();
    expect(h.bodies(PAUSE)).toEqual([{ reason: "secure_input" }]);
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

describe("an answer to a card after a takeover", () => {
  /** The user's input paused the task, and then a card came. */
  const pausedThenAsked = async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("user_input", "scroll"); await settle();
    expect(h.bodies(PAUSE)).toHaveLength(1);
    await h.control.handle("screen.drive", { state: "resting" }); await h.show();
    h.calls.length = 0; h.strips.length = 0;
    return h;
  };
  /** What the backend does once it has the decision. */
  const goOn = async (h: Harness) => {
    await h.control.handle("screen.card_clear", {}); await h.control.handle("screen.drive", { state: "on" }); await settle();
  };
  const wasPaused = (h: Harness) => h.strips.some(({ state }) => state === "paused");

  it("the approval ends that pause, first in the helper and the backend, then it is sent", async () => {
    const h = await pausedThenAsked();
    await h.control.decide("card-1", "approve"); await goOn(h);
    expect(h.calls).toEqual(["clear", "resume", "POST resume", "POST decision", "drive on"]);
    expect(wasPaused(h)).toBe(false); expect(h.strip()!.state).toBe("driving");
    expect(h.bodies(PAUSE)).toHaveLength(1);
  });

  it("an approval by voice does the same", async () => {
    const h = await pausedThenAsked(); h.state.approvals = "voice"; h.control.listeningStarted();
    vi.useFakeTimers();
    h.control.hear("card-1", "approve", "Send it."); await vi.advanceTimersByTimeAsync(3_000); vi.useRealTimers(); await goOn(h);
    expect(h.calls.filter(call => call !== "clear")).toEqual(["resume", "POST resume", "POST decision", "drive on"]);
    expect(wasPaused(h)).toBe(false);
  });

  it("input while the card waited, which the backend never heard of, ends with the approval too", async () => {
    const h = harness(); await h.drive(); await h.show();
    h.control.onHelperEvent("user_input", "click"); await h.control.handle("screen.drive", { state: "resting" }); h.calls.length = 0;
    await h.control.decide("card-1", "approve"); await goOn(h);
    expect(h.calls).toEqual(["clear", "resume", "POST decision", "drive on"]); expect(h.strip()!.state).toBe("driving");
  });

  it("a change goes on as well, since the user asked for it", async () => {
    const h = await pausedThenAsked();
    await h.control.decide("card-1", "change", "Say six"); await goOn(h);
    expect(h.calls).toEqual(["clear", "resume", "POST resume", "POST decision", "drive on"]); expect(wasPaused(h)).toBe(false);
  });

  it.each(["before", "after"])("input after the approval pauses, %s the backend drives on", async when => {
    const h = await pausedThenAsked(); await h.control.decide("card-1", "approve");
    if (when === "before") h.control.onHelperEvent("user_input", "key");
    await goOn(h);
    if (when === "after") h.control.onHelperEvent("user_input", "key");
    await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" }); expect(h.bodies(PAUSE)).toHaveLength(2);
  });

  it("input while the decision is on its way pauses too", async () => {
    const h = await pausedThenAsked();
    let answer!: (reply: Reply) => void;
    h.replies[DECISION] = new Promise<Reply>(resolve => { answer = resolve; });
    const deciding = h.control.decide("card-1", "approve"); await settle();
    h.control.onHelperEvent("user_input", "key"); answer(ok); await deciding; await goOn(h);
    expect(h.strip()!.state).toBe("paused"); expect(h.bodies(PAUSE)).toHaveLength(2);
  });

  it("a password being entered still pauses", async () => {
    const h = await pausedThenAsked(); h.control.onHelperEvent("secure_input");
    await h.control.decide("card-1", "approve"); await goOn(h);
    expect(h.bodies(RESUME)).toEqual([]); expect(h.bodies(PAUSE).at(-1)).toEqual({ reason: "secure_input" });
    expect(h.strip()).toMatchObject({ state: "paused", reason: "secure_input" });
    h.control.onHelperEvent("secure_input_ended"); await settle();
    expect(h.strip()!.state).toBe("driving"); expect(h.bodies(RESUME)).toHaveLength(1);
  });

  it("a rejection leaves nothing paused, and doesn't wake the helper", async () => {
    const h = await pausedThenAsked();
    await h.control.decide("card-1", "reject"); await goOn(h);
    expect(h.calls).not.toContain("resume"); expect(h.bodies(PAUSE)).toHaveLength(1);
    expect(wasPaused(h)).toBe(false);
  });

  it("a rejection that did not arrive leaves the pause for the next answer to end", async () => {
    const h = await pausedThenAsked(); h.replies[DECISION] = { status: 422, body: {} };
    await h.control.decide("card-1", "reject"); delete h.replies[DECISION]; h.calls.length = 0;
    await h.control.decide("card-1", "approve");
    expect(h.calls).toEqual(["clear", "resume", "POST resume", "POST decision"]);
  });

  it("a helper that can't go on ends the task, and the approval is never sent", async () => {
    const h = await pausedThenAsked(); h.answers.resume = new ScreenHelperError("The task was stopped.");
    await h.control.decide("card-1", "approve");
    expect(h.bodies(DECISION)).toEqual([]); expect(h.bodies(STOP)).toHaveLength(1); expect(h.card()).toBeNull();
  });

  it("stopped while the helper is asked to go on, the approval is never sent", async () => {
    const h = await pausedThenAsked();
    let answer!: (reply: Record<string, unknown>) => void;
    h.answers.resume = new Promise(resolve => { answer = resolve; });
    const deciding = h.control.decide("card-1", "approve"); await h.control.stop(); answer({}); await deciding;
    expect(h.bodies(DECISION)).toEqual([]); expect(h.bodies(RESUME)).toEqual([]);
  });

  it("a pause still on its way to the backend is ended after it arrived, not before", async () => {
    const h = harness(); await h.drive();
    let answer!: (reply: Reply) => void;
    h.replies[PAUSE] = new Promise<Reply>(resolve => { answer = resolve; });
    h.control.onHelperEvent("user_input", "key"); await h.control.handle("screen.drive", { state: "resting" }); await h.show();
    const deciding = h.control.decide("card-1", "approve"); await settle();
    expect(h.bodies(RESUME)).toEqual([]); expect(h.bodies(DECISION)).toEqual([]);
    answer(ok); await deciding;
    expect(h.calls.slice(-2)).toEqual(["POST resume", "POST decision"]);
  });

  it("a Continue the backend didn't hear is told again once acting goes on", async () => {
    const h = await pausedThenAsked(); h.replies[RESUME] = new Error("offline");
    await h.control.decide("card-1", "approve"); delete h.replies[RESUME];
    expect(h.bodies(DECISION)).toHaveLength(1);
    await goOn(h);
    expect(h.bodies(RESUME)).toHaveLength(2); expect(h.strip()!.state).toBe("driving");
  });

  it.each(["a Continue", "an approval"])("input that arrives together with the helper's answer to %s still pauses", async which => {
    const h = which === "a Continue" ? harness() : await pausedThenAsked();
    if (which === "a Continue") { await h.drive(); h.control.onHelperEvent("user_input", "key"); await settle(); }
    const before = h.bodies(PAUSE).length;
    let answer!: (reply: Record<string, unknown>) => void;
    h.answers.resume = new Promise(resolve => { answer = resolve; });
    const going = which === "a Continue" ? h.control.resume() : h.control.decide("card-1", "approve");
    await settle();
    // Both lines in one chunk: nothing awaited runs between them.
    answer({}); h.control.onHelperEvent("user_input", "click");
    await going; if (which === "an approval") await goOn(h);
    await settle();
    expect(h.strip()).toMatchObject({ state: "paused", reason: "user_input" });
    // The backend waits: it was never told to go on, or was told of the new pause.
    expect(h.bodies(RESUME).length).toBe(h.bodies(PAUSE).length - before);
    expect(h.log).toHaveBeenLastCalledWith("[god mode] paused: click\n");
  });

  it("logs what kind of input paused the task, once", async () => {
    const h = harness(); await h.drive();
    h.control.onHelperEvent("user_input", "click"); h.control.onHelperEvent("user_input", "key"); await settle();
    expect(h.log.mock.calls).toEqual([["[god mode] paused: click\n"]]);
  });
});

describe("the card", () => {
  it("is shown with a ring on its control, both gone when it closes", async () => {
    const h = harness(); await h.drive();
    expect(await h.show()).toEqual({ ok: true, result: {} });
    expect(h.card()).toEqual(card);
    expect(h.request).toHaveBeenLastCalledWith("point", { rect: { x: 10, y: 20, w: 80, h: 24 }, note: "", hold: true });
    await h.control.handle("screen.card_clear", {});
    expect(h.card()).toBeNull(); expect(h.calls).toEqual(["point", "clear"]);
  });

  it("is shown without a ring when there is no place for one or the helper refuses", async () => {
    const h = harness(); await h.drive();
    await h.control.handle("screen.card", { card: { ...card, rect: null } });
    expect(h.calls).toEqual([]);
    h.answers.point = new ScreenHelperError("Slack is behind another window.");
    expect(await h.show()).toEqual({ ok: true, result: {} }); await settle();
    expect(h.card()).toEqual(card);
    expect(h.log).toHaveBeenCalledOnce(); expect(h.log.mock.calls[0]![0]).not.toContain("Slack");
  });

  it("that can't be shown is an error, so the task doesn't wait for an answer", async () => {
    const h = harness(); await h.drive();
    h.surface.card.mockImplementation(() => { throw new Error("window gone"); });
    expect(await h.show()).toEqual({ ok: false, error: "The approval card could not be shown." });
    await h.control.decide("card-1", "approve");
    expect(h.bodies(DECISION)).toEqual([]);
  });

  it("must have exactly the agreed shape", async () => {
    const h = harness(); await h.drive();
    const { note: _note, ...withoutNote } = card;
    for (const wrong of [{ ...card, extra: 1 }, withoutNote, { ...card, kind: "pay" }, { ...card, facts: [["Window"]] },
      { ...card, content: "text" }, { ...card, rect: { x: 1, y: 1, w: 1, h: 1 } }, { ...card, id: "" }])
      expect(await h.control.handle("screen.card", { card: wrong })).toEqual({ ok: false, error: "That screen request has arguments the app can't use." });
    expect(h.cards.filter(Boolean)).toEqual([]);
  });

  it("a decision goes to the backend once, and takes the card and ring away", async () => {
    const h = harness(); await h.drive(); await h.show(); h.calls.length = 0;
    await Promise.all([h.control.decide("card-1", "approve"), h.control.decide("card-1", "approve")]);
    expect(h.calls).toEqual(["clear", "POST decision"]); expect(h.card()).toBeNull();
    expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "approve" }]);
  });

  it("a change carries the user's words", async () => {
    const h = harness(); await h.drive(); await h.show();
    await h.control.decide("card-1", "change", "Say six");
    expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "change", text: "Say six" }]);
  });

  it("a decision for a card that is no longer shown is not posted", async () => {
    const h = harness(); await h.drive();
    await h.control.decide("card-1", "approve");
    await h.show(); await h.control.handle("screen.card", { card: { ...card, id: "card-2" } });
    await h.control.decide("card-1", "approve");
    await h.control.handle("screen.card_clear", {}); await h.control.decide("card-2", "approve");
    await h.show(); await h.control.stop(); await h.control.decide("card-1", "approve");
    expect(h.bodies(DECISION)).toEqual([]);
  });

  it("a decision the backend didn't get brings the card back; one for a closed card doesn't", async () => {
    const h = harness(); await h.drive(); await h.show();
    h.replies[DECISION] = new Error("offline");
    await h.control.decide("card-1", "approve");
    // It may have arrived all the same.
    expect(h.card()).toEqual({ ...card, note: "Your first answer may already have counted. Check Slack before you answer again." });
    expect(h.log).toHaveBeenCalledOnce();
    h.replies[DECISION] = { status: 404, body: {} };
    await h.control.decide("card-1", "approve");
    expect(h.card()).toBeNull(); expect(h.log).toHaveBeenCalledOnce();
  });

  it("an answer the backend refused brings the card back as it was", async () => {
    const h = harness(); await h.drive(); await h.show(); h.replies[DECISION] = { status: 422, body: {} };
    await h.control.decide("card-1", "change", "x");
    expect(h.card()).toEqual(card);
  });

  it("a card that closed while the decision was on its way stays closed", async () => {
    const h = harness(); await h.drive(); await h.show();
    let answer!: (reply: Reply) => void;
    h.replies[DECISION] = new Promise<Reply>(resolve => { answer = resolve; });
    const deciding = h.control.decide("card-1", "approve");
    await h.control.handle("screen.card_clear", {});
    answer(new Error("timeout")); await deciding;
    expect(h.card()).toBeNull();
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
      ["screen.card_clear", { id: "card-1" }], ["screen.drive", { on: true }]] as const)
      expect(await h.control.handle(op, args)).toEqual({ ok: false, error: "That screen request has arguments the app can't use." });
    expect(h.calls).toEqual([]);
  });

  it("answer without a helper in this build", async () => {
    const h = harness(); h.state.installed = false;
    expect(await h.control.handle("screen.drive", { state: "on" })).toEqual({ ok: false, error: "Screen control isn't installed in this build." });
    await h.control.stop(); expect(h.calls).toEqual(["POST stop"]);
  });
});

describe("approving by voice", () => {
  /** A driving task with a card, the setting on, and time in the test's hands. */
  const asked = async (view: CardView = card) => {
    vi.useFakeTimers();
    const h = harness(); await h.drive(); h.state.approvals = "voice"; h.control.listeningStarted();
    await h.control.handle("screen.card", { card: view }); h.calls.length = 0;
    return h;
  };
  const later = (ms: number) => vi.advanceTimersByTimeAsync(ms);

  it("tells the backend how to ask, as it is now, and refuses once the task was stopped", async () => {
    const h = harness(); await h.drive();
    for (const mode of ["click", "never", "voice"] as const) {
      h.state.approvals = mode; expect(await h.control.handle("screen.approvals", {})).toEqual({ ok: true, result: { mode } });
    }
    expect((await h.control.handle("screen.approvals", { mode: "never" })).ok).toBe(false);
    h.replies[STOP] = new Error("offline"); await h.control.stop();
    expect(await h.control.handle("screen.approvals", {})).toEqual(stopped); h.control.end();
  });

  it("a card shown although the user chose not to be asked takes a spoken yes as well", async () => {
    const h = await asked(); h.state.approvals = "never";
    expect(h.control.hear("card-1", "approve", "Yes.")).toBe(""); expect(h.countdown()?.left).toBe(3);
  });

  it("counts down 3, 2, 1 and then decides once, by voice", async () => {
    const h = await asked();
    expect(h.control.hear("card-1", "approve", "Send it.")).toBe("");
    expect(h.countdown()).toEqual({ left: 3, phrase: "Send it.", doing: "Sending" });
    expect(h.strip()).toEqual({ state: "waiting", title: "Sending in 3", detail: "You said “Send it.”", reason: null });
    await later(1_000); expect(h.countdown()?.left).toBe(2); expect(h.strip()!.title).toBe("Sending in 2");
    await later(1_000); expect(h.countdown()?.left).toBe(1);
    await later(900); expect(h.calls).toEqual([]);
    await later(100);
    expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "approve", by: "voice" }]);
    expect(h.card()).toBeNull(); expect(h.countdown()).toBeNull(); expect(h.strip()!.title).toBe("Crucible is driving");
    await later(10_000); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("says what it is about to do", async () => {
    for (const [kind, title] of [["delete", "Deleting in 3"], ["replace", "Replacing in 3"], ["share", "Sharing in 3"], ["other", "Going on in 3"]] as const) {
      const h = await asked({ ...card, kind });
      expect(h.control.hear("card-1", "approve", "go for it")).toBe(""); expect(h.strip()!.title).toBe(title);
    }
  });

  it.each([
    ["speech begins", (h: Harness) => { h.control.speechBegan(); }],
    ["the talk key goes down", (h: Harness) => { h.control.talkKeyDown(); }],
    ["the user leaves the Mac", (h: Harness) => { h.control.userLeft(); }],
    ["nobody listens any more", (h: Harness) => { h.control.listeningEnded(); }],
    ["Cancel is clicked", (h: Harness) => { h.control.cancelCountdown("card-1"); }],
    ["the setting is switched off", (h: Harness) => { h.state.approvals = "click"; }],
  ])("ends the countdown and keeps the card when %s", async (_when, act) => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(2_500);
    act(h); await later(10_000);
    expect(h.calls).toEqual([]); expect(h.card()).toEqual(card); expect(h.countdown()).toBeNull();
    expect(h.strip()!.title).toBe("Crucible is driving");
    await h.control.decide("card-1", "approve"); // a click still works
    expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "approve" }]);
  });

  it.each([
    ["Esc twice", (h: Harness) => { h.control.onHelperEvent("esc_twice"); }],
    ["stop", (h: Harness) => { void h.control.stop(); }],
    ["a new card", (h: Harness) => { void h.control.handle("screen.card", { card: { ...card, id: "card-2" } }); }],
    ["the card closing", (h: Harness) => { void h.control.handle("screen.card_clear", {}); }],
    ["god mode closing", (h: Harness) => { h.control.end(); }],
    ["a click on Don't send", (h: Harness) => { void h.control.decide("card-1", "reject"); }],
  ])("ends it without the card on %s", async (_when, act) => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(2_500);
    act(h);
    expect(h.countdown()).toBeNull(); expect(h.card()?.id).not.toBe("card-1");
    await later(10_000);
    expect(h.bodies(DECISION).filter(body => body.decision === "approve")).toEqual([]);
  });

  it("the three seconds start only once the countdown is painted, and once", async () => {
    const h = await asked(); h.state.isPainting = false;
    expect(h.control.hear("card-1", "approve", "send it")).toBe("");
    await later(900); expect(h.countdown()?.left).toBe(3);
    h.control.countdownPainted("card-0"); h.control.countdownPainted("card-1");
    await later(500); h.control.countdownPainted("card-1"); // the other window
    await later(2_499); expect(h.bodies(DECISION)).toEqual([]);
    await later(1); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("a countdown not painted within a second ends, and a late paint doesn't bring it back", async () => {
    const h = await asked(); h.state.isPainting = false; h.control.hear("card-1", "approve", "send it");
    await later(1_000); expect(h.countdown()).toBeNull(); expect(h.card()).toEqual(card);
    h.control.countdownPainted("card-1"); await later(10_000); expect(h.calls).toEqual([]);
  });

  it.each([
    ["unsure", "Should I do what the card says?"], [null, "I didn't get that. Say it again, or use the card."],
  ] as const)("hearing what is %s ends a running countdown", async (meaning, said) => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(2_500);
    expect(h.control.hear("card-1", meaning, "hm")).toBe(said); expect(h.countdown()).toBeNull();
    await later(10_000); expect(h.calls).toEqual([]); expect(h.card()).toEqual(card);
  });

  it.each([true, false])("a spoken stop ends the task as the Stop button does, with a countdown running: %s", async isCounting => {
    const h = await asked(); if (isCounting) h.control.hear("card-1", "approve", "send it");
    expect(h.control.hear("card-1", "stop", "Stop.")).toBe("");
    expect(h.countdown()).toBeNull(); expect(h.card()).toBeNull(); expect(h.strip()!.state).toBe("idle");
    await later(10_000); expect(h.calls).toEqual(["halt", "clear", "POST stop", "drive off"]);
  });

  it("a stop reaches the task also when its card has closed, and nothing when no task runs", async () => {
    const h = await asked(); await h.control.handle("screen.card_clear", {}); h.calls.length = 0;
    expect(h.control.hear("card-1", "stop", "Stop.")).toBe(""); await later(0);
    expect(h.bodies(STOP)).toHaveLength(1);
    h.control.hear("card-1", "stop", "Stop."); await later(0); expect(h.bodies(STOP)).toHaveLength(1);
    expect(await h.control.handle("screen.drive", { state: "on" })).toMatchObject({ ok: true });
  });

  it("the same approval said again starts a new three seconds", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(2_500);
    expect(h.control.hear("card-1", "approve", "send it")).toBe(""); expect(h.countdown()?.left).toBe(3);
    await later(2_999); expect(h.bodies(DECISION)).toEqual([]);
    await later(1); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("switching the setting off ends it at once, also when it is on again right after; the hint follows", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(1_100);
    h.state.approvals = "click"; h.control.voiceChoicesChanged();
    expect(h.countdown()).toBeNull(); expect(h.surface.card).toHaveBeenLastCalledWith(card, null, false, false, true, false);
    h.state.approvals = "voice"; h.control.voiceChoicesChanged();
    expect(h.surface.card).toHaveBeenLastCalledWith(card, null, true, false, true, false);
    await later(10_000); expect(h.calls).toEqual([]);
  });

  it("the hint names voice only while somebody listens, and follows it while the card is open", async () => {
    const h = harness(); await h.drive(); h.state.approvals = "voice"; await h.show();
    const isNamed = () => h.surface.card.mock.lastCall![2];
    expect(isNamed()).toBe(false); // no voice session yet
    h.control.listeningStarted(); expect(isNamed()).toBe(true);
    h.control.listeningEnded(); expect(isNamed()).toBe(false); // muted, or the session ended
    h.control.listeningStarted(); expect(isNamed()).toBe(true);
    const shown = h.surface.card.mock.calls.length; h.control.listeningStarted(); expect(h.surface.card).toHaveBeenCalledTimes(shown);
    await h.control.handle("screen.card", { card: { ...card, id: "card-2", kind: "buy", needs_click: true } }); expect(isNamed()).toBe(false);
    await h.control.stop(); await h.drive(); await h.show(); expect(isNamed()).toBe(true); // the session outlives a task
  });

  it("the talk key ends a countdown, and what is said in the hold can count again", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it");
    h.control.talkKeyDown(); expect(h.countdown()).toBeNull(); expect(h.card()).toEqual(card);
    expect(h.control.hear("card-1", "approve", "send it")).toBe(""); await later(3_000); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("an approval said before the microphone went off, but understood after, starts nothing", async () => {
    const h = await asked(); h.control.listeningEnded();
    expect((["approve", "unsure"] as const).map(meaning => h.control.hear("card-1", meaning, "send it"))).toEqual(["Please use the buttons on the card.", ""]);
    expect(h.countdown()).toBeNull(); expect(h.control.hear("card-1", "reject", "No.")).toBe("");
    await later(10_000); expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "reject", by: "voice" }]);
  });

  it("the last tick approves nothing once the setting reads as off, though nobody ended the countdown", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); await later(2_999); h.state.approvals = "click";
    await later(10_000); expect(h.bodies(DECISION)).toEqual([]); expect(h.countdown()).toBeNull();
  });

  it("tells apart that somebody listens and that words can approve", async () => {
    const h = harness(); await h.drive(); await h.show();
    const said = () => { const call = h.surface.card.mock.lastCall!; return { voice: call[2], isListening: call[4] }; };
    expect(said()).toEqual({ voice: false, isListening: false });
    h.control.listeningStarted(); expect(said()).toEqual({ voice: false, isListening: true });
    h.control.listeningEnded(); expect(said()).toEqual({ voice: false, isListening: false });
  });

  it("the hint follows the talk key being switched on and off while the card is open", async () => {
    const h = harness(); await h.drive(); h.state.approvals = "voice"; h.control.listeningStarted(); await h.show();
    const said = () => h.surface.card.mock.lastCall!.slice(2, 4);
    expect(said()).toEqual([true, false]);
    h.state.isHoldToTalk = true; h.control.voiceChoicesChanged(); expect(said()).toEqual([true, true]);
    h.state.isHoldToTalk = false; h.control.voiceChoicesChanged(); expect(said()).toEqual([true, false]);
  });

  it("talking to god mode is no reason for the task to pause", async () => {
    const h = harness(); await h.drive(); const calls = h.calls.length;
    for (const event of ["talk_down", "talk_up", "talk_cancelled"] as const) h.control.onHelperEvent(event);
    await settle(); expect(h.calls).toHaveLength(calls);
  });

  it("muting ends a countdown and takes voice out of the hint in one step", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it"); const shown = h.surface.card.mock.calls.length;
    h.control.listeningEnded();
    expect(h.surface.card).toHaveBeenCalledTimes(shown + 1); expect(h.surface.card).toHaveBeenLastCalledWith(card, null, false, false, false, false);
  });

  it("listening that starts or ends with no task shows nothing", () => {
    const h = harness(); h.control.listeningStarted(); h.control.listeningEnded();
    expect(h.surface.card).not.toHaveBeenCalled(); expect(h.surface.status).not.toHaveBeenCalled();
  });

  it("Send now decides at once, as a click", async () => {
    const h = await asked();
    await h.control.approveNow("card-1"); expect(h.calls).toEqual([]); // nothing counts down
    h.control.hear("card-1", "approve", "send it");
    await h.control.approveNow("card-0"); expect(h.bodies(DECISION)).toEqual([]);
    await h.control.approveNow("card-1");
    expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "approve", by: "click" }]);
    await later(10_000); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("takes a card that doesn't say whether it needs a click as one that does", async () => {
    const { needs_click: _unsaid, ...older } = card, h = await asked(older as CardView);
    expect(h.control.hear("card-1", "approve", "Yes.")).toBe("This might cost money, so it needs your click.");
  });

  it.each([{ kind: "buy", needs_click: true }, { kind: "other", needs_click: true }, { kind: "send", needs_click: true }] as const)("never counts down for a card that needs a click: %o", async over => {
    const h = await asked({ ...card, ...over });
    for (const meaning of ["approve", "unsure"] as const) expect(h.control.hear("card-1", meaning, "Yes.")).toBe("This might cost money, so it needs your click.");
    await later(10_000);
    expect(h.calls).toEqual([]); expect(h.countdown()).toBeNull();
    expect(h.surface.card).toHaveBeenLastCalledWith(expect.anything(), null, false, false, true, false); // nor does it offer to
    h.control.hear("card-1", "reject", "No."); await later(0); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("a rejection is sent at once, with the setting on or off", async () => {
    for (const isOn of [true, false]) {
      const h = await asked(); h.state.approvals = isOn ? "voice" : "click";
      expect(h.control.hear("card-1", "reject", "Nah.")).toBe(""); await later(0);
      expect(h.bodies(DECISION)).toEqual([{ card_id: "card-1", decision: "reject", by: "voice" }]); expect(h.card()).toBeNull();
    }
  });

  it("with the setting off an approval points at the buttons, once per card", async () => {
    const h = await asked(); h.state.approvals = "click";
    const say = (id: string) => (["approve", "unsure", "asked_elsewhere"] as const).map(meaning => h.control.hear(id, meaning, "Yes."));
    expect(say("card-1")).toEqual(["Please use the buttons on the card.", "", ""]);
    await h.control.handle("screen.card", { card: { ...card, id: "card-2" } }); expect(say("card-2")[0]).toBe("Please use the buttons on the card.");
    h.calls.length = 0;
    await later(10_000); expect(h.calls).toEqual([]);
  });

  it.each(["send", "delete", "replace", "share", "other"] as const)("an unclear answer to a card that asks to %s is asked about once", async kind => {
    const h = await asked({ ...card, kind }), question = "Should I do what the card says?";
    expect([1, 2, 3].map(() => h.control.hear("card-1", "unsure", "Hm."))).toEqual([question, "Please use the buttons on the card.", ""]);
    await later(10_000); expect(h.calls).toEqual([]);
    await h.control.handle("screen.card", { card: { ...card, kind, id: "card-2" } });
    expect(h.control.hear("card-2", "unsure", "Hm.")).toBe(question);
    expect(h.control.hear("card-2", "approve", "Yes.")).toBe(""); expect(h.countdown()?.left).toBe(3);
  });

  it("what nobody could understand is said once per card, and leaves it open", async () => {
    const h = await asked(), missed = "I didn't get that. Say it again, or use the card.";
    expect(["Hm.", "What?", "Hm."].map(words => h.control.hear("card-1", null, words))).toEqual([missed, "", ""]);
    expect(h.card()).toEqual(card); await h.control.handle("screen.card", { card: { ...card, id: "card-2" } });
    expect(h.control.hear("card-2", null, "Hm.")).toBe(missed); await later(10_000); expect(h.bodies(DECISION)).toEqual([]);
  });

  it("a yes to another question of Crucible's is always asked about, and starts nothing", async () => {
    const h = await asked();
    for (let i = 0; i < 3; i++) expect(h.control.hear("card-1", "asked_elsewhere", "Yes.")).toBe("Should I do what the card says?");
    expect(h.countdown()).toBeNull(); expect(h.control.hear("card-1", "approve", "Yes.")).toBe(""); expect(h.countdown()?.left).toBe(3);
  });

  it("an answer begun before the card could be read is asked about, also while its window isn't painted", async () => {
    const h = await asked(); Object.assign(h.surface, { cardShownSince: () => null });
    for (let i = 0; i < 2; i++) expect(h.control.hear("card-1", "too_early", "Yes.")).toBe("The card has only just come up. Should I do what it says?");
    h.state.approvals = "click"; // then a yes to that question would not count
    expect(h.control.hear("card-1", "too_early", "No.")).toBe("The card has only just come up. Say it again, or use the card.");
    await later(10_000); expect(h.calls).toEqual([]); expect(h.countdown()).toBeNull(); expect(h.card()).toEqual(card);
  });

  it("the hint says that an answer was missed, until the next one is understood", async () => {
    const h = await asked(), hasMissed = () => h.surface.card.mock.lastCall![5];
    expect(hasMissed()).toBe(false);
    h.control.hear("card-1", null, "Hm."); expect(hasMissed()).toBe(true);
    h.control.hear("card-1", null, "Hm."); expect(hasMissed()).toBe(true);
    h.control.hear("card-1", "unsure", "Hm."); expect(hasMissed()).toBe(false);
    // Carried out at the backend, so there is nothing to say; that the card was missed no longer holds.
    h.control.hear("card-1", null, "Hm."); expect(h.control.hear("card-1", "change", "Make it friendlier.")).toBe(""); expect(hasMissed()).toBe(false);
    h.control.hear("card-1", null, "Hm."); await h.control.handle("screen.card", { card: { ...card, id: "card-2" } }); expect(hasMissed()).toBe(false);
    expect(h.control.hear("card-1", null, "Hm.")).toBe(""); expect(hasMissed()).toBe(false); // that one is gone
  });

  it("nothing said about a card holds a word that answers one", async () => {
    const answers = /\b(?:yes|no|okay|ok|sure|go|stop|wait|approve|approval|send|delete)\b/i, said = new Set<string>();
    for (const kind of ["send", "delete", "replace", "share", "other", "buy"] as const) for (const isOn of [true, false]) {
      const h = await asked({ ...card, kind }); h.state.approvals = isOn ? "voice" : "click";
      for (const meaning of ["approve", "asked_elsewhere", "too_early", "unsure", "unsure", null] as const) said.add(h.control.hear("card-1", meaning, "x"));
      h.control.end();
    }
    expect(said.size).toBeGreaterThan(5); for (const sentence of said) expect(sentence).not.toMatch(answers);
  });

  it("an answer to another card or to one already answered does nothing", async () => {
    const h = await asked();
    expect(h.control.hear("card-0", "approve", "send it")).toBe("Please use the buttons on the card.");
    await later(10_000); expect(h.calls).toEqual([]);
    const deciding = h.control.decide("card-1", "approve");
    h.control.hear("card-1", "reject", "No."); expect(h.control.cardShown()).toBeNull();
    await deciding; expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("shows the user's words in one line of at most 60 characters", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", `  Yes,\n go ${"on ".repeat(40)}`);
    expect(h.countdown()!.phrase).toHaveLength(60); expect(h.countdown()!.phrase).toMatch(/^Yes, go on on/);
  });

  it("tells which card is shown and since when, and trusts the window about that", async () => {
    const h = await asked(), since = Date.now();
    await later(700); expect(h.control.cardShown()).toEqual({ id: "card-1", since });
    // A card that isn't painted yet, or is being changed, is not one the user can have answered.
    const cardShownSince = vi.fn((): number | null => null); Object.assign(h.surface, { cardShownSince });
    expect(h.control.cardShown()).toBeNull(); h.control.hear("card-1", "approve", "send it"); expect(h.countdown()).toBeNull();
    cardShownSince.mockReturnValue(since + 100); expect(h.control.cardShown()).toEqual({ id: "card-1", since: since + 100 });
    await h.control.handle("screen.card_clear", {}); expect(h.control.cardShown()).toBeNull();
  });

  it("tells an open card that can't be answered now from none", async () => {
    const h = await asked(); Object.assign(h.surface, { cardShownSince: () => null });
    expect(h.control.openCard()).toEqual({ id: "card-1", isBeingChanged: false });
    const isCardBeingChanged = vi.fn(() => true); Object.assign(h.surface, { isCardBeingChanged });
    expect(h.control.openCard()).toEqual({ id: "card-1", isBeingChanged: true });
    void h.control.decide("card-1", "approve"); expect(h.control.openCard()).toBeNull(); // answered
    await later(0); expect(h.control.openCard()).toBeNull();
  });

  it("the user's own input meanwhile is no take-over, as at any card", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "send it");
    h.control.onHelperEvent("user_input"); await later(2_999);
    expect(h.bodies(PAUSE)).toEqual([]); expect(h.strip()!.title).toBe("Sending in 1");
    await later(1); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("a decision that did not arrive brings the card back, waiting and in doubt", async () => {
    const h = await asked(); h.replies[DECISION] = new Error("offline");
    h.control.hear("card-1", "approve", "send it"); await later(3_000);
    expect(h.card()!.note).toContain("Check Slack"); expect(h.countdown()).toBeNull();
    await later(10_000); expect(h.bodies(DECISION)).toHaveLength(1);
  });

  it("a countdown nobody can see approves nothing", async () => {
    const h = await asked();
    h.surface.status.mockImplementation(() => { throw new Error("window gone"); });
    expect(h.control.hear("card-1", "approve", "send it")).toBe("Please use the buttons on the card.");
    await later(10_000); expect(h.bodies(DECISION)).toEqual([]);
    h.surface.status.mockImplementation(() => {});
    h.control.hear("card-1", "approve", "send it"); await later(1_500);
    h.surface.card.mockImplementation(() => { throw new Error("window gone"); });
    await later(10_000); expect(h.bodies(DECISION)).toEqual([]);
  });

  it("logs that a voice was heard, for what and how it ended, and never the words", async () => {
    const h = await asked(); h.control.hear("card-1", "approve", "go for it"); h.control.speechBegan();
    h.control.hear("card-1", "approve", "go for it"); await later(3_000);
    const logged = h.log.mock.calls.map(([line]) => line as string);
    expect(logged).toHaveLength(4); expect(logged[0]).toContain("send");
    expect(logged.join("").toLowerCase()).not.toMatch(/go for it|see you|dana|slack/);
  });
});
