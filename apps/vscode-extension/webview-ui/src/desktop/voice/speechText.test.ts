import { describe, expect, it } from "vitest";
import { addsWords, wordsForCard } from "./speechText";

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

describe("wordsForCard", () => {
  // Every sentence Crucible says around a card.
  const SAID = ["Should I send it?", "Should I go on?", "I didn't get that. Say it again, or use the card.",
    "I can't change this step. Say yes or no.", "Please use the buttons on the card.", "Paying needs a click.",
    "That card is no longer open.", "Finish typing your change first.", "The message is waiting for your yes."];
  it.each(["Yes.", "No.", "Yes, go ahead.", "No, don't.", "Okay.", "Stop.", "Wait."])("keeps %j right after any of them", words => {
    for (const said of SAID) expect(wordsForCard(words, said)).toBe(words);
  });

  it("drops what repeats them, sounds, and a request to be quiet", () => {
    for (const said of SAID) expect(wordsForCard(said, said)).toBe("");
    expect(["(coughs)", "Stop talking.", "send it"].map(words => wordsForCard(words, SAID[0]))).toEqual(["", "", ""]);
  });
});
