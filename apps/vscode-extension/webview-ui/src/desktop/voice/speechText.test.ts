import { describe, expect, it } from "vitest";
import { BARE_YES_TEXT } from "../../../../../desktop/src/screen/spoken";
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
  it.each(["Send it.", "Approve it."])("keeps %j right after the answer to a bare yes", words => {
    expect(spokenMessage(words, BARE_YES_TEXT)).toBe(words);
  });
});
