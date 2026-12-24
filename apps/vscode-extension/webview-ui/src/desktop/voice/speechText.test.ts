import { describe, expect, it } from "vitest";
import { addsWords, spokenMessage } from "./speechText";

describe("addsWords: did the speaker say something new?", () => {
  it.each([
    ["Use SQLite for the tests", "Use SQLite for the tests and Postgres", true],
    ["Use SQLite for the tests", "Use SQLite for the tests. Wait", true],
    ["today won't understand the code", "today I don't understand the code", false],
    ["Use SQLite for the tests", "Use SQLite for the tests.", false],
    ["Use SQLite for the tests", "Use SQLite for the tests (cars honking) [wind blowing]", false],
    ["Use SQLite for the tests", "Use SQLite for the tests um hmm", false],
    ["Use SQLite for the tests", "Use SQLite for the", false],
    ["", "Hello there", true],
  ])("%j then %j → %s", (before, after, expected) => {
    expect(addsWords(before, after)).toBe(expected);
  });
});

describe("spokenMessage", () => {
  const SAID = "I stopped the music. Shall I stop the task?";
  it("drops what repeats Crucible's voice, sounds, and a request to be quiet", () => {
    for (const isStoppable of [false, true])
      expect([SAID, "stop the task", "(coughs)", "Stop talking."].map(words => spokenMessage(words, SAID, isStoppable))).toEqual(["", "", "", ""]);
  });
  it("a bare stop only silences the voice, and is for the work while Crucible works in an app", () => {
    for (const words of ["Stop.", "Wait.", "Hold on."]) { expect(spokenMessage(words, SAID)).toBe(""); expect(spokenMessage(words, SAID, true)).toBe(words); }
    expect(spokenMessage("Stop.")).toBe("Stop.");
  });
});
