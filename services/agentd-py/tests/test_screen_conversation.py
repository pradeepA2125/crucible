"""An approval for typing or sending in a chat holds while its history moves, and only for that
chat. The looks have the shape of a real chat app; every name and text in them is invented."""
from __future__ import annotations

import logging
from collections.abc import Sequence

import pytest

from agentd.screen.conversation import DOUBT, conversation_changes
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


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))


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
DM = {"title": "Priya (DM) - Acme - Chatter", "label": "Message to Priya", "header": "Priya"}
CHEN = {"title": "陈丽 - Chatter", "label": "发送给 陈丽", "header": "陈丽"}
CHINESE = ("中午一起吃饭吗", "明天下午见面吧", "带上你的笔记本", "没问题我会准时到",
           "晚上还要去公园散步")
PLAIN = {"title": "Chatter", "label": GENERIC, "header": "Messages"}
SAME = {
    "nothing changed": (chat(), chat()),
    "scrolled": (chat(), chat(_scrolled())),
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


def _with(look: Look, *parts: dict[str, object], after: str = "head", **changes: object) -> Look:
    """More parts after this one, and other attributes for the parts of that id."""
    elements = look["elements"]
    assert isinstance(elements, list)
    changed = [{**each, **changes.get(each["id"], {})} for each in elements]  # type: ignore[dict-item]
    at = next(at for at, each in enumerate(changed) if each["id"] == after) + 1
    return {**look, "elements": [*changed[:at], *parts, *changed[at:]]}


def _beside_head(value: str) -> dict[str, object]:
    return _part("state", "AXStaticText", 290, 80, 200, 18, parent="main", value=value)


def _button(label: str, y: int, parent: str = "main") -> dict[str, object]:
    return _part("extra", "AXButton", 600, y, 120, 30, parent=parent, label=label)


def _text(value: str) -> dict[str, object]:
    return _part("text", "AXStaticText", 290, 770, 300, 20, parent="box", value=value)


SAME |= {
    "named, typing": (chat(**DM), _with(chat(**DM), _text("Priya is typing…"), after="send")),
    "named, presence": (_with(chat(**DM), _beside_head("Active")),
                        _with(chat(**DM), _beside_head("Away"))),
    "named, a new item": (chat(**DM), chat(
        **{**DM, "title": "Priya (DM) - Acme - 1 new item - Chatter"})),
    "more messages in a group that is no list": (
        chat(history="AXGroup"), chat((*MESSAGES[2:10], *OTHERS[:2]), history="AXGroup")),
    "generic, times go on": (chat(("Hi", "2 min ago", *MESSAGES[:7]), **PLAIN),
                             chat(("Hi", "3 min ago", *MESSAGES[:7]), **PLAIN)),
    "generic, it was read": (chat((*MESSAGES[:7], "Delivered"), **PLAIN),
                             chat((*MESSAGES[:7], "Read 9:12 PM"), **PLAIN)),
    "a recording in the history plays": tuple(
        _with(chat(), _part("play", "AXSlider", 300, 120, 200, 20, parent="r0", label="Position",
                            value=value), after="r0") for value in ("3", "9")),
    "generic, unread": (_with(chat(**PLAIN), _beside_head("3 unread")),
                        _with(chat(**PLAIN), _beside_head("4 unread messages"))),
    "an empty chat with a name": (chat((), **DM), chat((), **DM)),
    "Chinese": (chat(CHINESE[:4], **CHEN), chat(CHINESE[1:], **CHEN)),
}
# A Send button is found again by what it belongs to: that is all in its box, or without one the
# history too. Else the approval ends, and the model has to look and ask again.
NOT_FOUND_AGAIN = {"in a box": {"named, typing"}, "without a box": {
    "scrolled", "a new message pushed one out", "generic, scrolled",
    "generic, a new message pushed one out", "named, presence", "generic, times go on",
    "generic, it was read", "generic, unread", "Chinese"}}
# In a group that is no list, messages may come at the end, but none may go.
ONE_WAY = {"more messages in a group that is no list"}


def _only_the_history(title: str, label: str, header: str = "") -> tuple[str, Look, Look]:
    names = {"title": title, "label": label, "header": header}
    return "history", chat(**names), chat(OTHERS[:8], **names)


def _header_outside(name: str, messages: Sequence[str]) -> Look:
    """The name stands beside the big part with the conversation, not in it."""
    look = _with(chat(messages, **{**PLAIN, "header": name}), head={"parent": "page"})
    return look


def _mail(*to: str, when: str = "", role: str = "AXStaticText") -> Look:
    return {"app": {"name": "Mail", "pid": 4}, "window": {"title": "Re: Lunch"},
            "truncated": False, "focused": "field", "elements": [
                _part("w", "AXWindow", 0, 0, 1000, 800, parent=""),
                *(_part(f"to{at}", "AXStaticText", 90 + 100 * at, 30, 90, 20, parent="w",
                        value=name)
                  for at, name in enumerate(to)),
                *([_part("when", role, 500, 30, 300, 20, parent="w", value=when)] if when else []),
                _part("send", "AXButton", 900, 0, 80, 25, parent="w", label="Send"),
                _part("page", "AXScrollArea", 0, 100, 1000, 700, parent="w"),
                _part("field", "AXTextArea", 0, 100, 1000, 690, parent="page",
                      label="Message body", value=DRAFT)]}


def _without_history(**changes: Sequence[str]) -> Look:
    look = chat((), **PLAIN, **changes)
    elements = look["elements"]
    assert isinstance(elements, list)
    return {**look, "elements": [each for each in elements if each["id"] != "history"]}


CUT = {**chat(), "truncated": True}
GREETING = ("Good morning", "How are you?")
WORKSPACE = {**PLAIN, "title": "Acme - Chatter"}  # says no more than which app it is
BOATS = {"title": "boats (Channel) - Acme - Chatter", "header": "boats"}
WORDS_IN_BOTH = {
    "two threads of a channel": (TITLE, "Reply to thread in garden-club", "Thread"),
    "two people of one name": tuple(DM.values()),
    "a common word": ("Acme Team Chat", "Message the team", "Messages"),
    "Korean, a generic word": ("메시지", "메시지"),
    "Hindi, one sign": ("संवाद", "संदेश लिखें"),
    "one letter": ("Today's chats", "What's up?"),
    "a number": ("Window 1", "Message 1 of 2"),
    "Arabic, a name": ("ليلى - Chatter", "رسالة إلى ليلى", "ليلى"),
}
OTHER = {
    "another title": ("window title", chat(), chat(OTHERS[:8], title=BOATS["title"])),
    "another title, same history": ("window title", chat(), chat(title=BOATS["title"])),
    "generic title, another header": ("surroundings", chat(title="Chatter", label=GENERIC), chat(
        title="Chatter", label=GENERIC, header="boats")),
    "named, another header": ("surroundings", chat(), chat(header="garden-club thread")),
    **{f"only the history: {name}": _only_the_history(*names)
       for name, names in WORDS_IN_BOTH.items()},
    "only the history: generic": _only_the_history(*PLAIN.values()),
    "named, one text and the times in common": (
        "history", chat(("Today", *MESSAGES[:6], "Thanks!"), **DM),
        chat(("Thanks!", "Today", *OTHERS[:6]), **DM)),
    "named, scrolled out of sight": ("history", chat(MESSAGES[:4]), chat(MESSAGES[8:])),
    "generic, a few short texts in common": (
        "history", chat((*MESSAGES[:7], "OK"), **PLAIN), chat(("OK", *OTHERS[:7]), **PLAIN)),
    "generic, an empty chat": ("history", chat(**PLAIN), chat((), **PLAIN)),
    "generic, scrolled out of sight": (
        "history", chat(MESSAGES[:4], **PLAIN), chat(MESSAGES[8:], **PLAIN)),
    "a name outside, both empty": (
        "surroundings", _header_outside("Ana", ()), _header_outside("Ben", ())),
    "a name outside, the same greeting": ("surroundings", _header_outside("Ana", MESSAGES[:3]),
                                          _header_outside("Ben", MESSAGES[:3])),
    "the recipient of a mail": ("surroundings", _mail("Ana"), _mail("Ben")),
    "both empty, another chat is selected": (
        "selected chat", _with(chat((), **PLAIN), c0={"selected": True}),
        _with(chat((), **PLAIN), c1={"selected": True})),
    **{f"another chat is selected, {name}": (
        "selected chat", _with(look, c0={"selected": True}), _with(look, c1={"selected": True}))
       for name, look in (("no history", _without_history()),
                          ("a low list", _without_history(recipients=("Dee",))))},
    **{f"a {role} beside the field": (
        "surroundings", *[_with(chat(), _part("state", role, 290, 770, 300, 20, parent="box",
                                              label="Also send to everyone", value=value),
                                after="send") for value in ("0", "1")])
       for role in ("AXSwitch", "AXSlider", "AXCheckBox")},
    # Something changed, and what stayed names no conversation.
    "both empty, more is unread": (
        DOUBT, _with(chat((), **PLAIN), _beside_head("3 unread")),
        _with(chat((), **PLAIN), _beside_head("4 unread"))),
    "both empty, another chat has news": (
        DOUBT, chat((), **PLAIN), chat((), chats=("Cy", "Ana: hello", "Ben"), **PLAIN)),
    "a cut look, another chat has news": (
        DOUBT, CUT, {**CUT, **chat(chats=("Cy", "Ana: hello", "Ben")), "truncated": True}),
    "a look that was cut": (DOUBT, chat(), {**chat(), "truncated": True}),
    "a new name beside the field": ("surroundings", chat(), chat(beside="Replying to Ben")),
    "a button with a name beside the field": (
        "surroundings", chat(**DM), _with(chat(**DM), _button("Replying to Ben", 750, "box"),
                                          after="box")),
    "a generic chat, a button floats over it": (
        "surroundings", chat(**PLAIN),
        _with(chat(**PLAIN), _button("Jump to latest", 600), after="box")),
    "a named chat, a floating button changes": (
        "surroundings", _with(chat(**DM), _button("Jump to latest", 600), after="box"),
        _with(chat(**DM), _button("Reply in thread", 600), after="box")),
    "named, too little of it is still there": ("history", chat(), chat(MESSAGES[8:])),
    # Dates, times and words for a state count wherever they aren't in the history.
    **{f"{name} of an invitation": (
        "surroundings", _mail("Ana", when="Tuesday, December 22, 10:00", role=role),
        _mail("Ana", when="Tuesday, December 29, 10:00", role=role))
       for name, role in (("the date", "AXStaticText"), ("the date in a button", "AXPopUpButton"))},
    "the time of a planned message": (
        "surroundings", chat(beside="Monday 9:00", **DM), chat(beside="Today 9:00", **DM)),
    "a recipient with the name of a state": ("surroundings", _mail("Away"), _mail("Online")),
    "a recipient with the name of a month": ("surroundings", _mail("May 12"), _mail("April 3")),
    "a heading with the name of a state": (
        "surroundings", chat((), **{**DM, "header": "Away"}),
        chat((), **{**DM, "header": "Online"})),
    # What is new is no message.
    "one more recipient in a mail": ("surroundings", _mail("Ana"), _mail("Ana", "Ben")),
    **{f"no list, empty and then full: {name}": (
        "history", chat((), history="AXGroup", **names),
        chat(OTHERS[:8], history="AXGroup", **names))
       for name, names in (("generic", WORKSPACE), ("named", DM))},
    # The name of the workspace and a hint are no names of a conversation.
    "both empty, only the workspace has a name": (
        DOUBT, *[chat((), chats=chats, **WORKSPACE) for chats in (("Ana",), ("Ben",))]),
    "both empty, a hint": (
        DOUBT, *[chat((), chats=chats, beside="Press Return to add a line", **PLAIN)
                 for chats in (("Ana",), ("Ben",))]),
    "both with the same few words": (
        DOUBT, *[chat(("Thanks", "OK"), chats=chats, **WORKSPACE)
                 for chats in (("Ana",), ("Ben",))]),
    "named, the same greeting": ("history", chat((*MESSAGES[:6], *GREETING), **DM),
                                 chat((*GREETING, *OTHERS[:6]), **DM)),
    "generic, three texts in common": (
        "history", chat((*MESSAGES[:3], *GREETING, "See you soon"), **PLAIN),
        chat((*GREETING, "See you soon", *OTHERS[:3]), **PLAIN)),
    "another recipient": ("surroundings", chat(recipients=("Ana",)), chat(recipients=("Ben",))),
    "one more recipient": (
        "surroundings", chat(recipients=("Ana",)), chat(recipients=("Ana", "Ben"))),
    "another app": ("app", chat(), chat(app="Mailer")),
}


def _open_box(look: Look) -> Look:
    """The shape of some apps: the field and its buttons stand beside the history, with no part of
    their own around them."""
    elements = look["elements"]
    assert isinstance(elements, list)
    return {**look, "elements": [
        {**each, "parent": "main"} if each["parent"] == "box" else each
        for each in elements if each["id"] != "box"]}


SHAPES = {"in a box": lambda look: look, "without a box": _open_box}


def _field(look: Observation) -> Element:
    return next(each for each in look.elements if each.id == "field")


def _failed(before: Look, after: Look) -> tuple[str, ...]:
    first, second = Observation.model_validate(before), Observation.model_validate(after)
    return conversation_changes(_field(first), first, _field(second), second, is_typing=True)


def _moved(look: Look) -> Look:
    """The same parts, a little lower."""
    elements = look["elements"]
    assert isinstance(elements, list)
    return {**look, "elements": [
        {**each, "frame": {**each["frame"], "y": each["frame"]["y"] + 3}} for each in elements]}


UNCHANGED = {
    "a chat without a name": chat((), **PLAIN),
    "few words, and only the workspace has a name": chat(("Thanks", "OK"), **WORKSPACE),
    "a cut look": CUT,
    "a cut look without a name": {**chat((), **PLAIN), "truncated": True},
    "a mail": _mail("Ana", when="Tuesday, December 22, 10:00"),
    "a form": _with(_mail(), _part("name", "AXTextField", 90, 60, 300, 20, parent="w",
                                   label="Name", value="Ana"), after="w"),
    "a note": {**_mail(), "app": {"name": "Notes", "pid": 4}, "window": {"title": "Shopping"}},
}

REPLACE = _type(NEW, "field", replace=True)
SEND, RETURN = _press("send"), _key("return")
DELETE = _key("cmd+delete", "destructive")
STEPS = {"type": REPLACE, "send": SEND, "return": RETURN, "delete": DELETE}


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", SAME)
def test_the_same_conversation(name: str, shape: str) -> None:
    before, after = map(SHAPES[shape], SAME[name])
    assert _failed(before, after) == ()
    assert name in ONE_WAY or _failed(after, before) == ()


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", OTHER)
def test_another_conversation(name: str, shape: str) -> None:
    check, *looks = OTHER[name]
    before, after = map(SHAPES[shape], looks)
    assert check in _failed(before, after) and check in _failed(after, before)


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("name", SAME)
async def test_an_approval_holds_while_the_history_moves(
        name: str, kind: str, shape: str) -> None:
    if name == "without the cursor" and kind != "type":
        pytest.skip("then it isn't known which field the step acts on")
    before, after = map(SHAPES[shape], SAME[name])
    mac, user = _Mac(before, after, chat(draft=NEW)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Ready."), _done("Ready.")), mac, user)
    if kind == "send" and name in NOT_FOUND_AGAIN[shape]:
        assert mac.acts == []
        return
    assert len(mac.acts) == 1 and len(user.cards) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("name", OTHER)
async def test_an_approval_is_none_for_another_conversation(
        name: str, kind: str, shape: str) -> None:
    _, *looks = OTHER[name]
    mac, user = _Mac(*map(SHAPES[shape], looks)), _User(APPROVE, REJECT)
    model = _Model(OBSERVE, STEPS[kind], _done("Not done."), _done("Not done."))
    await _run(model, mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "note"), [
    ("type", "This may be another conversation or window now, so nothing was done."),
    ("send", "This may be another conversation or window now, so nothing was sent.")])
async def test_the_card_says_that_the_conversation_changed(kind: str, note: str) -> None:
    _, before, after = OTHER["only the history: two people of one name"]
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind]), _Mac(before, after), user)
    assert [card.note for card in user.cards] == ["", note]


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("name", UNCHANGED)
async def test_an_unchanged_window_is_asked_about_once(name: str, kind: str, shape: str) -> None:
    look = SHAPES[shape](UNCHANGED[name])
    mac, user = _Mac(look, _moved(look)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1 and len(user.cards) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", STEPS)
async def test_a_button_that_comes_when_scrolling_counts_only_when_not_typing(
        kind: str, shape: str) -> None:
    look = SHAPES[shape](_with(chat(_scrolled(), **DM), _button("Jump to latest", 600),
                               after="box"))
    mac, user = _Mac(SHAPES[shape](chat(**DM)), look), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == (1 if kind == "type" else 0)
    # One that goes counts for typing as well.
    mac, user = _Mac(look, SHAPES[shape](chat(**DM))), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Ready."), _done("Ready.")), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
async def test_a_doubt_is_asked_about_once_more_and_then_the_answer_counts() -> None:
    _, before, after = OTHER["a cut look, another chat has news"]
    mac, user = _Mac(before, after), _User(APPROVE, APPROVE)
    await _run(_Model(OBSERVE, REPLACE, _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1 and len(user.cards) == 2
    assert "Please check it once more." in user.cards[1].note
    # Each step asks for itself, and a second one doesn't end the task as a changing window would.
    mac, user = _Mac(before, after, after, before, after), _User(*[APPROVE] * 4)
    outcome = await _run(_Model(OBSERVE, REPLACE, REPLACE, _done("Ready."), _done("Ready.")),
                         mac, user)
    assert len(mac.acts) == 2 and "keeps changing" not in outcome.summary


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("later", [
    chat(header="boats"), chat(_scrolled()), chat((*MESSAGES[2:10], "See you there"))],
    ids=["another header", "scrolled", "a new message"])
async def test_an_approval_after_a_doubt_is_only_for_what_its_card_showed(
        later: Look, kind: str, shape: str) -> None:
    looks = [SHAPES[shape]({**look, "truncated": True}) for look in (
        chat(), chat(chats=("Cy", "Ana: hello", "Ben")), later)]
    mac, user = _Mac(*looks), _User(APPROVE, APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Not done."), _done("Not done.")), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "acts"), [("send", 1), ("return", 1), ("type", 0)])
async def test_how_the_draft_is_doing_counts_only_when_typing(kind: str, acts: int) -> None:
    mac = _Mac(chat(beside="Saving…"), chat(beside="Draft saved"), chat(draft=NEW))
    await _run(_Model(OBSERVE, STEPS[kind], _done("Ready."), _done("Ready.")), mac,
               _User(APPROVE, REJECT))
    assert len(mac.acts) == acts


CHANGED_DRAFT = "Lunch at two?"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["send", "return"])
async def test_an_approval_after_another_change_settles_no_doubt(kind: str) -> None:
    changed = chat(draft=CHANGED_DRAFT)
    mac, user = _Mac(chat(), changed, {**changed, "truncated": True}), _User(
        APPROVE, APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind]), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
async def test_the_card_names_a_changed_message_and_a_doubt() -> None:
    changed = chat((), draft=CHANGED_DRAFT, chats=("Ana: hello",), **PLAIN)
    mac, user = _Mac(chat((), **PLAIN), changed), _User(APPROVE, APPROVE)
    await _run(_Model(OBSERVE, SEND, _done("Sent."), _done("Sent.")), mac, user)
    assert [card.note for card in user.cards] == ["", (
        "The message changed after you approved and I can't tell whether this is still the same "
        "place, so nothing was sent. Please check it once more.")]
    assert len(mac.acts) == 1


@pytest.mark.asyncio
async def test_the_recipient_in_a_field_counts_when_typing() -> None:
    def mail(to: str) -> Look:
        field = _part("to", "AXTextField", 90, 30, 300, 20, parent="w", label="To:", value=to)
        return _with(_mail(), field, after="w")
    mac, user = _Mac(mail("Ana"), mail("Ben")), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, REPLACE), mac, user)
    assert mac.acts == [] and len(user.cards) == 2
    mac, user = _Mac(mail("Ana")), _User(APPROVE)
    await _run(_Model(OBSERVE, REPLACE, _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1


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
    await _run(_Model(OBSERVE, REPLACE, _done("Not done.")), _Mac(before, after),
               _User(APPROVE, REJECT))
    (line,) = [each.getMessage() for each in caplog.records if "approved" in each.getMessage()]
    assert line == ("[screen] an approved type wasn't carried out: "
                    "window title, surroundings, history")
    assert not any(word in caplog.text for word in ("garden", "boats", "Lunch"))
