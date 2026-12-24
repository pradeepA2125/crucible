"""What the user hears after a message was sent: that it was, once the chat shows it, and that
only once. Every name and text is invented."""
from __future__ import annotations

from collections.abc import Sequence

import pytest

from agentd.screen.delivery import Delivery, delivery_of
from agentd.screen.prompts import Observation
from agentd.screen.run import ActionRecord
from agentd.screen.summary import ended_summary, finished_summary
from tests.test_screen_conversation import (
    DM,
    DRAFT,
    MESSAGES,
    OTHERS,
    RETURN,
    SEND,
    Look,
    _field,
    _part,
    _with,
    chat,
)
from tests.test_screen_driving import (
    APPROVE,
    OBSERVE,
    _chat,
    _done,
    _Mac,
    _Model,
    _press,
    _result,
    _run,
    _User,
)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.STEADY_SEC", ())
    monkeypatch.setenv("CRUCIBLE_INJECTION_DEFENSE", "1")


SEEN = MESSAGES[2:7]


def _dm(messages: Sequence[str] = SEEN, draft: str = "", **over: str) -> Look:
    return chat(messages, draft=draft, **{**DM, **over})


def _note(text: str, y: int = 480) -> dict[str, object]:
    return _part("note", "AXStaticText", 300, y, 300, 20, parent="history", value=text)


BEFORE = _dm(draft=DRAFT)
SENT = _dm((*SEEN, DRAFT))
LAST = f"m{len(SEEN)}"
CASES: dict[str, tuple[Look, Look, Delivery]] = {
    "a new entry": (BEFORE, SENT, "sent"),
    "the first message of a chat": (_dm((), draft=DRAFT), _dm((DRAFT,)), "sent"),
    "the older ones moved up": (BEFORE, _dm((*SEEN[2:], DRAFT)), "sent"),
    "the same text as before": (
        _dm((*SEEN, DRAFT), draft=DRAFT), _dm((*SEEN, DRAFT, DRAFT)), "sent"),
    "with its state": (BEFORE, _with(SENT, _note("Delivered"), after=LAST), "sent"),
    "it was there before": (_dm((*SEEN, DRAFT), draft=DRAFT), _dm((*SEEN, DRAFT)), "unknown"),
    "an older one was loaded": (BEFORE, _dm((DRAFT, *SEEN)), "unknown"),
    "an older one, the later ones out of sight": (
        BEFORE, _dm((*OTHERS[:3], DRAFT)), "unknown"),
    "still in the field": (BEFORE, _dm((*SEEN, DRAFT), draft=DRAFT), "unknown"),
    "only the field is empty": (BEFORE, _dm(), "unknown"),
    "another text": (BEFORE, _dm((*SEEN, "Lunch at noon?")), "unknown"),
    "part of a text": (BEFORE, _dm((*SEEN, f"Ben said: {DRAFT}")), "unknown"),
    "another chat": (BEFORE, _dm((*SEEN, DRAFT), title="Ben (DM) - Acme - Chatter"), "unknown"),
    "something else came after it": (
        BEFORE, _with(SENT, _note("Nicht zugestellt"), after=LAST), "unknown"),
    "still sending": (BEFORE, _with(SENT, _note("Sending…"), after=LAST), "unknown"),
    **{f"the app says: {said}": (BEFORE, _with(SENT, _note(said), after=LAST), "failed")
       for said in ("Not delivered", "Couldn't send", "Couldn’t send. Try again", "Not sent",
                    "Message failed to send", "Failed")},
    "a failure told beside the field": (BEFORE, _with(SENT, _part(
        "alert", "AXStaticText", 290, 770, 300, 20, parent="box",
        value="Your message couldn't be sent."), after="send"), "failed"),
    "a failure of an earlier message": (
        _dm((*SEEN, "Not delivered"), draft=DRAFT), _dm((*SEEN, "Not delivered", DRAFT)), "sent"),
}


@pytest.mark.parametrize("name", CASES)
def test_only_a_new_entry_shows_that_it_was_sent(name: str) -> None:
    looks = [Observation.model_validate(look) for look in CASES[name][:2]]
    assert delivery_of(_field(looks[0]), looks[0], looks[1]) == CASES[name][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [SEND, RETURN])
async def test_a_message_that_shows_up_is_said_to_be_sent_once(step: dict[str, object]) -> None:
    said = (f'I pressed send, and "{DRAFT}" now shows in the chat, with the message box empty. '
            "I can't tell whether it was sent.")
    model = _Model(OBSERVE, step, _done(said))
    outcome = await _run(model, _Mac(BEFORE, BEFORE, SENT), _User(APPROVE))
    assert outcome.summary == (
        f'I sent it in Chatter, with your approval: "{DRAFT}" now shows in the chat, with the '
        "message box empty.")
    assert "so it was sent" in _result(model)


@pytest.mark.asyncio
async def test_a_message_that_shows_up_late_counts_too() -> None:
    mac = _Mac(BEFORE, BEFORE, _dm(), SENT)
    outcome = await _run(_Model(OBSERVE, SEND, OBSERVE, _done("The chat is open.")), mac,
                         _User(APPROVE))
    assert outcome.summary == "I sent it in Chatter, with your approval. The chat is open."


@pytest.mark.asyncio
async def test_a_failure_that_shows_later_takes_it_back() -> None:
    failed = _with(SENT, _note("Not delivered"), after=LAST)
    mac = _Mac(BEFORE, BEFORE, SENT, failed)
    outcome = await _run(_Model(OBSERVE, SEND, OBSERVE, _done(
        "Chatter says “Not delivered”.")), mac, _User(APPROVE))
    assert outcome.summary == (
        "With your approval I pressed “Send” in Chatter. Chatter shows: Not delivered")


@pytest.mark.asyncio
async def test_a_message_that_is_not_seen_keeps_the_doubt() -> None:
    outcome = await _run(_Model(OBSERVE, SEND, _done(
        "I pressed send, and the box is empty. I can't tell whether it was sent.")),
        _Mac(BEFORE, BEFORE, _dm()), _User(APPROVE))
    assert outcome.summary == ("With your approval I pressed “Send” in Chatter. The box is empty. "
                               "I can't tell whether it was sent.")


def _sent(step: int = 3, target: str = "Send now", **over: str) -> ActionRecord:
    return ActionRecord(step, "press", "outward", "Slack", target, "done", "AXButton",
                        **{"approved_by": "click", **over})  # type: ignore[arg-type]


@pytest.mark.parametrize(("said", "heard"), [
    ("I pressed the send button. Anna has it.", " Anna has it."),
    ("I sent it.", ""), ("I sent the message.", ""),
    ("I pressed “Send now” and it shows in the chat.", ": it shows in the chat."),
    ("I sent it, and it shows in the chat.", ": it shows in the chat."),
    ("I sent the message to Anna at noon.", " I sent the message to Anna at noon."),
    ("It wasn't sent.", "")])
def test_the_press_is_said_once(said: str, heard: str) -> None:
    start = "I sent it in Slack, with your approval"
    assert finished_summary(said, [_sent()], drafted_at=2, shown_as_sent={3}) == (
        start + (heard if heard.startswith(":") else f".{heard}"))


def test_code_names_every_step_with_who_agreed() -> None:
    unasked = _sent(approved_by="setting")
    assert finished_summary("", [unasked], drafted_at=2, shown_as_sent={3}) == (
        "Without asking you, I sent it in Slack.")
    two = [_sent(), _sent(6, "Delete")]
    assert finished_summary("Both are done.", two, drafted_at=2, shown_as_sent={3}) == (
        "With your approval I sent a message in Slack. I also pressed “Delete” in Slack. "
        "Both are done.")
    assert ended_summary("I stopped.", [_sent()], shown_as_sent={3}) == (
        "I stopped. Before that, with your approval I sent a message in Slack.")
    # A press whose answer never came, but the message is there.
    late = ActionRecord(3, "press", "outward", "Slack", "Skicka", "uncertain", "AXButton",
                        approved_by="click")
    assert "can't tell" not in finished_summary("", [late], drafted_at=2, shown_as_sent={3})


def test_one_proven_send_says_nothing_about_another() -> None:
    heard = finished_summary("I can't tell whether it was sent.", [_sent(), _sent(6)],
                             drafted_at=5, shown_as_sent={3})
    assert heard.endswith("I can't tell whether it was sent.")


@pytest.mark.asyncio
async def test_a_step_that_sends_no_message_proves_nothing() -> None:
    share = {**_chat(DRAFT)["elements"][2], "label": "Share"}  # type: ignore[index]
    outcome = await _run(_Model(OBSERVE, _press(), _done("Done.")),
                         _Mac(_chat(DRAFT, send=share), _chat(DRAFT, send=share), _chat()),
                         _User(APPROVE))
    assert outcome.summary == "With your approval I pressed “Share” in Slack. Done."
