import { describe, expect, it, vi } from "vitest";
import { VoiceOwnership } from "../src/voice/owner.js";

describe("VoiceOwnership", () => {
  it("a view change ends a conversation's session", () => {
    const owner = new VoiceOwnership(), end = vi.fn();
    owner.claim("view", 1);
    owner.endView("The conversation changed.", end);
    expect(end).toHaveBeenCalledWith("The conversation changed.");
  });

  it("a view change leaves god mode's session running", () => {
    const owner = new VoiceOwnership(), end = vi.fn();
    owner.claim("godMode", 7);
    owner.endView("The project view changed.", end);
    expect(end).not.toHaveBeenCalled();
    expect(owner.owner()).toEqual({ scope: "godMode", contentsId: 7 });
  });

  it("refuses a conversation's voice while god mode listens", () => {
    const owner = new VoiceOwnership();
    owner.claim("godMode", 7);
    expect(() => owner.claim("view", 1)).toThrow("God mode is listening. Leave God mode to use voice here.");
    expect(owner.owner()).toEqual({ scope: "godMode", contentsId: 7 });
  });

  it("refuses a second session of any kind", () => {
    const owner = new VoiceOwnership();
    owner.claim("view", 1);
    expect(() => owner.claim("godMode", 7)).toThrow("A voice session is already open.");
    expect(() => owner.claim("view", 2)).toThrow("A voice session is already open.");
  });

  it("release frees it for the next session", () => {
    const owner = new VoiceOwnership();
    owner.claim("godMode", 7);
    owner.release();
    expect(owner.owner()).toBeUndefined();
    owner.claim("view", 1);
    expect(owner.owner()).toEqual({ scope: "view", contentsId: 1 });
  });

  it("with no session a view change still tells the host to stop whatever is starting", () => {
    const end = vi.fn();
    new VoiceOwnership().endView("The conversation view closed.", end);
    expect(end).toHaveBeenCalledOnce();
  });

  it("whenFree resolves when the session is released, and at once when none is owned", async () => {
    const owner = new VoiceOwnership();
    await owner.whenFree(10);
    owner.claim("view", 1);
    let freed = false;
    const waiting = owner.whenFree(10_000).then(() => { freed = true; });
    await Promise.resolve();
    expect(freed).toBe(false);
    owner.release();
    await waiting;
    expect(freed).toBe(true);
    owner.claim("godMode", 7);
    expect(owner.owner()).toEqual({ scope: "godMode", contentsId: 7 });
  });

  it("whenFree gives up after its time so the caller gets the usual refusal", async () => {
    vi.useFakeTimers();
    try {
      const owner = new VoiceOwnership();
      owner.claim("view", 1);
      const waiting = owner.whenFree(5000);
      await vi.advanceTimersByTimeAsync(5000);
      await waiting;
      expect(() => owner.claim("godMode", 7)).toThrow("A voice session is already open.");
    } finally { vi.useRealTimers(); }
  });

  it("a document that does not own the session is told whether it ended or belongs elsewhere", () => {
    const owner = new VoiceOwnership();
    expect(owner.refusal()).toBe("This voice session has ended.");
    owner.claim("godMode", 7);
    expect(owner.refusal()).toBe("This voice session belongs to another view.");
  });
});
