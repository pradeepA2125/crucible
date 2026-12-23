import { describe, expect, it } from "vitest";
import { INITIAL_VOICE_STATE } from "../desktop/voice/voiceSession";
import { overlayQuiet, splitSentences, stageLines, stagePhase, typedAcknowledgement } from "./stageText";

describe("stagePhase", () => {
  it("listens when idle or capturing, once voice is on", () => {
    expect(stagePhase(INITIAL_VOICE_STATE, false, "on")).toBe("Listening");
    expect(stagePhase({ ...INITIAL_VOICE_STATE, capturing: true }, false, "on")).toBe("Listening");
  });
  it("never says Listening before voice is ready, or without voice", () => {
    // Found live 2026-11-16: the pill said Listening ~2.5 s before the session could hear.
    expect(stagePhase(INITIAL_VOICE_STATE, false, "starting")).toBe("Starting");
    expect(stagePhase(INITIAL_VOICE_STATE, false, "off")).toBe("Not listening");
  });
  it("asks for the key while it has to be held, and listens while it is, over everything else", () => {
    expect(stagePhase(INITIAL_VOICE_STATE, false, "hold")).toBe("Hold ⌥ to talk");
    expect(stagePhase(INITIAL_VOICE_STATE, true, "hold")).toBe("Thinking");
    expect(stagePhase({ ...INITIAL_VOICE_STATE, holding: true, speaking: true, pending: 1 }, true, "hold")).toBe("Listening");
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, holding: true }, false)).toBe(false);
  });

  it("says Muted while the microphone is closed, but still thinks and speaks", () => {
    expect(stagePhase(INITIAL_VOICE_STATE, false, "muted")).toBe("Muted");
    expect(stagePhase(INITIAL_VOICE_STATE, true, "muted")).toBe("Thinking");
    expect(stagePhase({ ...INITIAL_VOICE_STATE, speaking: true }, false, "muted")).toBe("Speaking");
  });
  it("thinks while deciding or while work is pending", () => {
    expect(stagePhase({ ...INITIAL_VOICE_STATE, deciding: true }, false, "on")).toBe("Thinking");
    expect(stagePhase({ ...INITIAL_VOICE_STATE, pending: 1 }, false, "on")).toBe("Thinking");
  });
  it("thinks while a typed request waits for its reply, voice or not", () => {
    expect(stagePhase(INITIAL_VOICE_STATE, true, "on")).toBe("Thinking");
    expect(stagePhase(INITIAL_VOICE_STATE, true, "off")).toBe("Thinking");
    expect(stagePhase(INITIAL_VOICE_STATE, true, "starting")).toBe("Thinking");
  });
  it("speaking wins", () => {
    expect(stagePhase({ ...INITIAL_VOICE_STATE, speaking: true, pending: 2, deciding: true }, true, "on")).toBe("Speaking");
  });
});

describe("splitSentences", () => {
  it("splits at sentence ends", () => {
    expect(splitSentences("Done. Next one? Yes!")).toEqual(["Done.", "Next one?", "Yes!"]);
  });
  it("keeps trailing text without a stop", () => {
    expect(splitSentences("Sent. I'll tell you when")).toEqual(["Sent.", "I'll tell you when"]);
  });
  it("returns nothing for blank text", () => { expect(splitSentences("  ")).toEqual([]); });
});

describe("stageLines", () => {
  it("shows what is being heard as your line, over what was said last", () => {
    expect(stageLines([{ speaker: "crucible", text: "Sent." }], "tell crucible to")).toEqual(
      { speaker: "you", line: "tell crucible to", previous: { speaker: "crucible", text: "Sent." } });
  });
  it("shows the newest thing said, with the one before it small", () => {
    expect(stageLines([{ speaker: "you", text: "What's going on?" }, { speaker: "crucible", text: "Nothing is running." }], "")).toEqual(
      { speaker: "crucible", line: "Nothing is running.", previous: { speaker: "you", text: "What's going on?" } });
  });
  it("is empty before anything is said", () => {
    expect(stageLines([], "")).toEqual({ speaker: null, line: "", previous: null });
  });
});

describe("overlayQuiet (god mode plan 6)", () => {
  it("is quiet when nothing is heard, decided or typed", () => {
    expect(overlayQuiet(INITIAL_VOICE_STATE, false)).toBe(true);
  });
  it("is not quiet while the user speaks or their words are being answered", () => {
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, capturing: true }, false)).toBe(false);
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, partial: "and then" }, false)).toBe(false);
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, deciding: true }, false)).toBe(false);
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, pending: 1 }, false)).toBe(false);
  });
  it("is not quiet while Crucible's reply is still playing (synthesis ends before playback)", () => {
    expect(overlayQuiet({ ...INITIAL_VOICE_STATE, speaking: true }, false)).toBe(false);
  });
  it("is not quiet while a typed request waits", () => {
    expect(overlayQuiet(INITIAL_VOICE_STATE, true)).toBe(false);
  });
});

describe("typedAcknowledgement", () => {
  it("acknowledges a typed request until the answer", () => {
    expect(typedAcknowledgement(true, { speaker: "you" })).toBe(true);
    expect(typedAcknowledgement(false, { speaker: "you" })).toBe(false);
    expect(typedAcknowledgement(true, { speaker: "crucible" })).toBe(false);
    expect(typedAcknowledgement(true, undefined)).toBe(false);
  });
});
