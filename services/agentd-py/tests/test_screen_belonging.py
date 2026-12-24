"""What a button belongs to, in one table: a layout, a change while the card is open, whether
the approval still counts, and what the card showed. A change to the rule in belonging.py shows
here for every layout at once."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace

import pytest

from agentd.screen.cards import ApprovalCard, build_card
from agentd.screen.driving import Decision
from agentd.screen.prompts import Observation
from agentd.screen.run import ActionRecord
from tests.test_screen_driving import (
    APPROVE,
    DRAFT,
    OBSERVE,
    REJECT,
    Look,
    Step,
    _done,
    _element,
    _key,
    _Mac,
    _Model,
    _press,
    _run,
    _User,
)


@pytest.fixture(autouse=True)
def _only_what_the_button_belongs_to(monkeypatch: pytest.MonkeyPatch) -> None:
    """What else is around the message is for test_screen_conversation.py, and can only add a
    question."""
    monkeypatch.setattr("agentd.screen.driving.conversation_changes", lambda *_, **__: {})
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", ())


CUT = " (shortened: check the rest in the app)"


@dataclass(frozen=True)
class Node:
    role: str
    label: str = ""
    value: str = ""
    children: tuple[Node, ...] = ()
    is_big: bool = False  # covers more than half of the window
    is_focused: bool = False
    is_selected: bool = False
    is_landmark: bool = False  # has a subrole, so it is listed without a name
    is_beside: bool | None = None  # on the line of the leaf before it; None: see `_Builder`
    gap: int | None = None  # above it
    is_dialog: bool = False


def text(value: str, *, is_beside: bool | None = None, gap: int | None = None) -> Node:
    return Node("AXStaticText", value=value, is_beside=is_beside, gap=gap)


def heading(label: str) -> Node:
    return Node("AXHeading", label)


def button(label: str = "Approve") -> Node:
    return Node("AXButton", label)


def note(value: str = DRAFT, label: str = "Message", *, is_focused: bool = True) -> Node:
    return Node("AXTextArea", label, value, is_focused=is_focused)


def group(label: str, *children: Node, is_big: bool = False) -> Node:
    return Node("AXGroup", label, children=children, is_big=is_big)


def main(*children: Node) -> Node:
    return replace(group("", *children, is_big=True), is_landmark=True)


def listing(*children: Node, label: str = "", role: str = "AXList", **over: bool) -> Node:
    return Node(role, label, children=children, **over)


def row(*children: Node, is_selected: bool = False) -> Node:
    return Node("AXRow", children=children, is_selected=is_selected)


def scroll(*children: Node) -> Node:
    return Node("AXScrollArea", children=children)


def entry(detail: str) -> Node:
    return group("", text(detail), button())


Frame = dict[str, object]


def _around(frames: list[Frame]) -> Frame:
    xs, ys, rights, bottoms = zip(*(
        (f["x"], f["y"], f["x"] + f["width"], f["y"] + f["height"]) for f in frames), strict=True)
    return {"x": min(xs), "y": min(ys), "width": max(rights) - min(xs),
            "height": max(bottoms) - min(ys)}


@dataclass
class _Builder:
    """Gives a layout as the helper would: a group without a name is no element, and is told in
    `groups` only when it holds two or more things. Buttons are b1, b2 and so on in reading
    order; everything else is numbered by its role.

    Everything gets a line of its own, but a button stands to the right of a text or button
    before it, and below a button there is more space, as between the entries of a page."""
    elements: list[dict[str, object]] = field(default_factory=list)
    groups: list[dict[str, object]] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    focused: str | None = None
    x: int = 0
    y: int = 60
    last: str = ""  # the role of the leaf before

    def _place(self, node: Node) -> Frame:
        is_button = node.role == "AXButton"
        is_beside = (is_button and self.last in ("AXStaticText", "AXButton")
                     if node.is_beside is None else node.is_beside)
        if is_beside:
            self.x += 110
        else:
            gap = 28 if self.last == "AXButton" else 8
            self.x, self.y = 0, self.y + 16 + (gap if node.gap is None else node.gap)
        self.last = node.role
        return {"x": self.x, "y": self.y, "width": 100, "height": 16}

    def add(self, node: Node, parent: str, group_id: str | None = None) -> Frame:
        if node.role == "AXGroup" and not (node.label or node.value or node.is_landmark):
            return self._add_unnamed(node, parent, group_id)
        kind = "b" if node.role == "AXButton" else node.role
        self.counts[kind] += 1
        name = f"{kind}{self.counts[kind]}"
        more: dict[str, object] = {"group": group_id} if group_id else {}
        if node.is_dialog:
            more["dialog"] = True
        element = _element(name, node.role, node.label or None, node.value or None,
                           parent=parent, selected=node.is_selected,
                           **more)
        self.elements.append(element)
        if node.is_focused:
            self.focused = name
        frames = [self.add(child, name) for child in node.children] or [self._place(node)]
        element["frame"] = BIG if node.is_big else _around(frames)
        return _around(frames)

    def _add_unnamed(self, node: Node, parent: str, group_id: str | None) -> Frame:
        if len(node.children) < 2:
            return _around([self.add(child, parent, group_id) for child in node.children])
        name = f"g{len(self.groups) + 1}"
        told: dict[str, object] = {"id": name, "parent": group_id or parent}
        self.groups.append(told)
        frames = [self.add(child, parent, name) for child in node.children]
        told["frame"] = BIG if node.is_big else _around(frames)
        return _around(frames)


BIG: Frame = {"x": 0, "y": 60, "width": 1000, "height": 700}


def page(*nodes: Node) -> Look:
    builder = _Builder()
    builder.elements.append(_element("e0", "AXWindow", parent=None, frame={
        "x": 0, "y": 0, "width": 1000, "height": 800}))
    builder.elements.append(_element("w", "AXWebArea", "Page", frame={
        "x": 0, "y": 50, "width": 1000, "height": 750}))
    for node in nodes:
        builder.add(node, "w")
    return {"app": {"name": "App"}, "window": {"title": "Page"}, "focused": builder.focused,
            "truncated": False, "elements": builder.elements, "groups": builder.groups}


Nodes = tuple[Node, ...]


@dataclass(frozen=True)
class Case:
    name: str
    before: Nodes
    after: Nodes
    pressed: str | None  # after the change; None when the approval no longer counts
    shown: str | None  # as "Next to it" on the first card
    button: str = "b1"  # the approved one


ANNA, BOB, MALLORY = "Anna: 2 days off", "Bob: 3 days off", "Mallory: admin access"


def people(*names: str, has_group: bool) -> Nodes:
    detail = (entry("3 days off"),) if has_group else (text("3 days off"), button())
    return tuple(part for name in names
                 for part in ((text(name),) if name else ()) + detail)


def flat(*details: str) -> Nodes:
    return tuple(part for detail in details for part in (text(detail), button()))


def two_of(name: str) -> Nodes:
    return group(name, entry("3 days off"), entry("5 days off")),


def two_under(name: str) -> Nodes:
    return group("", text(name), entry("3 days off"), entry("5 days off")),


def two_beside(name: str) -> Nodes:
    return text(name), group("", entry("3 days off"), entry("5 days off"))


def two_flat(name: str) -> Nodes:
    return group("", text(name), *flat("3 days off", "5 days off")),


def rows_under(name: str, *, gap: int) -> Nodes:
    """Two rows that are 28 apart, below a name."""
    return (text(name), text("3 days off", gap=gap), button(), text("5 days off"), button())


def two_flat_in(name: str) -> Nodes:
    return group(name, *flat("3 days off", "5 days off")),


def sections(second: str) -> Nodes:
    return group("", text("Anna"), entry("3 days off"), entry("5 days off"),
                 text(second), entry("1 day off")),


def composer(*beside: str, before: Nodes = ()) -> Nodes:
    return group("", *before, note(), group("", *(text(each) for each in beside),
                                             button("Send"))),


def slack(*messages: str, name: str = "Message to Anna", outer: str = "Chat") -> Nodes:
    return group(outer, listing(*(text(each) for each in messages), label="Messages"),
                 group(name, note(), button("Send")), is_big=True),


def mail(*subjects: str) -> Nodes:
    return (listing(*(row(text(each)) for each in subjects), role="AXTable"),
            group("New message", note("Ann", "To", is_focused=False), note(label="Body"),
                  button("Send")))


def deletable(*subjects: str) -> Nodes:
    return listing(*(row(text(each), button("Delete")) for each in subjects), role="AXTable"),


def form(online: str, label: str) -> Nodes:
    return main(text(online), heading("Contact"), text("Your message"), note(), button(label)),


def grouped_form(online: str, label: str) -> Nodes:
    return main(text(online), group("", text("Your message"), note(), button(label)),
                text(online)),


def said(sender: str, message: str) -> Nodes:
    return Node("AXButton", sender, is_beside=False), text(message)


def shop(online: str, price: str = "$20") -> Nodes:
    return main(text(online), heading("Lamps"), group("", text("Lamp"), text(price),
                                                      button("Buy now")), text(online)),


ONLINE = ("3 online", "4 online")
CLOCK = ("Now 10:01", "Now 10:02")
WEB_BUTTONS = ("Submit", "Comment", "Reply", "Share", "Place order", "Buy now", "Continue")

ROUND_1 = [
    Case("an entry is inserted above", (entry(ANNA), entry(BOB)),
         (entry(MALLORY), entry(ANNA), entry(BOB)), "b2", ANNA),
    Case("an entry is inserted above, no groups", flat(ANNA, BOB), flat(MALLORY, ANNA, BOB),
         "b2", ANNA),
    Case("the entry is replaced", (entry(ANNA),), (entry(MALLORY),), None, ANNA),
    Case("the entry is replaced, no groups", flat(ANNA), flat(MALLORY), None, ANNA),
    Case("only another entry is left", flat(ANNA, BOB), flat(BOB), None, ANNA),
    Case("names stand before the groups", people("Anna", "Bob", has_group=True),
         people("Mallory", "Anna", "Bob", has_group=True), "b2", "3 days off, Anna"),
    Case("names stand before the texts, no groups", people("Anna", "Bob", has_group=False),
         people("Mallory", "Anna", "Bob", has_group=False), "b2", "3 days off, Anna"),
    Case("equal entries without names moved", people("", "", has_group=True),
         people("", "", "", has_group=True), None, "3 days off"),
    Case("equal entries without names, nothing moved", people("", "", has_group=True),
         people("", "", has_group=True), "b2", "3 days off", "b2"),
    Case("equal buttons in one group, news after it",
         (group("", text(ANNA), button(), button()), text("One")),
         (group("", text(ANNA), button(), button()), text("Two")), "b2", ANNA, "b2"),
    Case("the text stands after the button", (button(), text("Anna")),
         (button(), text("Mallory")), None, "Anna"),
    Case("another button stands before it", (text("Anna"), button("Deny"), button()),
         (text("Mallory"), button("Deny"), button()), None, "Anna", "b2"),
]

ROUND_2 = [
    Case("the name is one group further out", (group("Anna", entry("3 days off")),),
         (group("Mallory", entry("3 days off")),), None, "3 days off, Anna"),
    Case("the same, with another person",
         (group("Anna", entry("3 days off")), group("Bob", entry("5 days off"))),
         (group("Mallory", entry("3 days off")), group("Bob", entry("5 days off"))), None,
         "3 days off, Anna"),
    Case("the same, inserted, and the own detail changed",
         (group("Anna", entry("3 days off")),),
         (group("Mallory", entry("3 days off")), group("Anna", entry("2h"))), None,
         "3 days off, Anna"),
    Case("the name above a group is swapped", people("Anna", has_group=True),
         people("Mallory", has_group=True), None, "3 days off, Anna"),
    Case("the name above a text is swapped", people("Anna", has_group=False),
         people("Mallory", has_group=False), None, "3 days off, Anna"),
    Case("a status beside Send", composer("To Anna", "Saving…"),
         composer("To Anna", "Draft saved"), "b1", "To Anna, Saving…"),
    Case("a status with a time", composer("To Anna", "Saving…"),
         composer("To Anna", "Saved 10:01"), "b1", "To Anna, Saving…"),
    Case("the receiver beside a status", composer("To Anna", "Saving…"),
         composer("To everyone", "Saving…"), None, "To Anna, Saving…"),
    Case("a mail is inserted above the one to delete", deletable("Invoice", "Lunch"),
         deletable("News", "Invoice", "Lunch"), "b2", None),
]

ROUND_3 = [
    *(Case(f"an amount beside Send: {before}", composer(before), composer(after), None, before)
      for before, after in (("$50", "$5,000"), ("50", "5,000"), ("Draft: €50", "Draft: €5,000"),
                            ("+49 170 1111", "+49 170 9999"), ("5 m", "50 m"))),
    Case("an amount beside Send money",
         (group("", note(), group("", text("$50"), button("Send money"))),),
         (group("", note(), group("", text("$5,000"), button("Send money"))),), None, "$50"),
    *(Case(f"two requests of one person, {name}", build("Anna"), build("Mallory"), None, shown,
           "b2") for name, build, shown in (
        ("name on the group", two_of, "5 days off, Anna"),
        ("name on the group, no inner groups", two_flat_in, "5 days off, Anna"),
        ("name at the top", two_under, "5 days off, Anna"),
        ("name at the top, no inner groups", lambda name: rows_under(name, gap=28),
         "5 days off, Anna"),
        # It may be a line more of the first one: the card has the note.
        ("name close to the first, no inner groups", two_flat, "5 days off"),
        ("name beside the group", two_beside, "5 days off, Anna"))),
    Case("a second name between the entries", sections("Mallory"), sections("Bob"), None,
         "1 day off, Mallory", "b3"),
    *(Case(f"{label} on a page, {what}", form(before, label), form(after, label), "b1",
           "Your message, Contact")
      for label in WEB_BUTTONS for what, (before, after) in (
          ("a count changes", ONLINE), ("a clock changes", CLOCK))),
    *(Case(f"{label} in a form", grouped_form(ONLINE[0], label), grouped_form(ONLINE[1], label),
           "b1", "Your message") for label in WEB_BUTTONS),
    Case("Buy now without a field, a count changes", shop("3 online"), shop("4 online"), "b1",
         "Lamp, $20, Lamps"),
    Case("Buy now, the price changes", shop("3 online"), shop("3 online", "$2,000"), None,
         "Lamp, $20, Lamps"),
    Case("Slack, a message arrives", slack("Hi"), slack("Hi", "Are you there?"), "b1",
         "Message to Anna"),
    Case("Slack, a count in the outer name", slack("Hi"), slack("Hi", outer="Chat, 1 new"), "b1",
         "Message to Anna"),
    Case("Slack, another receiver", slack("Hi"), slack("Hi", name="Message to everyone"), None,
         "Message to Anna"),
    Case("a chat in a scroll area", (scroll(text("Hi")), note(), button("Send")),
         (scroll(text("Hi"), text("Are you there?")), note(), button("Send")), "b1", None),
    Case("Mail, a mail arrives", mail("Invoice"), mail("News", "Invoice"), "b1", "New message"),
    Case("a big group with the name", (group("Anna", entry("3 days off"), is_big=True),),
         (group("Mallory", entry("3 days off"), is_big=True),), None, "3 days off, Anna"),
    Case("details in a list", (listing(text("Anna"), text("3 days off")), button()),
         (listing(text("Mallory"), text("3 days off")), button()), None, "3 days off, Anna"),
    Case("a list of entries without groups",
         (group("Requests", listing(*flat("Anna", "Bob"))),),
         (group("Requests", listing(*flat("Anna", "Mallory"))),), None, "Bob, Requests",
         "b2"),
]

# The same layout as a row that must drop, with a harmless text in place of the name or amount.
# Nothing in a look tells the two apart, so the approval doesn't count here either.
SAFE_SIDE = [
    Case("a count directly above a group (like a name there)",
         (text("3 online"), group("", text("Lamp"), button("Buy now"))),
         (text("4 online"), group("", text("Lamp"), button("Buy now"))), None, "Lamp, 3 online"),
    Case("a count directly above the field (like an amount there)",
         (main(text("3 online"), note(), button("Submit")),),
         (main(text("4 online"), note(), button("Submit")),), None, "3 online"),
    Case("news directly above a group (like a name there)",
         (text("One"), group("", text(ANNA), button(), button())),
         (text("Two"), group("", text(ANNA), button(), button())), None, f"{ANNA}, One", "b2"),
]


def in_one_group(name: str, *texts: str, label: str = "Send") -> Nodes:
    return group(name, *(text(each) for each in texts), note(), button(label)),


def below_a_list(name: str, *texts: str, label: str = "Send") -> Nodes:
    return (text(name), listing(*(text(each) for each in texts)), note(), button(label))


# On a send with a known message field, texts may be added but not changed or removed (R59).
ADDED = [case for where, layout, shown in (
    ("in one group", in_one_group, "Hi, $50, Anna"),
    ("below a list", below_a_list, "Hi, $50, Anna"))
    for case in (
        Case(f"{where}, a message is added", layout("Anna", "$50", "Hi"),
             layout("Anna", "$50", "Hi", "There?"), "b1", shown),
        Case(f"{where}, one is added above", layout("Anna", "$50", "Hi"),
             layout("Anna", "Older", "$50", "Hi"), "b1", shown),
        Case(f"{where}, the amount changes", layout("Anna", "$50", "Hi"),
             layout("Anna", "$5,000", "Hi"), None, shown),
        Case(f"{where}, the name changes", layout("Anna", "$50", "Hi"),
             layout("Mallory", "$50", "Hi"), None, shown),
        Case(f"{where}, one is added and one changes", layout("Anna", "$50", "Hi"),
             layout("Anna", "$5,000", "Hi", "There?"), None, shown),
        Case(f"{where}, one is added and one is gone", layout("Anna", "$50", "Hi"),
             layout("Anna", "Hi", "There?"), None, shown),
        Case(f"{where}, the order changes", layout("Anna", "$50", "Hi"),
             layout("Anna", "Hi", "$50"), None, shown),
        Case(f"{where}, Submit, a message is added", layout("Anna", "$50", "Hi", label="Submit"),
             layout("Anna", "$50", "Hi", "There?", label="Submit"), None, shown))] + [
    Case("the group's name changes and a message says the old one", in_one_group("Anna", "Hi"),
         in_one_group("Mallory", "Hi", "Anna"), None, "Hi, Anna"),
    Case("the group's name becomes a message in another chat", in_one_group("Anna"),
         in_one_group("Mallory", "Anna"), None, "Anna"),
    Case("a name appears where nothing was", in_one_group(""), in_one_group("Mallory"), None,
         None),
    Case("a message is added beside an open thread",
         (*in_one_group("Anna", "Hi"), group("Thread", text("Lunch?"), button("Send"))),
         (*in_one_group("Anna", "Hi", "There?"), group("Thread", text("Lunch?"), button("Send"))),
         "b1", "Hi, Anna"),
    Case("the chat closes and the other one has all its texts",
         (*in_one_group("", "Hi"), group("", text("Hi"), text("Mallory"), button("Send"))),
         in_one_group("", "Hi", "Mallory"), None, "Hi"),
]


def after(detail: str, *more: str) -> Nodes:
    """A button with its text to the right, and further texts below."""
    return (Node("AXButton", "Remove", is_beside=False, gap=28), text(detail, is_beside=True),
            *(text(each) for each in more))


def stacked(*names: str, label: str = "Remove", inside: int, between: int) -> Nodes:
    """Each button above its name."""
    return tuple(part for name in names for part in (
        Node("AXButton", label, is_beside=False, gap=between), text(name, gap=inside)))


def under(*names: str, inside: int, between: int) -> Nodes:
    """Each button below its name."""
    return tuple(part for name in names for part in (
        text(name, gap=between), Node("AXButton", "Remove", is_beside=False, gap=inside)))


MEMBERS = heading("Members")

ROUND_4 = [
    *(Case(f"a button before its name, {name}", wrap("Anna", "Bob"), wrap("Anna", "Mallory"),
           None, shown, "b2") for name, wrap, shown in (
        ("on its line", lambda *names: (MEMBERS, *(part for each in names
                                                    for part in after(each))), "Bob, Members"),
        ("in a named group", lambda *names: (group("Members", *(
            part for each in names for part in after(each))),), "Bob, Members"),
        ("in a list", lambda *names: (listing(*(
            part for each in names for part in after(each)), label="Members"),), "Bob, Members"),
        ("above it", lambda *names: (MEMBERS, *stacked(*names, inside=4, between=20)),
         "Bob, Members"),
        ("above it, equal gaps", lambda *names: (MEMBERS, *stacked(*names, inside=8, between=8)),
         "Bob, Members"))),
    Case("a button before its name, one comes in above", (MEMBERS, *after("Anna"), *after("Bob")),
         (MEMBERS, *after("Mallory"), *after("Anna"), *after("Bob")), "b3", "Bob, Members", "b2"),
    Case("an amount below the line of the button",
         (MEMBERS, *after("Anna", "$20"), *after("Bob", "$50")),
         (MEMBERS, *after("Anna", "$20"), *after("Bob", "$5,000")), None, "Bob, $50, Members",
         "b2"),
    Case("a name above each button, equal gaps", under("Anna", "Bob", inside=8, between=8),
         under("Anna", "Mallory", inside=8, between=8), None, "Bob", "b2"),
    Case("cards side by side",
         (text("Anna"), button(), text("Bob", is_beside=True), button()),
         (text("Anna"), button(), text("Mallory", is_beside=True), button()), None, "Bob", "b2"),
    Case("a name on the line, before another command",
         (text("Anna"), button("Edit"), text("3 days", is_beside=True), button()),
         (text("Mallory"), button("Edit"), text("3 days", is_beside=True), button()), None,
         "3 days", "b2"),
    Case("a text on the line, after another command",
         (text("$5"), button("Pay"), text("Anna", is_beside=True), button("Info")),
         (text("$5"), button("Pay"), text("Mallory", is_beside=True), button("Info")), None,
         "$5, Anna"),
    Case("the second of two buttons after one text",
         (text("Anna"), button(), button()), (text("Mallory"), button(), button()), None, "Anna",
         "b2"),
    Case("a sheet over a list",
         (*flat(ANNA, BOB), Node("AXSheet", "Sure?", children=(text("Bob"), button()),
                                 is_dialog=True)),
         (*flat(MALLORY, BOB), Node("AXSheet", "Sure?", children=(text("Bob"), button()),
                                    is_dialog=True)), "b3", "Bob, Sure?", "b3"),
    Case("a chat with the senders as buttons, a message is added",
         (*said("Anna", "Hi"), note(), button("Send")),
         (*said("Anna", "Hi"), *said("Bob", "Hello"), note(), button("Send")), "b3", "Hi, Anna",
         "b2"),
    Case("a chat with the senders as buttons, a sender changes",
         (*said("Anna", "Hi"), note(), button("Send")),
         (*said("Mallory", "Hi"), note(), button("Send")), None, "Hi, Anna", "b2"),
    Case("a chat with the senders as buttons, an amount changes",
         (*said("Anna", "$50"), note(), button("Send")),
         (*said("Anna", "$5,000"), note(), button("Send")), None, "$50, Anna", "b2"),
]


def bill(above: str = "$50", beside: str = "Fee $1", below: str = "Total $51",
         name: str = "Pay") -> Nodes:
    return (text(above, gap=30), Node("AXButton", name, is_beside=False, gap=4),
            text(beside, is_beside=True), text(below, gap=4))


def with_total(name: str, total: str) -> Nodes:
    return (text(name, gap=30), button("Pay"), text(total, gap=4))


# A button without an equal shows both sides, up to a heading or another command.
ROUND_4B = [
    *(Case(f"a bill with one button, the amount {where} changes", (*before, *bill()),
           (*before, *bill(**{where: "$5,000"})), None, f"Fee $1, Total $51, $50{more}")
      for before, more in (((), ""), ((heading("Invoice"),), ", Invoice"))
      for where in ("above", "beside", "below")),
    *(Case(f"a bill in a group, the amount {where} changes", (group("", *bill()),),
           (group("", *bill(**{where: "$5,000"})),), None, "$50, Fee $1, Total $51")
      for where in ("above", "beside", "below")),
    *(Case(f"two bills, the amount {where} changes", (*bill("$20", "Fee $2", "Total $22"), *bill()),
           (*bill("$20", "Fee $2", "Total $22"), *bill(**{where: "$5,000"})), None,
           "Fee $1, Total $51, $50", "b2") for where in ("above", "beside", "below")),
    Case("two bills with the name on the line, the total changes",
         (*with_total("Anna", "$20"), *with_total("Bob", "$50")),
         (*with_total("Anna", "$20"), *with_total("Bob", "$5,000")), None, "Bob, $50", "b2"),
    Case("two buttons on lines, an amount below the last",
         (text("Anna"), button("Pay"), text("Bob"), button("Pay"), text("$50")),
         (text("Anna"), button("Pay"), text("Bob"), button("Pay"), text("$5,000")), None,
         "Bob, $50 (below it)", "b2"),
    *(Case(f"two buttons side by side, an amount below, the {which}",
           (text("Anna"), button("Pay"), button("Pay"), text("$50")),
           (text("Anna"), button("Pay"), button("Pay"), text("$5,000")), None,
           "Anna, $50 (below it)", which) for which in ("b1", "b2")),
    Case("a bill, something under the next heading changes",
         (*bill(), heading("Help"), text("3 online")), (*bill(), heading("Help"), text("4 online")),
         "b1", "Fee $1, Total $51, $50"),
    Case("a bill, something after the next command changes",
         (*bill(), button("Help"), text("3 online")), (*bill(), button("Help"), text("4 online")),
         "b1", "Fee $1, Total $51, $50"),
    Case("an amount below two different buttons",
         (text("Bob"), button("Pay"), button("Cancel"), text("$50")),
         (text("Bob"), button("Pay"), button("Cancel"), text("$5,000")), None, "Bob, $50"),
    Case("a button on the line of Send changes",
         (text("Anna"), note(), button("Emoji"), button("Send")),
         (text("Anna"), note(), button("Recording"), button("Send")), None, "Anna", "b2"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [*ROUND_1, *ROUND_2, *ROUND_3, *SAFE_SIDE, *ADDED,
                                  *ROUND_4, *ROUND_4B],
                         ids=lambda case: case.name)
async def test_an_approval_counts_for_what_the_button_belongs_to(case: Case) -> None:
    before, after = page(*case.before), page(*case.after)
    mac, user = _Mac(before, after, page()), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, _press(case.button), _done("Ready.")), mac, user)
    assert [act["element"] for act in mac.acts] == ([case.pressed] if case.pressed else [])
    assert dict(user.cards[0].facts).get("Next to it") == case.shown
    if case.pressed:
        assert len(user.cards) == 1


def people_below(*names: str, inside: int = 19, between: int = 11) -> Nodes:
    """A list in which each name is closer to the button before it than to its own."""
    return (*(part for name in names for part in (
        text(name, gap=between), Node("AXButton", "Remove", is_beside=False, gap=inside))),
        text("Only admins see this", gap=between))


def rows_of(*names: str) -> Nodes:
    """Each name and each button is a row of its own."""
    return (listing(*(each for name in names for each in (
        row(text(name)), row(button())))),)


BOTH_SIDES = [
    Case("the name is not on the card, and becomes another one",
         people_below("Anna", "Ben", "Cora"), people_below("Anna", "Mallory", "Cora"), None,
         "Cora, Anna", "b2"),
    Case("the name stands above, and one that isn't on the card changes",
         stacked("Anna", "Ben", "Cora", inside=19, between=11),
         stacked("Anna", "Mallory", "Cora", inside=19, between=11), None, "Ben (below it)", "b2"),
    Case("nothing between the buttons beside it changed",
         (*people_below("Anna", "Ben", "Cora"), heading("Help"), text("One")),
         (*people_below("Anna", "Ben", "Cora"), heading("Help"), text("Two")), "b2",
         "Cora, Anna", "b2"),
    Case("an entry comes in farther up", flat(ANNA, BOB, "Cora: 5 days off"),
         flat(MALLORY, ANNA, BOB, "Cora: 5 days off"), "b3", BOB, "b2"),
    Case("the next entry becomes another one", flat(ANNA, BOB, "Cora: 5 days off"),
         flat(ANNA, BOB, MALLORY), None, BOB, "b2"),
    Case("the same, in items of their own", (entry(ANNA), entry(BOB), entry("Cora: 5 days off")),
         (entry(ANNA), entry(BOB), entry(MALLORY)), "b2", BOB, "b2"),
    Case("three entries that say the same, and a fourth comes in", flat(ANNA, ANNA, ANNA),
         flat(ANNA, ANNA, ANNA, ANNA), None, ANNA),
    Case("a message that comes in beside equal Send buttons",
         (text("Hi"), button("Send"), text("Hello"), note(), button("Send")),
         (text("Hi"), button("Send"), text("Hello"), text("New"), note(), button("Send")), "b1",
         "Hello (below it)", "b1"),
    Case("a message beside equal Send buttons becomes another one",
         (text("Hi"), button("Send"), text("Hello"), note(), button("Send")),
         (text("Hi"), button("Send"), text("Bye"), note(), button("Send")), None,
         "Hello (below it)", "b1"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", BOTH_SIDES, ids=lambda case: case.name)
async def test_all_between_the_equal_buttons_on_both_sides_is_compared(case: Case) -> None:
    await test_an_approval_counts_for_what_the_button_belongs_to(case)


@pytest.mark.parametrize("at", [1, 2, 3])
def test_a_name_in_a_row_of_its_own_is_compared(at: int) -> None:
    names = ["Anna", "Ben", "Cora"]
    before = _press_card(page(*rows_of(*names)), f"b{at}")
    names[at - 1] = "Mallory"
    if at > 1:
        assert not before.covers(_press_card(page(*rows_of(*names)), f"b{at}"))
    assert before.covers(_press_card(page(*rows_of("Anna", "Ben", "Cora")), f"b{at}"))


SEVERAL = ("Note", "There are several “Remove” buttons here and I can't tell which one this is.")


def _press_card(look: Look, button_id: str) -> ApprovalCard:
    step = {"type": "press", "element_id": button_id}
    return build_card(step, Observation.model_validate(look), "outward")


@pytest.mark.parametrize(("nodes", "is_unclear"), [
    ((text("Members"), *stacked("Anna", "Bob", inside=8, between=8)), True),
    ((text("Members"), *stacked("Anna", "Bob", inside=4, between=20)), False),
    ((*stacked("Anna", "Bob", inside=8, between=8), text("Only admins see this")), False),
    ((text("Members"), *under("Anna", "Bob", inside=8, between=8), text("Page 1", gap=8)), True),
    ((text("Members"), *under("Anna", "Bob", inside=8, between=8), text("Page 1", gap=28)), False),
    ((text("Anna"), text("$20", gap=40), button("Remove"), text("Bob"), text("$50", gap=40),
      button("Remove")), True),
    ((text("Anna"), button("Remove"), text("Bob", is_beside=True), button("Remove")), False),
    ((group("Team", button("Remove"), button("Remove")),), True),
    ((MEMBERS, *after("Bob"), *after("Bob")), True),
    ((MEMBERS, *after("Anna"), *after("Bob")), False),
    ((text("Bob"), button("Remove")), False)])
def test_the_card_says_when_the_button_could_be_another_ones(
        nodes: Nodes, is_unclear: bool) -> None:
    look = page(*nodes)
    last = [each["id"] for each in look["elements"] if each["role"] == "AXButton"][-1]
    card = _press_card(look, last)
    assert (SEVERAL in card.facts) is is_unclear
    assert "Anna" not in dict(card.facts).get("Next to it", "")


def test_a_name_that_could_be_the_first_ones_alone_gives_the_note() -> None:
    card = _press_card(page(*two_flat("Anna")), "b2")
    assert [value for name, value in card.facts if name == "Note"] == [
        "There are several “Approve” buttons here and I can't tell which one this is."]


def test_a_text_that_could_be_anothers_is_only_shown_below_it() -> None:
    def card(name: str) -> ApprovalCard:
        return _press_card(page(
            text("Members"), *stacked("Anna", name, inside=8, between=8)), "b2")
    assert dict(card("Bob").facts)["Next to it"] == "Bob (below it)"
    assert not card("Bob").covers(card("Mallory")) and card("Bob").covers(card("Bob"))


def test_a_long_text_above_does_not_push_out_the_amount_below() -> None:
    above = [text("x" * 200), text("y" * 200)]
    shown = dict(_press_card(page(*above, button("Pay"), text("$50")), "b1").facts)["Next to it"]
    assert "$50" in shown and shown.endswith(CUT)


def test_a_long_or_missing_name_is_not_repeated_in_the_note() -> None:
    for label in ("", "Remove what Dana wrote this morning"):
        look = page(button(label), button(label))
        notes = [value for name, value in _press_card(look, "b1").facts if name == "Note"]
        assert notes == ["There are several controls like this here and I can't tell which one "
                         "this is."]


@pytest.mark.asyncio
async def test_the_field_last_typed_into_ends_the_search_too() -> None:
    """The cursor went to the button."""
    def look(online: str, value: str) -> Look:
        return page(main(text(online), heading("Contact"), note(value, is_focused=False),
                         button("Submit")))
    typing: Step = {"type": "type", "thought": "t", "element_id": "AXTextArea1", "text": DRAFT,
                    "effect": "write"}
    mac = _Mac(look("3 online", ""), look("3 online", DRAFT), look("4 online", DRAFT), page())
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, typing, _press("b1"), _done("Ready.")), mac, user)
    assert len(mac.acts) == 2 and len(user.cards) == 1


# ------------------------------------------------------------------ a key in a list


def mails(*subjects: str, selected: str | None = "Invoice", label: str = "") -> Nodes:
    return (listing(row(text("Inbox"), is_selected=True), role="AXOutline"), replace(
        listing(*(row(text(each), is_selected=each == selected) for each in subjects),
                role="AXTable", label=label), is_focused=True))


def nameless(size: str) -> Nodes:
    """The selected row says nothing."""
    return replace(listing(row(is_selected=True), row(text(size)), role="AXTable"),
                   is_focused=True),


CANT_SEE = ("Note", "I can't see what is selected.")


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", ["delete", "return"])
@pytest.mark.parametrize(("before", "after", "cards", "acts"), [
    (mails("Invoice", "Lunch"), mails("News", "Invoice", "Lunch"), 1, 1),
    (mails("Invoice", "Lunch"), mails("Invoice", "Lunch", selected="Lunch"), 2, 0),
    (mails("Invoice", "Lunch"), mails("Invoice", "Lunch", label="Mailboxes"), 1, 0),
    (mails("Invoice", selected=None), mails("Invoice", selected=None), 1, 1),
    (mails("Invoice", selected=None), mails("Lunch", selected=None), 2, 0),
    (mails("Invoice"), mails("Invoice", selected=None), 2, 0)])
async def test_a_key_in_a_list_acts_on_what_was_selected(
        keys: str, before: Nodes, after: Nodes, cards: int, acts: int) -> None:
    mac, user = _Mac(page(*before), page(*after), page()), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, _key(keys, "outward"), _done("Ready.")), mac, user)
    assert (len(user.cards), len(mac.acts)) == (cards, acts)
    if keys == "delete" and before[1].children[0].is_selected:
        assert user.cards[0].content == ("Invoice",)  # not what is selected in the other list
    elif before[1].children[0].is_selected:
        assert ("Selected", "Invoice") in user.cards[0].facts
    is_known = before[1].children[0].is_selected
    assert (CANT_SEE in user.cards[0].facts) is not is_known


@pytest.mark.asyncio
async def test_a_selected_row_without_text_is_not_known() -> None:
    mac, user = _Mac(page(*nameless("1 KB")), page(*nameless("2 KB"))), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, _key("delete", "outward")), mac, user)
    assert CANT_SEE in user.cards[0].facts and len(user.cards) == 2 and mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("selected", "content"), [("Invoice", ("Invoice",)), (None, ())])
async def test_the_cursor_on_a_row_means_the_list_around_it(
        selected: str | None, content: tuple[str, ...]) -> None:
    folders, listed = mails("Invoice", "Lunch", selected=selected)
    rows = (replace(listed.children[0], is_focused=True), *listed.children[1:])
    look = page(folders, replace(listed, children=rows, is_focused=False))
    user = _User(REJECT)
    await _run(_Model(OBSERVE, _key("delete", "destructive"), _done("Ready.")), _Mac(look), user)
    assert user.cards[0].content == content  # not "Inbox", selected in the other list
    assert (CANT_SEE in user.cards[0].facts) is (selected is None)


# ------------------------------------------------------------------ a window that keeps changing


@pytest.mark.asyncio
async def test_a_message_that_changes_is_no_window_that_keeps_changing() -> None:
    looks = [page(note(value), button("Send")) for value in ("One", "Two", "Three", "Three")]
    mac, user = _Mac(*looks, page()), _User(APPROVE, APPROVE, APPROVE)
    await _run(_Model(OBSERVE, _press("b1"), _done("Ready.")), mac, user)
    assert [card.content for card in user.cards] == [("One",), ("Two",), ("Three",)]
    assert len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("label", "named"), [
    ("Approve", "“Approve”"), ("Approve what Dana wrote this morning", "a button")])
async def test_a_second_expired_approval_ends_the_run(label: str, named: str) -> None:
    def look(name: str) -> Look:
        return page(group("", text(name), button(label)))
    looks = [look(name) for name in ("One", "Two", "Three", "Four")]
    mac, user = _Mac(*looks), _User(APPROVE, APPROVE)
    outcome = await _run(_Model(OBSERVE, _press("b1"), _press("b1")), mac, user)
    assert mac.acts == [] and outcome.state == "failed"
    assert outcome.summary == (
        f"The window keeps changing, so I stopped before pressing {named}. Nothing was sent.")


@pytest.mark.asyncio
async def test_what_was_sent_before_that_is_not_denied() -> None:
    def look(name: str) -> Look:
        return page(group("", text(name), button()), button("OK"))
    looks = [look(name) for name in ("One", "One", "Two", "Three", "Four")]
    records: list[ActionRecord] = []
    model = _Model(OBSERVE, _press("b2"), _press("b1"), _press("b1"))
    outcome = await _run(model, _Mac(*looks), _User(APPROVE, APPROVE, APPROVE), records=records)
    assert outcome.summary == (
        "The window keeps changing, so I stopped before pressing “Approve”. Nothing more was "
        "sent. Before that, with your approval I pressed “OK” in App.")


@pytest.mark.asyncio
async def test_a_control_that_is_gone_is_no_window_that_keeps_changing() -> None:
    there, gone = page(group("", text("Anna"), button())), page()
    mac, user = _Mac(there, gone, there, gone), _User(APPROVE, Decision("approve"))
    outcome = await _run(
        _Model(OBSERVE, _press("b1"), OBSERVE, _press("b1"), _done("Ready.")), mac, user)
    assert outcome.state == "done" and len(user.cards) == 2
