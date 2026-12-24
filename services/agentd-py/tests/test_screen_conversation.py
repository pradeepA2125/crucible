"""An approval for typing or sending in a chat holds while its history moves, and only for that
chat. The looks have the shape of a real chat app; every name and text in them is invented."""
from __future__ import annotations

import logging
from collections.abc import Sequence

import pytest

from agentd.screen.cards import beside_send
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
    _result,
    _run,
    _type,
    _User,
)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", ())


@pytest.fixture(autouse=True)
def _who_gets_it_is_not_known(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only then everything around the field counts. When it is known: test_screen_same_message."""
    monkeypatch.setattr("agentd.screen.driving.who_gets_it", lambda _look, _field: frozenset())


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


def _failed(before: Look, after: Look, *, is_typing: bool = True) -> tuple[str, ...]:
    first, second = Observation.model_validate(before), Observation.model_validate(after)
    return tuple(conversation_changes(_field(first), first, _field(second), second,
                                      is_typing=is_typing))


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
                    "window title, surroundings (+1 AXWebArea, -1 AXWebArea), "
                    "history (8 before, 8 after, 0 shared)")
    assert not any(word in caplog.text for word in ("garden", "boats", "Lunch"))


# ------------------------------------------------------------------ sending: one click is enough


def _tool(label: str, *, x: int = 760, y: int = 750, value: str | None = None,
          caption: str | None = None) -> list[dict[str, object]]:
    """A button in the box with the field, with its caption as a text of its own."""
    button = _part("tool", "AXButton", x, y, 60, 30, parent="box", label=label, value=value)
    return [button, *([_part("caption", "AXStaticText", x, y, 60, 30, parent="tool",
                             value=caption)] if caption else [])]


def _with_tool(label: str, look: Look | None = None, **over: object) -> Look:
    return _with(look or chat(**DM), *_tool(label, **over),  # type: ignore[arg-type]
                 after="field")


LOADED = (*MESSAGES[2:5], "Loaded a little later, about the pond", *MESSAGES[5:10])
SENDS = {"send": SEND, "return": RETURN}
DRAFTS = "Manage drafts"
SAME_FOR_SENDING = {
    "the button for drafts": (chat(**DM), _with_tool(DRAFTS)),
    "in capitals": (chat(**DM), _with_tool("MANAGE DRAFTS")),
}
THREAD = {"title": TITLE, "label": NAMED, "header": "garden-club"}  # all like the channel
WIDE = {"history": {"frame": {"x": 500, "y": 100, "width": 400, "height": 560}}}
# Threads that a bot starts with the same texts differ in nothing else.
BOTS = {"title": "alerts (Channel) - Acme - Chatter", "label": "Reply to thread",
        "header": "Thread"}
STANDUP = ("What did you do yesterday?", "What will you do today?", "Is anything blocking you?",
           "Reply in this thread please")
ALERT = ("Deploy of billing failed", "Stage: production checks", "Owner: the billing team",
         "See the runbook for help")
_IMAGE = _part("img", "AXImage", 300, 745, 60, 40, parent="box")
_REPLY = chat(**{**DM, "title": "Re: Lunch - Mail"})
_TO = _with(_REPLY, _part("chip1", "AXButton", 300, 665, 60, 20, parent="box", label="Priya Rao"),
            after="box")
OTHER_FOR_SENDING = {
    **{f"a tool called {name}": ("surroundings", chat(**DM), _with_tool(name)) for name in (
        "Emoji", "Drafts", "Schedule for later", f"{DRAFTS} for Ben", "Manage photo")},
    **{f"a file with a button {name}": (
        "surroundings", _REPLY, _with(_with_tool(name, _REPLY), _IMAGE, after="field"))
       for name in ("Delete image", "Delete attachment", "Open image", "Expand image",
                    "Attachment", "Signature image", "GIF", "Loop component")},
    **{f"a file over the field with a button {name}": (
        "surroundings", _REPLY, _with(_with_tool(name, _REPLY, x=360, y=665), {
            **_IMAGE, "frame": {"x": 300, "y": 665, "width": 60, "height": 20}}, after="box"))
       for name in ("Delete image", "Delete attachment", "Open image")},
    **{f"one more recipient called {name}": ("surroundings", _TO, _with(_TO, _part(
        "chip2", "AXButton", 370, 665, 60, 20, parent="box", label=name), after="chip1"))
       for name in ("Emoji", "Drive", "Compose", "Actions", "List", "Ben Holt")},
    "the button for drafts, with a file": (
        "surroundings", chat(**DM), _with(_with_tool(DRAFTS), _IMAGE, after="field")),
    "the button for drafts, with a text": (
        "surroundings", chat(**DM), _with(_with_tool(DRAFTS), _text("garden.png"), after="send")),
    "the button for drafts, with another button": (
        "surroundings", chat(**DM), _with(_with_tool(DRAFTS), _button("Emoji", 750, "box"),
                                          after="field")),
    "the button for drafts, with a text in it": (
        "surroundings", chat(**DM), _with_tool(DRAFTS, caption=DRAFTS)),
    "the button for drafts, with an image in it": (
        "surroundings", chat(**DM),
        _with(_with_tool(DRAFTS), {**_IMAGE, "parent": "tool"}, after="tool")),
    "the button for drafts, twice": (
        "surroundings", _with_tool(DRAFTS),
        _with(_with_tool(DRAFTS), _button(DRAFTS, 750, "box"), after="field")),
    "the button for drafts, not on the line of Send": (
        "surroundings", chat(**DM), _with_tool(DRAFTS, y=690)),
    "the button for drafts, on": ("surroundings", chat(**DM), _with_tool(DRAFTS, value="1")),
    "the button for drafts, selected": (
        "surroundings", chat(**DM), _with(_with_tool(DRAFTS), tool={"selected": True})),
    "a text called like it": (
        "surroundings", chat(**DM), _with(_with_tool(DRAFTS), tool={
            "role": "AXStaticText", "label": None, "value": DRAFTS})),
    "an entry was loaded": ("history", chat(**DM), chat(LOADED, **DM)),
    "the standup of another day": ("history", chat(STANDUP, **BOTS), chat(
        (*STANDUP[:2], "Priya is on holiday this week", *STANDUP[2:]), **BOTS)),
    "another alert": ("history", chat(ALERT, **BOTS), chat(
        (*ALERT[:2], "Region: Frankfurt am Main", *ALERT[2:]), **BOTS)),
    "another alert with the same reply": (
        "history", chat((*ALERT, "I am on it"), **BOTS),
        chat((*ALERT[:3], "Second failure this week", ALERT[3], "I am on it"), **BOTS)),
    "someone was added in between": (
        "history", chat(MESSAGES[:6], **DM),
        chat((*MESSAGES[:4], "Ben Holt was added to the chat", *MESSAGES[4:6]), **DM)),
    "a person": ("surroundings", chat(**DM), _with_tool("Priya Rao")),
    "a file": ("surroundings", chat(**DM), _with_tool("garden.png")),
    "a tool that is on": ("surroundings", chat(**DM), _with_tool("Bold", value="1")),
    "a tool with something else in it": (
        "surroundings", chat(**DM), _with_tool("Mention", caption="Ben Holt")),
    "a name like a tool's, over the history": (
        "surroundings", chat(**DM),
        _with(chat(**DM), _button("Workflows", 60), after="head")),
    "Send itself": ("surroundings", chat(**DM), _with(chat(**DM), send={"label": "Send now"})),
    "a text called like a tool": (
        "surroundings", chat(**DM), _with(chat(**DM), _text("Emoji"), after="send")),
    "a tool in a new row of recipients": (
        "surroundings", chat(**DM), chat(recipients=("Ben",), **DM)),
    "a thread with only messages of its channel": (
        "history", chat(MESSAGES[:9], **THREAD),
        chat((MESSAGES[1], MESSAGES[4], MESSAGES[7]), **THREAD)),
    "a thread with most messages of its channel, in a column of its own": (
        "history", chat(MESSAGES[:5], **THREAD),
        _with(chat((MESSAGES[0], MESSAGES[2], MESSAGES[4]), **THREAD), **WIDE)),
    "a thread with replies of its own": (
        "history", chat(MESSAGES[:6], **THREAD),
        chat((*MESSAGES[2:5], OTHERS[0], OTHERS[1]), **THREAD)),
    "another chat with the same greetings": (
        "history", chat((*MESSAGES[:3], *OTHERS[:3]), **DM),
        chat((*MESSAGES[:3], *OTHERS[6:9]), **DM)),
    "entries in another order": (
        "history", chat(MESSAGES[:6], **DM),
        chat((MESSAGES[1], MESSAGES[0], *MESSAGES[2:6]), **DM)),
    "too few that tell something": (
        "history", chat(("Hi", "OK", *MESSAGES[:2]), **DM),
        chat(("Hi", "Yes", "OK", *MESSAGES[:2]), **DM)),
    "a group that is no list": (
        "history", chat(MESSAGES[:6], history="AXGroup", **DM),
        chat((*MESSAGES[:3], OTHERS[0], *MESSAGES[3:6]), history="AXGroup", **DM)),
}


def _people(*names: str) -> Look:
    """A long list without a time in it can be the people who get the message."""
    look = chat(names, **PLAIN)
    elements = look["elements"]
    assert isinstance(elements, list)
    return {**look, "elements": [each for each in elements if each["label"] != "9:07"]}


OTHER_FOR_SENDING["one more person among those chosen"] = (
    "history", _people("Ana Ruiz", "Cy Park", "Dee Lund", "Eva Moss"),
    _people("Ana Ruiz", "Ben Holt", "Cy Park", "Dee Lund", "Eva Moss"))


@pytest.mark.parametrize("name", OTHER_FOR_SENDING)
def test_sending_allows_nothing_else(name: str) -> None:
    check, before, after = OTHER_FOR_SENDING[name]
    assert check in _failed(before, after, is_typing=False)
    assert check in _failed(after, before, is_typing=False)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("name", OTHER)
def test_another_conversation_is_one_for_sending_too(name: str, shape: str) -> None:
    check, *looks = OTHER[name]
    before, after = map(SHAPES[shape], looks)
    assert check in _failed(before, after, is_typing=False)
    assert check in _failed(after, before, is_typing=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("is_back", [False, True])
@pytest.mark.parametrize("kind", SENDS)
@pytest.mark.parametrize("name", SAME_FOR_SENDING)
async def test_one_click_sends_after_a_harmless_change(
        name: str, kind: str, is_back: bool) -> None:
    looks = SAME_FOR_SENDING[name][::-1] if is_back else SAME_FOR_SENDING[name]
    mac, user = _Mac(*looks, chat(draft="", **DM)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SENDS[kind], _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1 and len(user.cards) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["type", "delete"])
@pytest.mark.parametrize("name", SAME_FOR_SENDING)
async def test_any_other_step_asks_again_after_it(name: str, kind: str) -> None:
    mac, user = _Mac(*SAME_FOR_SENDING[name]), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind]), mac, user)
    assert mac.acts == [] and len(user.cards) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", SENDS)
@pytest.mark.parametrize("name", OTHER_FOR_SENDING)
@pytest.mark.parametrize("is_back", [False, True])
async def test_a_send_asks_again_after_any_other_change(
        name: str, kind: str, is_back: bool) -> None:
    _, *looks = OTHER_FOR_SENDING[name]
    before, after = looks[::-1] if is_back else looks
    mac, user = _Mac(before, after), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SENDS[kind], _done("Not done.")), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
async def test_a_changed_message_or_a_click_only_card_is_not_excused() -> None:
    before, after = SAME_FOR_SENDING["the button for drafts"]
    mac, user = _Mac(before, _with_tool("Manage drafts", chat(draft="Other", **DM))), _User(
        APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND), mac, user)
    assert mac.acts == [] and len(user.cards) == 2
    pay = _part("pay", "AXButton", 600, 750, 90, 30, parent="box", label="Pay now")
    mac, user = _Mac(*(_with(look, pay, after="field") for look in (before, after))), _User(
        APPROVE, REJECT)
    await _run(_Model(OBSERVE, RETURN), mac, user)
    assert user.cards[0].needs_click and mac.acts == []


@pytest.mark.asyncio
async def test_the_log_counts_and_quotes_nothing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="agentd.screen.driving")
    after = _with_tool("Priya Rao", chat((*MESSAGES[2:9], OTHERS[0], OTHERS[1]), **DM))
    odd = _part("odd", "Secret garden", 290, 770, 50, 20, parent="box", value="Hello there")
    after = _with(after, odd, after="send")
    await _run(_Model(OBSERVE, RETURN), _Mac(chat(**DM), after), _User(APPROVE, REJECT))
    (line,) = [each.getMessage() for each in caplog.records if "approved" in each.getMessage()]
    assert line == ("[screen] an approved key wasn't carried out: "
                    "surroundings (+1 AXButton, +1 other), history (8 before, 9 after, 7 shared)")


# ------------------------------------------------------------------ another chat before the card


@pytest.fixture
def settling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", (0.0,) * 4)


BEN = {"title": "Ben (DM) - Acme - Chatter", "label": "Message to Ben", "header": "Ben"}
MOVED = {
    "a generic title": (chat(**{**PLAIN, "header": "Priya"}),
                        chat(OTHERS[:8], **{**PLAIN, "header": "Ben"})),
    "a named title": (chat(**DM), chat(OTHERS[:8], **BEN)),
    "only a doubt": (chat((), **PLAIN), chat((), chats=("Cy", "Ana: hello"), **PLAIN)),
}
_REPLACE = _type(NEW, "field", replace=True)


@pytest.mark.asyncio
@pytest.mark.usefixtures("settling")
@pytest.mark.parametrize("mode", ["click", "voice", "never"])
@pytest.mark.parametrize("kind", SENDS)
@pytest.mark.parametrize("name", MOVED)
async def test_no_card_for_a_chat_the_step_was_not_chosen_in(
        name: str, kind: str, mode: str) -> None:
    mac, user = _Mac(*MOVED[name], modes=[mode]), _User()
    model = _Model(OBSERVE, SENDS[kind], _done("It's another chat now."))
    await _run(model, mac, user)
    assert user.cards == [] and mac.acts == [] and user.let_through_cards == []
    # Return finds that the field with the cursor has another name, so it isn't there any more.
    is_gone = name == "a named title" and kind == "return"
    said = "no longer there" if is_gone else "another conversation"
    assert said in _result(model) and "The window now:" in _result(model)
    assert "approved" not in _result(model)


@pytest.mark.asyncio
@pytest.mark.usefixtures("settling")
async def test_the_third_time_the_card_says_that_it_may_be_another_chat() -> None:
    priya, ben = MOVED["a generic title"]
    # The model chooses from what it saw, and by then the other chat is there: three times.
    mac = _Mac(priya, ben, ben, priya, priya, ben, ben)
    user = _User(REJECT)
    outcome = await _run(_Model(OBSERVE, SEND, SEND, SEND), mac, user)
    (card,) = user.cards
    assert "This may be another conversation or window now." in card.note
    assert mac.acts == [] and outcome.state == "stopped"


@pytest.mark.asyncio
@pytest.mark.usefixtures("settling")
@pytest.mark.parametrize("names", [DM, PLAIN])
@pytest.mark.parametrize("step", [_REPLACE, SEND])
async def test_a_message_that_arrives_meanwhile_stops_nothing(
        step: Step, names: dict[str, str]) -> None:
    more = chat((*MESSAGES[2:10], "See you there"), **names)
    mac, user = _Mac(chat(**names), more), _User(APPROVE)
    await _run(_Model(OBSERVE, step, _done("Ready."), _done("Ready.")), mac, user)
    assert len(user.cards) == 1 and user.cards[0].note == "" and len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("settling")
async def test_the_button_for_drafts_that_comes_before_the_card_stops_nothing() -> None:
    mac, user = _Mac(chat(**DM), _with_tool(DRAFTS)), _User(APPROVE)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")), mac, user)
    assert len(user.cards) == 1 and len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.usefixtures("settling")
async def test_another_chat_after_an_approval_that_ended_gets_no_card_either() -> None:
    priya, ben = MOVED["a generic title"]
    edited = chat(draft="Lunch at two?", **{**PLAIN, "header": "Priya"})
    mac, user = _Mac(priya, priya, edited, ben), _User(APPROVE)
    model = _Model(OBSERVE, SEND, _done("It's another chat now."))
    await _run(model, mac, user)
    assert len(user.cards) == 1 and mac.acts == []
    assert "another conversation" in _result(model)
    assert "wasn't asked" not in _result(model) and "approved" in _result(model)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [DRAFTS, "Emoji", "Delete image", "Ben Holt"])
async def test_without_a_card_only_the_button_for_drafts_may_come_too(name: str) -> None:
    async def yes() -> object:
        return {"reason": "r", "asked_for": "yes"}

    mac = _Mac(chat(**DM), _with_tool(name), chat(draft="", **DM), modes=["never"])
    user = _User(REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), check=yes), mac, user,
               utterance="tell Priya lunch at one")
    if name == DRAFTS:
        assert user.cards == [] and len(mac.acts) == 1
    else:
        assert mac.acts == []


@pytest.mark.asyncio
async def test_the_note_stays_when_the_user_wants_to_be_asked_again() -> None:
    async def yes() -> object:
        return {"reason": "r", "asked_for": "yes"}

    priya, ben = MOVED["a named title"]
    # "Don't ask" is on until the chat has changed.
    mac, user = _Mac(priya, ben, modes=["never", "never", "click"]), _User(REJECT)
    await _run(_Model(OBSERVE, SEND, check=yes), mac, user, utterance="tell Priya lunch at one")
    assert mac.acts == []
    assert [card.note for card in user.cards] == [
        "This changed to another conversation or window while I was checking."]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", SENDS)
async def test_the_button_for_drafts_beside_a_second_composer(kind: str) -> None:
    thread = [
        _part("box2", "AXGroup", 280, 600, 720, 50, parent="main"),
        _part("field2", "AXTextArea", 290, 600, 600, 40, parent="box2", label="Reply…"),
        _part("send2", "AXButton", 900, 610, 80, 30, parent="box2", label="Send")]
    before, after = (_with(look, *thread, after="history")
                     for look in SAME_FOR_SENDING["the button for drafts"])
    mac, user = _Mac(before, after, chat(draft="", **DM)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SENDS[kind], _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1 and len(user.cards) == 1


# ------------------------------------------------------------------ the message's field is unknown


def _unfocused(look: Look, *parts: dict[str, object], after: str) -> Look:
    return {**_with(look, *parts, after=after), "focused": None}


def _in_mail(role: str, x: int, y: int, name: str | None) -> dict[str, object]:
    return _part("new", role, x, y, 80, 20, parent="w", label=name)


_NOTE = _part("note", "AXTextField", 300, 50, 300, 20, parent="main", label="Note", value="abc")
MAIL = _unfocused(_mail("Priya"), _part("subject", "AXTextField", 100, 60, 500, 20, parent="w",
                                        label="Subject", value="Lunch"), after="to0")
TWO_FIELDS = _unfocused(chat(**DM), _NOTE, after="head")
IN_ITS_COMPOSER = {
    **{f"mail, {name} beside Send": (MAIL, _with(MAIL, _in_mail(role, 700, 2, name), after="to0"))
       for role, name in (("AXButton", "Emoji"), ("AXButton", "Ben Holt"),
                          ("AXButton", "notes.pdf"), ("AXImage", None))},
    "mail, a recipient": (MAIL, _with(MAIL, _in_mail("AXButton", 300, 30, "Ben Holt"),
                                      after="to0")),
    "mail, a file under the body": (
        MAIL, _with(MAIL, _in_mail("AXButton", 10, 770, "notes.pdf"), after="field")),
    **{f"chat, {name} at {y}": (TWO_FIELDS, _with(TWO_FIELDS, _part(
        "new", role, 300, y, 60, 20, parent="box", label=name), after="field"))
       for role, name in (("AXButton", "Emoji"), ("AXButton", "garden.png"), ("AXImage", None))
       for y in (685, 750, 780)},
}
_BUSY = {**_with(TWO_FIELDS, _part("menu", "AXButton", 10, 755, 60, 20, parent="side",
                                   label="Dee"), after="c2")}


def _status(look: Look, value: str) -> Look:
    return _with(look, _part("state", "AXButton", 500, 755, 80, 20, parent="box", label=value),
                 after="field")


STILL_ITS_COMPOSER = {
    "mail": (MAIL, MAIL), "chat": (TWO_FIELDS, TWO_FIELDS),
    "the button for drafts": (TWO_FIELDS, _with(TWO_FIELDS, *_tool(DRAFTS), after="field")),
    **{f"{role} without a text": (TWO_FIELDS, _with(TWO_FIELDS, _part(
        "new", role, 300, 750, 60, 20, parent="box"), after="field"))
       for role in ("AXBusyIndicator", "AXProgressIndicator", "AXSplitter", "AXStaticText")},
    "a status": (_status(TWO_FIELDS, "Saving…"), _status(TWO_FIELDS, "Saved")),
    **{"mail, a button in the list of mails": tuple(_with(
        MAIL, _part("mails", "AXList", 0, 130, 90, 600, parent="w"),
        _part("mail", "AXButton", 0, 130, 90, 30, parent="mails", label=label), after="w")
        for label in ("Dee", "Dee 2"))},
    "a button in the list of chats": (_BUSY, _with(_BUSY, menu={"label": "Dee 2"})),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("is_back", [False, True])
@pytest.mark.parametrize("name", IN_ITS_COMPOSER)
async def test_without_a_known_field_what_is_around_send_must_stay(
        name: str, is_back: bool) -> None:
    looks = IN_ITS_COMPOSER[name][::-1] if is_back else IN_ITS_COMPOSER[name]
    mac, user = _Mac(*looks), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")), mac, user)
    assert mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", STILL_ITS_COMPOSER)
async def test_without_a_known_field_ordinary_changes_ask_once(name: str) -> None:
    mac, user = _Mac(*STILL_ITS_COMPOSER[name]), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")), mac, user)
    assert len(mac.acts) == 1 and len(user.cards) == 1


def _beside(*names: str | None) -> Look:
    return _with(MAIL, *({**_in_mail("AXButton" if name else "AXImage", 300 + 90 * at, 30, name),
                          "id": f"new{at}"} for at, name in enumerate(names)), after="to0")


CAME = {
    "a person": (("Ben Holt",), "“Ben Holt”"),
    "a picture": ((None,), "an item without a name"),
    "a long name with a hidden mark": (
        ("Ben\u202e " + "x" * 80,), None),
    "many": (("Ben Holt", "Cy", "Dee", "Eve"), "“Ben Holt”, “Cy”, “Dee” and more"),
    "a person and pictures": (
        ("Ben Holt", None, None), "“Ben Holt”, an item without a name, an item without a name")}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CAME)
async def test_the_next_card_says_what_came_or_went_beside_send(name: str) -> None:
    names, listed = CAME[name]
    for looks, start in (((MAIL, _beside(*names)), "New beside Send: "),
                         ((_beside(*names), MAIL), "No longer beside Send: ")):
        user = _User(APPROVE, REJECT)
        await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")), _Mac(*looks), user)
        note = user.cards[1].note
        assert note.startswith(f"Nothing was sent. {start}")
        if listed:
            assert note == f"Nothing was sent. {start}{listed}."
        else:
            assert "\u202e" not in note and len(note) < 120


@pytest.mark.asyncio
async def test_the_next_card_names_it_when_the_field_is_known_too() -> None:
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")),
               _Mac(*({**look, "focused": "field"} for look in (MAIL, _beside("Ben Holt")))), user)
    assert user.cards[1].note == (
        "This may be another conversation or window now, so nothing was sent. "
        "New beside Send: “Ben Holt”.")


@pytest.mark.asyncio
async def test_a_message_that_changed_too_is_told() -> None:
    changed = _with(_beside("Ben Holt"), after="w", subject={"value": "Dinner"})
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")), _Mac(MAIL, changed), user)
    assert user.cards[1].note == ("The message changed after you approved, so nothing was "
                                  "sent. New beside Send: “Ben Holt”.")


@pytest.mark.asyncio
async def test_what_came_and_went_again_is_not_called_a_changed_message(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", (0.0, 0.0))
    user = _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, SEND, _done("Ready."), _done("Ready.")),
               _Mac(MAIL, MAIL, _beside("Ben Holt"), MAIL), user)
    assert user.cards[1].note == "This changed after you approved, so nothing was sent."


def test_what_may_be_a_person_is_named_before_the_tools() -> None:
    assert beside_send(["Bold", "Italic", "Link", "Ben Holt"], []) == (
        "New beside Send: “Ben Holt”, “Bold”, “Italic” and more.")
