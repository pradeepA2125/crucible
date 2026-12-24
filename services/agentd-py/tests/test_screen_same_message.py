"""An approved message goes out when the window, the people, the message and the button are the
same, whatever else moved. Seen live on 24 December 2026: an approval was dropped because the list
of messages had changed, and the user was asked twice."""
from __future__ import annotations

import pytest

from agentd.screen.prompts import Observation
from agentd.screen.reading import element_by_id
from agentd.screen.recipients import who_gets_it
from tests.test_screen_conversation import (
    DM,
    DRAFT,
    GENERIC,
    MESSAGES,
    NEW,
    OTHERS,
    TITLE,
    _button,
    _part,
    _with,
    chat,
)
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
    _User,
)

STEPS: dict[str, Step] = {
    "send": {**_press("send"), "type": "press"}, "return": _key("return", "outward")}
MOVED: dict[str, Look] = {
    "the whole history": chat(OTHERS[2:10], **DM),
    "part of the history": chat((*MESSAGES[3:8], "New", *MESSAGES[9:12], "Hi"), **DM),
    "a new count": chat(**{**DM, "title": f"(4) {DM['title']}"}),
    "buttons": _with(chat(**DM), _button("Jump to latest", 600), after="box"),
    "a tool beside Send": _with(
        chat(**DM), _part("d", "AXPopUpButton", 700, 750, 30, 30, parent="box"), after="field"),
    "another chat has news": chat(chats=("Cy: hello", "Ana", "Ben"), **DM),
    "a cut look": {**chat(**DM), "truncated": True},
}
OTHER: dict[str, Look] = {
    "another message": chat(draft=NEW, **DM),
    "another person": chat(title="Ben (DM) - Acme - Chatter", label="Message to Ben",
                           header="Ben"),
    "another title": chat(**{**DM, "title": "Ben (DM) - Acme - Chatter"}),
    "another field": chat(**{**DM, "label": "Reply to thread"}),
    "another app": chat(**DM, app="Mailer"),
    "no Send": {**chat(**DM), "elements": [
        each for each in chat(**DM)["elements"] if each["id"] != "send"]},  # type: ignore[attr-defined]
}


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", (0.0, 0.0, 0.0, 0.0))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("name", MOVED)
async def test_one_yes_is_enough(name: str, kind: str) -> None:
    before = chat(**DM)
    # Chosen, looked at for the card, and then changed while the card was open.
    mac, user = _Mac(before, before, MOVED[name], chat(draft="", **DM)), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Sent."), _done("Sent.")), mac, user)
    assert len(user.cards) == 1 and len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", MOVED)
async def test_a_chat_that_moves_before_the_card_still_gets_its_card(name: str) -> None:
    mac, user = _Mac(chat(**DM), MOVED[name]), _User(REJECT)
    await _run(_Model(OBSERVE, STEPS["send"]), mac, user)
    assert len(user.cards) == 1 and mac.acts == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", STEPS)
@pytest.mark.parametrize("name", OTHER)
async def test_a_yes_is_for_nothing_else(name: str, kind: str) -> None:
    if name == "no Send" and kind == "return":
        pytest.skip("Return needs no button")
    before = chat(**DM)
    mac, user = _Mac(before, before, OTHER[name]), _User(APPROVE, REJECT)
    await _run(_Model(OBSERVE, STEPS[kind], _done("Not sent."), _done("Not sent.")), mac, user)
    assert mac.acts == []


def _who(look: Look) -> frozenset[str]:
    seen = Observation.model_validate(look)
    field = element_by_id(seen, "field")
    assert field is not None
    return who_gets_it(seen, field)


def test_who_gets_it() -> None:
    assert _who(chat(**DM)) == {"priya"}
    assert _who(chat(title="Priya (DM) - Acme - Chatter", label=GENERIC)) == {"priya"}
    assert _who(chat(title=TITLE, label=GENERIC)) == {"garden", "club"}
    # The title of a page says nothing about which chat is open in it.
    assert _who(chat(title="Chatter", label=GENERIC)) == frozenset()
    assert _who(chat(title="Family - Chatter", label="Type a message")) == frozenset()
    assert _who(chat(title=TITLE, label="Reply to thread")) == frozenset()  # which one?
    to = _part("to", "AXTextField", 290, 660, 600, 20, parent="box", label="To",
               value="ann@example.com, Ben Holt")
    assert _who(_with(chat(title="New message", label="Body"), to, after="box")) == {
        "ann", "example", "com", "ben", "holt"}
    assert _who(_with(chat(**DM), {**to, "value": ""}, after="box")) == frozenset()
    assert DRAFT  # the message itself is compared by the caller
