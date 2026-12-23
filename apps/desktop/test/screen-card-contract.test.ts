import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { cardView } from "../src/screen/views.js";

/** Written and checked by services/agentd-py/tests/test_screen_card_contract.py: what Python really sends. */
const cards = JSON.parse(readFileSync(new URL("./fixtures/approval-cards.json", import.meta.url), "utf8")) as Array<Record<string, unknown>>;

describe("the backend's approval cards", () => {
  it("are of every kind there is", () => {
    expect(cards.map(card => card.kind).sort()).toEqual([...cardView.shape.kind.options].sort());
  });

  // Equal, so nothing was filled in for a field the backend no longer sends.
  it.each(cards)("fit the strict schema: $kind", card => { expect(cardView.parse(card)).toEqual(card); });

  it("say themselves whether they need a click", () => {
    expect(cards.filter(card => card.needs_click).map(card => card.kind)).toEqual(["buy"]);
  });
});
