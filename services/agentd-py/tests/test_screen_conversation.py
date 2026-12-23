"""An approval for typing or sending in a chat holds while its history moves, and only for that
chat. The looks have the shape of a real chat app; every name and text in them is invented."""
from __future__ import annotations

import logging
from collections.abc import Sequence

import pytest

from agentd.screen.conversation import conversation_changes, find_field_again
from agentd.screen.prompts import Element, Observation
from tests.test_screen_driving import (
    APPROVE,
    OBSERVE,
    REJECT,
    Look,
    Step,
    _done,
    _key,
    _Mac,
    _Model,
    _press,
    _run,
    _type,
    _User,
)

DRAFT, NEW = "Lunch at one?", "Lunch at noon?"
MESSAGES = tuple(f"Message number {at} about the garden" for at in range(12))
OTHERS = tuple(f"Another chat, line {at}, about boats" for at in range(12))
NAMED, GENERIC = "Message to garden-club", "Message"
TITLE = "garden-club (Channel) - Acme - Chatter"


def _part(id: str, role: str, x: int, y: int, width: int, height: int, *, parent: str,
          label: str | None = None, value: str | None = None) -> dict[str, object]:
    return {"id": id, "role": role, "label": label, "value": value, "enabled": True,
            "secure": False, "clipped": False, "parent": parent,
            "frame": {"x": x, "y": y, "width": width, "height": height}}


def chat(messages: Sequence[str] = MESSAGES[2:10], *, title: str = TITLE, label: str = NAMED,
         header: str = "garden-club", draft: str = DRAFT, focused: str | None = "field",
         beside: str | None = None, chats: Sequence[str] = ("Ana", "Ben", "Cy"),
         history: str = "AXList", recipients: Sequence[str] = (), app: str = "Chatter") -> Look:
    rows = [part for at, message in enumerate(messages) for part in (
        _part(f"r{at}", "AXGroup", 300, 100 + 60 * at, 700, 60, parent="history"),
        _part(f"t{at}", "AXLink", 300, 100 + 60 * at, 60, 20, parent=f"r{at}",
              label="9:07"),
        _part(f"m{at}", "AXStaticText", 300, 120 + 60 * at, 700, 40, parent=f"r{at}",
              value=message))]
    return {
        "app": {"name": app, "pid": 4}, "window": {"title": title}, "truncated": False,
        "focused": focused,
        "elements": [
            _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
            _part("page", "AXWebArea", 0, 0, 1000, 800, parent="w", label=title),
            _part("side", "AXList", 0, 40, 250, 760, parent="page"),
            *(_part(f"c{at}", "AXStaticText", 0, 50 + 30 * at, 250, 30, parent="side", value=name)
              for at, name in enumerate(chats)),
            _part("main", "AXGroup", 280, 0, 720, 800, parent="page"),
            _part("bar", "AXToolbar", 280, 0, 720, 40, parent="main"),
            _part("search", "AXButton", 280, 0, 300, 40, parent="bar", label="Search"),
            _part("head", "AXHeading", 280, 40, 720, 40, parent="main", label=header),
            *([_part("to", "AXList", 280, 80, 720, 20, parent="main")] if recipients else []),
            *(_part(f"to{at}", "AXStaticText", 280 + 90 * at, 80, 80, 20, parent="to", value=name)
              for at, name in enumerate(recipients)),
            _part("history", history, 280, 100, 720, 560, parent="main"),
            *rows,
            _part("box", "AXGroup", 280, 680, 720, 110, parent="main"),
            _part("field", "AXTextArea", 290, 690, 600, 50, parent="box", label=label,
                  value=draft),
            *([_part("beside", "AXStaticText", 290, 745, 300, 20, parent="box", value=beside)]
              if beside else []),
            _part("send", "AXButton", 900, 750, 80, 30, parent="box", label="Send")]}


def _scrolled(by: int = 2) -> Sequence[str]:
    return MESSAGES[2 - by:10 - by]


# A longer title would hide a mistake: this is what an app without names in it shows.
PLAIN = {"title": "Chatter", "label": GENERIC, "header": "Messages"}
SAME = {
    "nothing changed": (chat(), chat()),
    "scrolled": (chat(), chat(_scrolled())),
    "scrolled all the way": (chat(MESSAGES[:4]), chat(MESSAGES[8:])),
    "a new message": (chat(), chat((*MESSAGES[2:10], "See you there"))),
    "a new message pushed one out": (chat(), chat(MESSAGES[3:11])),
    "an unread count": (chat(), chat(title=f"(2) {TITLE}")),
    "another chat has news": (chat(), chat(chats=("Cy", "Ana: hello", "Ben"))),
    "without the cursor": (chat(), chat(_scrolled(), focused=None)),
    "in a scroll area": (chat(history="AXScrollArea"), chat(_scrolled(), history="AXScrollArea")),
    "generic, scrolled": (chat(**PLAIN), chat(_scrolled(), **PLAIN)),
    "generic, a new message": (chat(**PLAIN), chat((*MESSAGES[2:10], "See you there"), **PLAIN)),
    "generic, a new message pushed one out": (chat(**PLAIN), chat(MESSAGES[3:11], **PLAIN)),
    "generic, another chat has news": (
        chat(**PLAIN), chat(chats=("Cy", "Ana: hello", "Ben"), **PLAIN)),
}
BOATS = {"title": "boats (Channel) - Acme - Chatter", "header": "boats"}
OTHER = {
    "another title": ("window title", chat(), chat(OTHERS[:8], title=BOATS["title"])),
    "another title, same history": ("window title", chat(), chat(title=BOATS["title"])),
    "generic title, another header": ("surroundings", chat(title="Chatter", label=GENERIC), chat(
        title="Chatter", label=GENERIC, header="boats")),
    "named, another header": ("surroundings", chat(), chat(header="garden-club thread")),
    "generic title and header, another history": (
        "history", chat(**PLAIN), chat(OTHERS[:8], **PLAIN)),
    "generic, a few short texts in common": (
        "history", chat((*MESSAGES[:7], "OK"), **PLAIN), chat(("OK", *OTHERS[:7]), **PLAIN)),
    "generic, an empty chat": ("history", chat(**PLAIN), chat((), **PLAIN)),
    "generic, scrolled out of sight": (
        "history", chat(MESSAGES[:4], **PLAIN), chat(MESSAGES[8:], **PLAIN)),
    "a generic word in both title and label": (
        "history", chat(title="Messages - Chatter", label="Message in Chatter", header="Messages"),
        chat(OTHERS[:8], title="Messages - Chatter", label="Message in Chatter",
             header="Messages")),
    "a new name beside the field": ("surroundings", chat(), chat(beside="Replying to Ben")),
    "another recipient": ("surroundings", chat(recipients=("Ana",)), chat(recipients=("Ben",))),
    "another app": ("app", chat(), chat(app="Mailer")),
}


def _field(look: Observation) -> Element:
    return next(each for each in look.elements if each.id == "field")


def _failed(before: Look, after: Look) -> tuple[str, ...]:
    first = Observation.model_validate(before)
    return find_field_again(_field(first), first, Observation.model_validate(after)).failed


REPLACE = _type(NEW, "field", replace=True)
SEND, RETURN = _press("send"), _key("return")


@pytest.mark.parametrize("name", SAME)
def test_the_same_conversation(name: str) -> None:
    before, after = SAME[name]
    assert _failed(before, after) == () and _failed(after, before) == ()


@pytest.mark.parametrize("name", OTHER)
def test_another_conversation(name: str) -> None:
    check, before, after = OTHER[name]
    assert check in _failed(before, after) and check in _failed(after, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [REPLACE, SEND], ids=["type", "send"])
@pytest.mark.parametrize("name", SAME)
async def test_an_approval_holds_while_the_history_moves(name: str, step: Step) -> None:
    if name == "without the cursor" and step is SEND:
        pytest.skip("then it isn't known which field is sent, and the card says so")
    before, after = SAME[name]
    mac, user = _Mac(before, after, chat(draft=NEW)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, step, _done("Ready.")), mac, user)
    assert len(user.cards) == 1 and len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [REPLACE, SEND, RETURN], ids=["type", "send", "return"])
@pytest.mark.parametrize("name", OTHER)
async def test_an_approval_is_none_for_another_conversation(name: str, step: Step) -> None:
    if name == "a new name beside the field" and step is RETURN:
        pytest.skip("only a button is compared with what stands beside it")
    _, before, after = OTHER[name]
    mac, user = _Mac(before, after), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, step, _done("Not done.")), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [REPLACE, SEND], ids=["type", "send"])
async def test_a_changed_draft_needs_another_card(step: Step) -> None:
    mac = _Mac(chat(), chat(draft="Lunch at two?"), chat(draft="Lunch at two?"))
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, step, step), mac, user)
    assert [card.content for card in user.cards] == [(DRAFT,), ("Lunch at two?",)]
    assert mac.acts == []


@pytest.mark.asyncio
async def test_two_equal_fields_are_told_apart_as_before() -> None:
    second = _part("field2", "AXTextArea", 290, 745, 600, 30, parent="box", label=NAMED,
                   value=DRAFT)
    before, after = chat(), chat()
    elements = after["elements"]
    assert isinstance(elements, list)
    elements.append(second)
    mac = _Mac(before, after)
    await _run(_Model(OBSERVE, REPLACE, _done("Not done.")), mac, _User(APPROVE, REJECT))
    assert mac.acts == []


@pytest.mark.asyncio
async def test_the_log_names_the_failed_check_and_nothing_read(
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="agentd.screen.driving")
    _, before, after = OTHER["another title"]
    await _run(_Model(OBSERVE, REPLACE, _done("Not done.")), _Mac(before, after), _User(APPROVE))
    (line,) = [each.getMessage() for each in caplog.records if "approved" in each.getMessage()]
    assert line == "[screen] an approved type wasn't carried out: window title"
    assert not any(word in caplog.text for word in ("garden", "boats", "Lunch"))


def test_changes_are_judged_by_the_field_that_was_found() -> None:
    first, second = (Observation.model_validate(chat(draft=text)) for text in (DRAFT, NEW))
    assert conversation_changes(_field(first), first, _field(second), second) == ("text",)
