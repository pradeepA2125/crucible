import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TalkKey, TalkKeyDetector, WindowKeys, type KeyChange, type TalkPhase, type WindowKeyInput } from "../src/screen/talk-key.js";

const DOWN: KeyChange = { kind: "talk_key", isDown: true, isAlone: true }, UP: KeyChange = { kind: "talk_key", isDown: false, isAlone: true };
const OTHER: KeyChange = { kind: "other_key" }, PASSED: KeyChange = { kind: "time_passed" }, LOST: KeyChange = { kind: "lost" };

/** `TalkKeyTests.swift` in the helper runs the same cases against its own detector. */
describe("the talk key's rules", () => {
  const events = (changes: [KeyChange, number][]): (TalkPhase | null)[] => {
    const detector = new TalkKeyDetector();
    return changes.map(([change, seconds]) => detector.note(change, seconds * 1000));
  };
  it("a quick tap is not talking", () => {
    expect(events([[DOWN, 0], [UP, 0.1], [PASSED, 0.2]])).toEqual([null, null, null]);
  });
  it("holding gives down, then up", () => {
    expect(events([[DOWN, 0], [PASSED, 0.1], [PASSED, 0.2], [PASSED, 1], [UP, 2], [UP, 2.1]])).toEqual([null, null, "down", null, "up", null]);
  });
  it("another key while holding cancels", () => {
    expect(events([[DOWN, 0], [PASSED, 0.2], [OTHER, 0.5], [PASSED, 0.8], [UP, 1]])).toEqual([null, "down", "cancelled", null, null]);
  });
  it("another key before the mark is a shortcut, not talking", () => {
    expect(events([[DOWN, 0], [OTHER, 0.1], [PASSED, 0.3], [UP, 1]])).toEqual([null, null, null, null]);
  });
  it("pressed together with another modifier is not talking", () => {
    expect(events([[{ ...DOWN, isAlone: false }, 0], [PASSED, 0.3], [UP, 1]])).toEqual([null, null, null]);
  });
  it("a key-up that never came cancels", () => {
    expect(events([[DOWN, 0], [PASSED, 0.2], [LOST, 5], [UP, 6]])).toEqual([null, "down", "cancelled", null]);
    expect(events([[DOWN, 0], [LOST, 0.1], [PASSED, 0.3]])).toEqual([null, null, null]);
    expect(events([[DOWN, 0], [PASSED, 0.2], [DOWN, 5], [PASSED, 5.1], [PASSED, 5.2], [UP, 6]])).toEqual([null, "down", "cancelled", null, "down", "up"]);
  });
  it("the next hold after a cancelled one counts", () => {
    expect(events([[DOWN, 0], [PASSED, 0.2], [OTHER, 0.5], [UP, 1], [DOWN, 2], [PASSED, 2.2], [UP, 3]]))
      .toEqual([null, "down", "cancelled", null, null, "down", "up"]);
  });
});

const input = (type: "keyDown" | "keyUp", code: string, more: Partial<WindowKeyInput> = {}): WindowKeyInput =>
  ({ type, code, isAutoRepeat: false, shift: false, control: false, meta: false, ...more });

describe("which key it is, in Crucible's own windows", () => {
  it("only right ⌥ alone is the talk key", () => {
    expect(new WindowKeys().change(input("keyDown", "AltRight"))).toEqual(DOWN);
    expect(new WindowKeys().change(input("keyUp", "AltRight"))).toEqual(UP);
    for (const other of [{ shift: true }, { control: true }, { meta: true }])
      expect(new WindowKeys().change(input("keyDown", "AltRight", other))).toEqual({ ...DOWN, isAlone: false });
  });
  it("left ⌥ is not, and isn't alone with it", () => {
    const keys = new WindowKeys();
    expect(keys.change(input("keyDown", "AltLeft"))).toEqual(OTHER);
    expect(keys.change(input("keyDown", "AltRight"))).toEqual({ ...DOWN, isAlone: false });
    expect(keys.change(input("keyUp", "AltLeft"))).toEqual(OTHER);
    expect(keys.change(input("keyDown", "AltRight"))).toEqual(DOWN);
    keys.change(input("keyDown", "AltLeft")); keys.forget(); // its key-up went to another app
    expect(keys.change(input("keyDown", "AltRight"))).toEqual(DOWN);
  });
  it("a letter counts when pressed and while it repeats, not when it is let go", () => {
    const keys = new WindowKeys();
    expect(keys.change(input("keyDown", "KeyE"))).toEqual(OTHER);
    expect(keys.change(input("keyDown", "KeyE", { isAutoRepeat: true }))).toEqual(OTHER);
    expect(keys.change(input("keyUp", "KeyE"))).toBeNull();
    expect(keys.change(input("keyUp", "ShiftLeft"))).toEqual(OTHER);
    expect(keys.change(input("keyDown", "AltRight", { isAutoRepeat: true }))).toBeNull();
  });
});

describe("the talk key in the app", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(1_000_000); });
  afterEach(() => { vi.useRealTimers(); });

  const fixture = () => {
    const phases: TalkPhase[] = [], asked: boolean[] = [], logged: string[] = [];
    const state = { answer: async (): Promise<void> => {} };
    const key = new TalkKey({ watch: on => { asked.push(on); return state.answer(); }, post: phase => { phases.push(phase); }, log: text => { logged.push(text); } });
    const press = () => { key.windowInput(input("keyDown", "AltRight")); };
    const release = () => { key.windowInput(input("keyUp", "AltRight")); };
    return { key, phases, asked, logged, state, press, release, pass: (ms: number) => vi.advanceTimersByTimeAsync(ms) };
  };

  it("asks the helper once, and to stop when it is no longer wanted", async () => {
    const h = fixture();
    for (let count = 0; count < 3; count++) { h.key.follow(true); await h.pass(0); }
    expect(h.asked).toEqual([true]);
    h.key.follow(false); h.key.follow(false); await h.pass(0); expect(h.asked).toEqual([true, false]);
  });

  it("never wanted, the helper is never asked, and nothing it or a window says counts", async () => {
    const h = fixture(); h.key.follow(false);
    h.key.helperEvent("talk_down"); h.press(); await h.pass(1_000); h.release();
    expect(h.asked).toEqual([]); expect(h.phases).toEqual([]);
  });

  it("asks for the key again after the helper restarts", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.key.helperEvent("talk_down"); h.key.helperEvent("stopped");
    expect(h.phases).toEqual(["down", "cancelled"]);
    expect(h.asked).toEqual([true]); // not at once: one that dies on every start would spin
    h.key.follow(true); await h.pass(0); expect(h.asked).toEqual([true, true]);
  });

  it("asks again while the permission is missing, and says why only once", async () => {
    const h = fixture(); h.state.answer = async () => { throw new Error("Crucible needs the Accessibility permission."); };
    for (let count = 0; count < 3; count++) { h.key.follow(true); await h.pass(0); }
    expect(h.asked).toEqual([true, true, true]); expect(h.logged).toHaveLength(1);
    h.state.answer = async () => {}; h.key.follow(true); await h.pass(0); h.key.follow(true); expect(h.asked).toHaveLength(4);
    h.key.follow(false); await h.pass(0); expect(h.asked.at(-1)).toBe(false);
  });

  it("without the helper it works in Crucible's own windows", async () => {
    const h = fixture(); h.state.answer = async () => { throw new Error("No helper."); };
    h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(150); expect(h.phases).toEqual([]);
    await h.pass(100); expect(h.phases).toEqual(["down"]);
    h.release(); expect(h.phases).toEqual(["down", "up"]);
    h.press(); await h.pass(100); h.release(); await h.pass(500); expect(h.phases).toEqual(["down", "up"]);
  });

  it.each([["the helper", 0], ["a window", 40]])("a press both see counts once, whoever is first (%s)", async (_who, helperLateMs) => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(190 + helperLateMs); h.key.helperEvent("talk_down"); await h.pass(1_000);
    expect(h.phases).toEqual(["down"]);
    if (helperLateMs) { h.release(); await h.pass(helperLateMs); h.key.helperEvent("talk_up"); } else { h.key.helperEvent("talk_up"); h.release(); }
    expect(h.phases).toEqual(["down", "up"]);
    await h.pass(1_000); h.press(); await h.pass(300); h.release(); expect(h.phases).toEqual(["down", "up", "down", "up"]);
  });

  it("the other's copy of a hold that has just ended starts none", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(210); h.release(); await h.pass(30);
    h.key.helperEvent("talk_down"); h.key.helperEvent("talk_up");
    expect(h.phases).toEqual(["down", "up"]);
  });

  it("a cancel from either ends it, and the other's up sends nothing", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(250); h.key.helperEvent("talk_down");
    h.key.windowInput(input("keyDown", "KeyE")); h.key.helperEvent("talk_cancelled"); h.release(); h.key.helperEvent("talk_up");
    expect(h.phases).toEqual(["down", "cancelled"]);
  });

  it("letting go of everything cancels a hold: sleep, a locked screen, another user", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(250); h.key.helperEvent("talk_down"); h.key.letGo();
    expect(h.phases).toEqual(["down", "cancelled"]);
    h.release(); h.key.helperEvent("talk_up"); expect(h.phases).toEqual(["down", "cancelled"]);
  });

  it("letting go of everything is passed on while hold is wanted: the button's hold isn't known here", async () => {
    const h = fixture(); h.key.letGo(); expect(h.phases).toEqual([]);
    h.key.follow(true); h.key.letGo(); expect(h.phases).toEqual(["cancelled"]);
    h.key.follow(false); h.key.letGo(); expect(h.phases).toEqual(["cancelled"]);
  });

  it("an on that timed out may still have counted, so the helper is told to stop", async () => {
    const h = fixture(); h.state.answer = async () => { throw new Error("The screen helper did not answer in time."); };
    h.key.follow(true); await h.pass(0); h.state.answer = async () => {}; h.key.follow(false);
    expect(h.asked).toEqual([true, false]);
  });

  it("an off that failed is tried again until it counts, the helper stops, or the key is wanted again", async () => {
    const h = fixture(), refuse = async () => { throw new Error("The screen helper did not answer in time."); };
    h.key.follow(true); await h.pass(0); h.state.answer = refuse; h.key.follow(false); await h.pass(0);
    await h.pass(2_000); expect(h.asked).toEqual([true, false, false]);
    h.state.answer = async () => {}; await h.pass(2_000); await h.pass(10_000); expect(h.asked).toEqual([true, false, false, false]);
    h.key.follow(true); await h.pass(0); h.state.answer = refuse; h.key.follow(false); await h.pass(0); h.asked.length = 0;
    h.key.helperEvent("stopped"); await h.pass(10_000); expect(h.asked).toEqual([]);
    h.state.answer = async () => {}; h.key.follow(true); await h.pass(0); h.state.answer = refuse; h.key.follow(false); await h.pass(0);
    h.state.answer = async () => {}; h.key.follow(true); await h.pass(10_000); expect(h.asked).toEqual([true, false, true]);
  });

  it("the answer to an earlier off doesn't stand for a later on", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    let answerOff = () => {}; h.state.answer = () => new Promise(resolve => { answerOff = resolve; }); h.key.follow(false);
    h.state.answer = async () => {}; h.key.follow(true); answerOff(); await h.pass(0);
    h.key.follow(false); expect(h.asked).toEqual([true, false, true, false]);
  });

  it("no longer wanted, a hold is cancelled at once", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.key.helperEvent("talk_down"); h.key.follow(false); expect(h.phases).toEqual(["down", "cancelled"]);
    h.press(); h.key.follow(true); await h.pass(500); expect(h.phases).toEqual(["down", "cancelled"]); // half a press doesn't count
  });

  it("the window losing the keyboard ends a hold only it knows of", async () => {
    const h = fixture(); h.key.follow(true); await h.pass(0);
    h.press(); await h.pass(250); h.key.windowBlurred(); expect(h.phases).toEqual(["down", "cancelled"]);
    await h.pass(1_000);
    // The helper still sees the key, so talking goes on over the app a task has just opened.
    h.press(); await h.pass(250); h.key.helperEvent("talk_down"); h.key.windowBlurred();
    expect(h.phases).toEqual(["down", "cancelled", "down"]);
    h.key.helperEvent("talk_up"); expect(h.phases.at(-1)).toBe("up");
  });
});
