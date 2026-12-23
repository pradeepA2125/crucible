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
  const SAID = ["Should I do what the card says?", "The card has only just come up. Should I do what it says?",
    "The card has only just come up. Say it again, or use the card.", "I didn't get that. Say it again, or use the card.",
    "I need your approval. Press “OK”? It's on the card.", "I can't change this step. The card is still open.", "Please use the buttons on the card.", "This might cost money, so it needs your click.",
    "That card has closed.", "Finish typing your change first.", "The message is waiting for you.", "I'll change it."];
  it.each(["Yes.", "No.", "Yes, go ahead.", "No, don't.", "Okay.", "Stop.", "Wait.", "Send it.", "Go on.", "Go ahead.", "Do it.", "Don't send it.", "Leave it."])("keeps %j right after any of them", words => {
    for (const said of SAID) expect(wordsForCard(words, said)).toBe(words);
  });

  it("drops what repeats them, sounds, and a request to be quiet", () => {
    for (const said of SAID) expect(wordsForCard(said, said)).toBe("");
    expect(["(coughs)", "Stop talking.", "the card says"].map(words => wordsForCard(words, SAID[0]))).toEqual(["", "", ""]);
  });

  it("the last word of any of them is no answer", () => {
    for (const said of SAID) expect(said).not.toMatch(/\b(?:yes|no|okay|ok|sure|go|stop|wait|approve|approval)\W*$/i);
  });

  it("keeps a short repeat of an open question, since a yes to it is only asked about", () => {
    const question = "Do you want me to send it?";
    expect(["Send it.", "me to send it"].map(words => wordsForCard(words, question, true))).toEqual(["Send it.", ""]);
    expect(wordsForCard("Send it.", question)).toBe("");
  });
});
