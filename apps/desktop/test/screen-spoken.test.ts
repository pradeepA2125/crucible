import { describe, expect, it } from "vitest";
import type { CardView } from "../src/screen/control.js";
import { spokenAnswer } from "../src/screen/spoken.js";

const card = (kind: CardView["kind"]): CardView => ({ id: "card-1", kind, title: "", approve: "Go", reject: "Don't",
  app: "Slack", facts: [], content: [], rect: null, note: "" });
const says = (text: string, kind: CardView["kind"] = "send") => spokenAnswer(text, card(kind))?.kind ?? null;

describe("an approval is the whole utterance", () => {
  it.each(["Send it.", "yeah, send it please", "Go for it!", "okay go ahead", "go ahead and send it", "Approve it", "approved",
    "approve", "Hey Crucible, just send that now, thank you.", "Do it, then.", "SEND THIS", "“Send it”",
    "Go ahead. Send it.", "yes, go ahead, send it", "go ahead and approve it", "go ahead, do it"])("%s approves a send", text => {
    expect(says(text)).toBe("approve");
  });
  it.each(["send it but say 3:15", "should I send it", "send it?", "send it？", "send it؟", "go ahead, delete it", "go ahead, send it to Anna", "send", "I'll send it later", "delete it", "send it to Anna",
    "go ahead and", "go ahead and delete it", "send it 2", "send it, you", "no, send it", "not approved", "don't", "send it 明日", ""])("%s is no approval of a send", text => {
    expect(says(text)).toBeNull();
  });
  it.each(["yes", "Okay.", "yeah sure", "Yes, please"])("%s alone is a bare yes", text => { expect(says(text)).toBe("bare_yes"); });
  it.each(["please", "now", "thanks", "hey Crucible", "..."])("%s is not even a yes", text => { expect(says(text)).toBeNull(); });

  it("each kind has its own verb", () => {
    expect(says("send it", "delete")).toBeNull();
    for (const text of ["delete them", "remove it", "go ahead and remove that"]) expect(says(text, "delete")).toBe("approve");
    expect(says("share this", "share")).toBe("approve");
    for (const text of ["send it", "delete it", "share it", "go ahead, send it"]) expect(says(text, "other")).toBeNull();
    expect(says("go ahead and do it", "other")).toBe("approve");
    for (const text of ["replace it", "yes, replace that"]) { expect(says(text, "replace")).toBe("approve"); expect(says(text, "delete")).toBeNull(); }
    expect(says("don't replace it", "replace")).toBe("reject"); expect(says("delete it", "replace")).toBeNull();
    for (const kind of ["delete", "replace", "share", "other"] as const) expect(says("go for it", kind)).toBe("approve");
  });

  it.each(["don't send it", "Do not send that", "no, don’t send it", "please don't do it", "Reject it.", "don't approve this", "don't buy them"])("%s rejects", text => {
    expect(says(text)).toBe("reject");
  });
  it.each(["don't", "do not send it to Anna", "don't send it yet", "no", "reject"])("%s is no rejection", text => { expect(says(text)).toBeNull(); });

  it("gives back what was said, at most 60 characters of it", () => {
    expect(spokenAnswer("  Go for it! ", card("send"))).toEqual({ kind: "approve", phrase: "Go for it!" });
    expect(spokenAnswer(`send it ${"please ".repeat(20)}`, card("send"))).toEqual({ kind: "approve", phrase: `send it ${"please ".repeat(20)}`.slice(0, 60) });
  });
});
