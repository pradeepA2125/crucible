import { afterEach, describe, expect, it, vi } from "vitest";
import { ScreenHelper, ScreenHelperError, ScreenHelperTimeout, screenHelperPath, type ScreenHelperEvent } from "../src/screen/helper.js";
import type { OpenChannel } from "../src/voice/workers.js";

interface FakeChannel {
  sent: string[];
  closed: boolean;
  line(value: object | string): void;
  fail(): void;
}

function fakeHelper(timeoutMs?: number) {
  const channels: FakeChannel[] = [];
  const open: OpenChannel = (onLine, onFailure) => {
    const channel: FakeChannel = {
      sent: [], closed: false,
      line: value => onLine(typeof value === "string" ? value : JSON.stringify(value)),
      fail: () => onFailure(new Error("exit")),
    };
    channels.push(channel);
    return { send: line => { channel.sent.push(line); }, close: async () => { channel.closed = true; } };
  };
  const events: ScreenHelperEvent[] = [], inputs: unknown[] = [];
  return { helper: new ScreenHelper(open, 42, timeoutMs, (event, input) => { events.push(event); if (event === "user_input") inputs.push(input); }), channels, events, inputs };
}

const ready = { type: "ready", version: 1 };
const requests = (channel: FakeChannel): unknown[] => channel.sent.slice(1).map(line => JSON.parse(line) as unknown);

afterEach(() => { vi.useRealTimers(); });

describe("screen helper client", () => {
  it("starts the helper lazily with hello and waits for ready", async () => {
    const { helper, channels } = fakeHelper();
    expect(channels).toHaveLength(0);
    const answer = helper.request("observe", { app: "Calendar" });
    expect(channels[0]!.sent).toEqual(['{"type":"hello","ownPid":42}']);
    channels[0]!.line(ready);
    expect(requests(channels[0]!)).toEqual([{ app: "Calendar", type: "observe", id: "s1" }]);
    channels[0]!.line({ type: "observation", id: "s1", window: { frame: { width: 1 } }, groups: [{ id: "g1", parent: "e1" }] });
    await expect(answer).resolves.toEqual({ type: "observation", id: "s1", window: { frame: { width: 1 } }, groups: [{ id: "g1", parent: "e1" }] });
    await helper.close();
  });

  it("passes on what it says about the talk key", async () => {
    const { helper, channels, events } = fakeHelper();
    const answer = helper.request("talk_key", { on: true });
    channels[0]!.line(ready);
    expect(requests(channels[0]!)).toEqual([{ on: true, type: "talk_key", id: "s1" }]);
    channels[0]!.line({ type: "talk_key", id: "s1", on: true }); await answer;
    for (const event of ["talk_down", "talk_up", "talk_cancelled", "key_e"]) channels[0]!.line({ type: "event", event });
    expect(events).toEqual(["talk_down", "talk_up", "talk_cancelled"]);
    await helper.close();
  });

  it("matches answers by id", async () => {
    const { helper, channels } = fakeHelper();
    const first = helper.request("permissions", {});
    const second = helper.request("apps", {});
    channels[0]!.line(ready);
    expect(channels).toHaveLength(1);
    channels[0]!.line("not json");
    channels[0]!.line({ type: "error", error: "Unreadable input." });
    channels[0]!.line({ type: "apps", id: "s2", apps: [] });
    channels[0]!.line({ type: "permissions", id: "s1", accessibility: true });
    await expect(first).resolves.toMatchObject({ accessibility: true });
    await expect(second).resolves.toMatchObject({ apps: [] });
    await helper.close();
  });

  it("an error line rejects with its sentence", async () => {
    const { helper, channels } = fakeHelper();
    const answer = helper.request("observe", {});
    channels[0]!.line(ready);
    channels[0]!.line({ type: "error", id: "s1", error: "Calendar isn't running." });
    await expect(answer).rejects.toThrow(new ScreenHelperError("Calendar isn't running."));
    await helper.close();
  });

  it("a crash fails pending requests and the next request restarts it", async () => {
    const { helper, channels } = fakeHelper();
    const answer = helper.request("apps", {});
    channels[0]!.line(ready);
    channels[0]!.fail();
    await expect(answer).rejects.toThrow(new ScreenHelperError("The screen helper stopped."));
    const next = helper.request("apps", {});
    expect(channels).toHaveLength(2);
    channels[0]!.fail(); // the dead channel cannot take the new one down
    channels[1]!.line(ready);
    channels[1]!.line({ type: "apps", id: "s2", apps: [] });
    await expect(next).resolves.toMatchObject({ apps: [] });
    await helper.close();
  });

  it("a failure before ready rejects the waiting requests and starts afresh", async () => {
    const { helper, channels } = fakeHelper();
    const answer = helper.request("apps", {});
    channels[0]!.fail();
    await expect(answer).rejects.toThrow("The screen helper stopped.");
    expect(requests(channels[0]!)).toEqual([]);
    void helper.request("apps", {}).catch(() => {});
    expect(channels[1]!.sent).toEqual(['{"type":"hello","ownPid":42}']);
    await helper.close();
  });

  it("an open that throws rejects, and the next request tries again", async () => {
    const open = vi.fn<OpenChannel>(() => { throw new Error("spawn EACCES"); });
    const helper = new ScreenHelper(open, 42);
    await expect(helper.request("apps", {})).rejects.toThrow(new ScreenHelperError("The screen helper stopped."));
    await expect(helper.request("apps", {})).rejects.toThrow("The screen helper stopped.");
    expect(open).toHaveBeenCalledTimes(2);
  });

  it("times out", async () => {
    vi.useFakeTimers();
    const { helper, channels } = fakeHelper();
    const answer = expect(helper.request("observe", {}))
      .rejects.toBeInstanceOf(ScreenHelperTimeout);
    await vi.advanceTimersByTimeAsync(10_000);
    await answer;
    channels[0]!.line(ready);
    expect(requests(channels[0]!)).toEqual([]); // forgotten while waiting for ready: never sent
    channels[0]!.line({ type: "observation", id: "s1" }); // a late answer is ignored
    expect(vi.getTimerCount()).toBe(0);
    await helper.close();
  });

  it("close rejects what is pending, closes the channel and leaves no timers", async () => {
    vi.useFakeTimers();
    const { helper, channels } = fakeHelper();
    const answer = expect(helper.request("clear", {})).rejects.toThrow("The screen helper stopped.");
    await helper.close();
    await answer;
    expect(channels[0]!.closed).toBe(true);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("passes on what the helper says unasked, and nothing it doesn't know", async () => {
    const { helper, channels, events, inputs } = fakeHelper();
    void helper.request("drive", { state: "on" }).catch(() => {});
    channels[0]!.line(ready);
    for (const event of ["user_input", "esc_twice", "secure_input", "secure_input_ended", "stopped", "made_up"])
      channels[0]!.line({ type: "event", event });
    channels[0]!.line({ type: "event" });
    expect(events).toEqual(["user_input", "esc_twice", "secure_input", "secure_input_ended"]);
    // What kind of input it was, and nothing else that might be sent with it.
    for (const input of ["key", "click", "scroll", "move", "the letter e"]) channels[0]!.line({ type: "event", event: "user_input", input });
    expect(inputs).toEqual([undefined, "key", "click", "scroll", "move", undefined]);
    await helper.close();
  });

  it("reports that it died, but not that it was closed", async () => {
    const { helper, channels, events } = fakeHelper();
    expect(helper.running).toBe(false);
    void helper.request("apps", {}).catch(() => {});
    expect(helper.running).toBe(true);
    channels[0]!.fail();
    expect(events).toEqual(["stopped"]);
    expect(helper.running).toBe(false);
    void helper.request("apps", {}).catch(() => {});
    await helper.close();
    channels[1]!.fail();
    expect(events).toEqual(["stopped"]);
  });

  it("a request can have a limit of its own", async () => {
    vi.useFakeTimers();
    const { helper } = fakeHelper();
    const late = vi.fn();
    helper.request("act", {}, 60_000).catch(late);
    await vi.advanceTimersByTimeAsync(59_000);
    expect(late).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1_000);
    expect(late).toHaveBeenCalledOnce();
    await helper.close();
  });

  it("lives under the app's resources", () => {
    expect(screenHelperPath("/r")).toBe("/r/screen-native/crucible-screen");
  });
});
