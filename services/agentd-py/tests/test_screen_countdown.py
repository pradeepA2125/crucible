"""No cards: what sends, deletes or shares is announced for three seconds and then done. What pays
is left to the user. Pradeep's decision of 24 December 2026."""
from __future__ import annotations

import asyncio

import pytest

from agentd.screen.driving import COUNTDOWN_SEC
from tests.screen_looks import DM, MESSAGES, NEW, OTHERS, _button, _part, _with, chat
from tests.test_screen_driving import (
    OBSERVE,
    Look,
    Step,
    _done,
    _key,
    _Mac,
    _Model,
    _press,
    _result,
    _run,
)

SEND: Step = _press("send")
SENT = chat(draft="", **DM)
BEN = {"title": "Ben (DM) - Acme - Chatter", "label": "Message to Ben", "header": "Ben"}


@pytest.fixture(autouse=True)
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    taken: list[float] = []

    async def note(seconds: float) -> None:
        taken.append(seconds)

    monkeypatch.setattr("agentd.screen.driving.asyncio.sleep", note)
    return taken


def _mac(*looks: Look, is_there: bool = True) -> _Mac:
    return _Mac(*looks, is_there=is_there)


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [SEND, _key("return", "outward")])
async def test_a_message_is_announced_and_then_sent_without_a_card(
        step: Step, slept: list[float]) -> None:
    mac, steps = _mac(chat(**DM), chat(**DM), SENT), []
    await _run(_Model(OBSERVE, step, _done("Sent.")), mac, steps=steps)
    assert len(mac.acts) == 1
    assert [text for text in steps if " in " in text and "…" in text] == [
        f"Sending in Chatter in {left}…" for left in (3, 2, 1)]
    assert slept.count(1) == COUNTDOWN_SEC


@pytest.mark.asyncio
async def test_the_chat_may_move_during_the_countdown_but_not_change() -> None:
    mac = _mac(chat(**DM), chat(OTHERS[2:10], **DM), SENT)
    await _run(_Model(OBSERVE, SEND, _done("Sent.")), mac)
    assert len(mac.acts) == 1
    for other in (chat(**BEN), chat(draft=NEW, **DM), chat(**{**DM, "title": "Ben - Chatter"})):
        mac = _mac(chat(**DM), other)
        model = _Model(OBSERVE, SEND, _done("Not sent."))
        await _run(model, mac)
        assert mac.acts == [] and "right before it" in _result(model)


@pytest.mark.asyncio
async def test_a_mail_goes_out_although_nothing_names_who_gets_it_in_the_field() -> None:
    page = {"title": "Inbox (3) - ann@example.com - Mail", "label": "Message Body", "header": "x"}
    mac = _mac(chat(**page), chat(OTHERS[2:10], **page), chat(draft="", **page))
    await _run(_Model(OBSERVE, SEND, _done("Sent.")), mac)
    assert len(mac.acts) == 1


@pytest.mark.asyncio
async def test_stopping_during_the_countdown_sends_nothing(
        monkeypatch: pytest.MonkeyPatch) -> None:
    begun = asyncio.Event()

    async def long(_seconds: float) -> None:
        begun.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("agentd.screen.driving.asyncio.sleep", long)
    mac = _mac(chat(**DM))
    running = asyncio.create_task(_run(_Model(OBSERVE, SEND), mac))
    await begun.wait()
    running.cancel()
    assert (await running).state == "stopped" and mac.acts == []


@pytest.mark.asyncio
async def test_while_the_mac_is_locked_nothing_is_sent() -> None:
    mac = _mac(chat(**DM), is_there=False)
    outcome = await _run(_Model(OBSERVE, SEND), mac)
    assert mac.acts == [] and outcome.state == "stopped" and "locked" in outcome.summary


@pytest.mark.asyncio
@pytest.mark.parametrize("label", ["Buy now", "Pay $20", "Place order", "Subscribe", "Book now"])
async def test_what_pays_is_left_to_the_user(label: str) -> None:
    look = _with(chat(**DM), _part("buy", "AXButton", 300, 50, 90, 30, parent="main",
                                   label=label), after="head")
    mac = _mac(look)
    model = _Model(OBSERVE, _press("buy", "write"), _done("It is ready for you."))
    await _run(model, mac)
    assert mac.acts == []
    assert "only the user presses" in _result(model)


@pytest.mark.asyncio
async def test_the_same_message_is_not_sent_twice() -> None:
    mac = _mac(chat(**DM))
    model = _Model(OBSERVE, SEND, SEND, _done("Sent."), _done("Sent."))
    await _run(model, mac)
    assert len(mac.acts) == 1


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


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [SEND, _key("return", "outward")])
@pytest.mark.parametrize("name", MOVED)
async def test_what_moves_in_the_window_holds_nothing_up(name: str, step: Step) -> None:
    mac = _mac(chat(**DM), MOVED[name], SENT)
    await _run(_Model(OBSERVE, step, _done("Sent.")), mac)
    assert len(mac.acts) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("name", OTHER)
async def test_only_what_was_announced_is_sent(name: str) -> None:
    mac = _mac(chat(**DM), OTHER[name])
    await _run(_Model(OBSERVE, SEND, _done("Not sent."), _done("Not sent.")), mac)
    assert mac.acts == []


@pytest.mark.asyncio
async def test_a_window_that_keeps_changing_ends_the_run() -> None:
    mac = _mac(chat(**DM), chat(draft=NEW, **DM), chat(**DM))
    outcome = await _run(_Model(OBSERVE, SEND, SEND), mac)
    assert mac.acts == [] and outcome.state == "failed"
    assert outcome.summary == (
        "The window keeps changing, so I stopped before pressing “Send”. Nothing was sent.")


@pytest.mark.asyncio
async def test_nothing_goes_out_when_the_user_left_during_the_countdown(
        monkeypatch: pytest.MonkeyPatch) -> None:
    mac = _mac(chat(**DM))

    async def leave(_seconds: float) -> None:
        mac.is_there = False

    monkeypatch.setattr("agentd.screen.driving.asyncio.sleep", leave)
    outcome = await _run(_Model(OBSERVE, SEND), mac)
    assert mac.acts == [] and outcome.state == "stopped"
