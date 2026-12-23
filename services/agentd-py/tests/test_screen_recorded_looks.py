"""What a button belongs to in looks recorded from the real helper: small test pages in Electron
and a small AppKit window, with made-up names. Each page was recorded as it is (`plain`), with
Mallory in place of someone (`swapped`), with something of Mallory's or a text more (`inserted`),
in another order (`moved`), and with only the number of people online changed (`unrelated`).
The bills were recorded with one text around the last button changed instead.

What pages and apps leave out of a look is not guessed here: Chrome tells nothing of a plain
`<div>`, and AppKit nothing of a stack view."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from agentd.screen.cards import ApprovalCard, build_card
from agentd.screen.driving import find_again
from agentd.screen.prompts import Element, Observation
from agentd.screen.run import ScreenRun

LOOKS = Path(__file__).parent / "fixtures" / "screen_looks"
CHANGES = ("swapped", "inserted", "moved", "unrelated")
# The bills have a text above, beside and below [Pay]; in each of these one of them is changed.
BILL_CHANGES = ("above", "beside", "below", "unrelated")
SEND_FIELDS = {"chat": "AXTextArea|Message", "comment_form": "AXTextArea|Comment"}


@dataclass(frozen=True)
class Shown:
    """One button of a page, by its name and its place among those of that name."""
    page: str
    button: str
    at: int
    next_to: str  # with the row's text first, where the card has one
    counts_after: tuple[str, ...]  # the changes that leave the approval valid


ALL = CHANGES
NOT_SWAPPED = ("inserted", "moved", "unrelated")
# In pages that tell of no rows, all up to the buttons before and after counts too. So an approval
# there ends when the entry next to it becomes another one, as it does when the order changes.
NOT_MOVED = ("swapped", "inserted", "unrelated")
NEITHER = ("inserted", "unrelated")
NOT_BESIDE = ("swapped", "unrelated")  # something came in right beside it
SURE = "This can't be undone., Remove Ben Holt from the team?"

# What each row or card says, the text on the line of the button first.
ROWS = {
    "rows_2_top": ("Anna Berg, Taxi, Monday", "Ben Holt, Laptop, Tuesday",
                   "Cora Lind, Hotel, Sunday"),
    "rows_2_middle": ("Taxi, Monday, Anna Berg", "Laptop, Tuesday, Ben Holt",
                      "Hotel, Sunday, Cora Lind"),
    "rows_3_top": ("Anna Berg, $40, Taxi, Monday", "Ben Holt, $1,200, Laptop, Tuesday",
                   "Cora Lind, $310, Hotel, Sunday"),
    "rows_3_middle": ("Taxi, Monday, $40, Anna Berg", "Laptop, Tuesday, $1,200, Ben Holt",
                      "Hotel, Sunday, $310, Cora Lind"),
    "rows_4_top": ("Anna Berg, Sent Friday, $40, Taxi, Monday",
                   "Ben Holt, Sent Monday, $1,200, Laptop, Tuesday",
                   "Cora Lind, Sent Tuesday, $310, Hotel, Sunday"),
    "rows_4_middle": ("$40, Taxi, Monday, Sent Friday, Anna Berg",
                      "$1,200, Laptop, Tuesday, Sent Monday, Ben Holt",
                      "$310, Hotel, Sunday, Sent Tuesday, Cora Lind"),
}
SHOWN = [
    *(Shown(page, "Approve", at, f"{said}, Requests", NOT_MOVED if at == 2 else NEITHER)
      for page, rows in ROWS.items() for at, said in enumerate(rows)),
    *(Shown("grid", "Remove", at, f"{name}, People", counts)
      for at, (name, counts) in enumerate((
          ("Anna Berg", NEITHER), ("Ben Holt", NEITHER), ("Cora Lind", NOT_MOVED),
          ("Dan Moss", ALL)))),
    *(Shown("products", "Buy", at, f"{said}, Shop", counts)
      for at, (said, counts) in enumerate((
          ("$20, In stock, Lamp", ("unrelated",)), ("$50, Two left, Chair", NEITHER),
          ("$90, Sent by post, Table", NEITHER)))),
    Shown("members_divs", "Remove", 0, "Anna Berg, anna@example.test, Members", NOT_BESIDE),
    Shown("members_divs", "Remove", 1, "Ben Holt, ben@example.test, Members", NEITHER),
    Shown("members_divs", "Remove", 2, "Cora Lind, cora@example.test, Members", NEITHER),
    # A plain text above the list can be the name of a section, so its number counts.
    *(Shown("native_members", "Remove", at, f"{name}, Members, 3 people online", counts)
      for at, (name, counts) in enumerate((
          ("Anna Berg", ("swapped",)), ("Ben Holt", ("inserted",)),
          ("Cora Lind", ("inserted",))))),
    # So does one below the list, for the last entry.
    Shown("members_flat", "Remove", 0, "Anna Berg, Members, 3 people online", ("swapped",)),
    Shown("members_flat", "Remove", 1, "Ben Holt, Members, 3 people online", ("inserted",)),
    Shown("members_flat", "Remove", 2, "Cora Lind, Only admins see this list. (below it), "
          "Members, 3 people online", ("inserted",)),
    Shown("members_list", "Remove", 0, "Anna Berg, Members", ALL),
    Shown("members_list", "Remove", 1, "Ben Holt, Members", NOT_SWAPPED),
    Shown("native_table", "Remove", 0, "Anna Berg, Members", ALL),
    Shown("native_table", "Remove", 1, "Ben Holt, Members", NOT_SWAPPED),
    Shown("native_table", "Remove", 2, "Cora Lind, Members", ALL),
    # The heading is above the first request only, so one that comes in above it counts.
    *(Shown("requests_nested", name, at, shown, counts) for name in ("Deny", "Approve")
      for at, (shown, counts) in enumerate((
          ("3 days off, Anna Berg, Requests", NEITHER),
          ("Sent on Monday, Laptop, $1,200, Team West, Ben Holt, Requests", NEITHER),
          ("5 days off, Cora Lind, Requests", NOT_MOVED)))),
    Shown("one_person_twice", "Approve", 0, "May, 3 days off, Anna Berg, Requests", NEITHER),
    Shown("one_person_twice", "Approve", 1, "June, Laptop, $1,200, Anna Berg, Requests",
          NEITHER),
    Shown("payment", "Pay", 0, "$20.00, To Anna Berg, Payments", NEITHER),
    Shown("payment", "Pay", 1, "$50.00, To Ben Holt, Payments", NEITHER),
    Shown("pay_alone", "Pay", 0, "Fee $1, Total $51, To Ben Holt, $50, Invoice", ("unrelated",)),
    Shown("pay_twice", "Pay", 0, "Fee $2, Total $22, To Anna Berg, $20, Invoices",
          ("beside", "below", "unrelated")),
    Shown("pay_twice", "Pay", 1, "Fee $1, Total $51, To Ben Holt, $50, Invoices", ("unrelated",)),
    Shown("pay_under", "Pay", 0, "To Anna Berg, Total $22, Invoices",
          ("beside", "below", "unrelated")),
    Shown("pay_under", "Pay", 1, "To Ben Holt, Total $51, Invoices", ("beside", "unrelated")),
    Shown("chat", "Send", 0, "The transfer is $50, Hi there, Trip, Ben Holt, Anna Berg",
          ("inserted", "unrelated")),
    Shown("chat", "Emoji", 0, "The transfer is $50", ("unrelated",)),
    Shown("comment_form", "Post comment", 0, "Leave a comment",
          ("swapped", "inserted", "unrelated")),
    Shown("dialog", "Remove", 0, "Anna Berg, Members", NOT_BESIDE),
    Shown("dialog", "Remove", 1, "Ben Holt, Members", NEITHER),
    Shown("dialog", "Remove", 2, "Cora Lind, Members", NEITHER),
    Shown("dialog", "Remove", 3, f"{SURE}, Please confirm", NOT_SWAPPED),
    Shown("dialog", "Cancel", 0, f"{SURE}, Please confirm", NOT_SWAPPED),
    Shown("native_sheet", "Remove", 0, SURE, NOT_SWAPPED),
    Shown("native_sheet", "Cancel", 0, SURE, NOT_SWAPPED),
]


def _looks(page: str) -> dict[str, Observation]:
    recorded = json.loads((LOOKS / f"{page}.json").read_text())
    return {name: Observation.model_validate(look) for name, look in recorded.items()}


def _buttons(look: Observation, name: str) -> list[Element]:
    return [each for each in look.elements if each.role == "AXButton" and each.label == name]


def _card(page: str, look: Observation, button: Element) -> ApprovalCard:
    return build_card({"type": "press", "element_id": button.id}, look, "outward",
                      last_typed=SEND_FIELDS.get(page))


def _said(card: ApprovalCard) -> str:
    facts = dict(card.facts)
    return ", ".join(facts[name] for name in ("Row", "Next to it") if name in facts)


@pytest.mark.parametrize("shown", SHOWN, ids=lambda each: f"{each.page} {each.button} {each.at}")
def test_a_recorded_button(shown: Shown) -> None:
    looks = _looks(shown.page)
    button = _buttons(looks["plain"], shown.button)[shown.at]
    card = _card(shown.page, looks["plain"], button)
    assert _said(card) == shown.next_to
    assert "Note" not in dict(card.facts)

    run = ScreenRun("", "", "drive", lambda _: None, system_prompt="")
    run.last_typed = SEND_FIELDS.get(shown.page)
    valid = []
    for change in BILL_CHANGES if "below" in looks else CHANGES:
        found = find_again(run, button, looks["plain"], looks[change])
        if found is None:
            continue
        later = _card(shown.page, looks[change], found)
        assert card.covers(later)  # the card and the search agree
        assert _said(card).split(", ")[0] in _said(later)
        valid.append(change)
    assert tuple(valid) == shown.counts_after


def test_every_named_button_is_in_the_table() -> None:
    recorded = {
        (path.stem, str(button.label), at) for path in LOOKS.glob("*.json")
        for look in [_looks(path.stem)["plain"]]
        for name in {each.label for each in look.elements if each.role == "AXButton" and each.label}
        for at, button in enumerate(_buttons(look, name))}
    senders = {("chat", "Anna Berg", 0), ("chat", "Ben Holt", 0)}  # they do nothing
    assert recorded - senders == {(each.page, each.button, each.at) for each in SHOWN}
