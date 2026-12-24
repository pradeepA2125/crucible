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
    CHECK,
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
ROW, LAST = f"r{len(SEEN)}", f"m{len(SEEN)}"  # of the new message


def _dm(messages: Sequence[str] = SEEN, draft: str = "", **over: str) -> Look:
    return chat(messages, draft=draft, **{**DM, **over})


def _note(text: str | None, role: str = "AXStaticText",
          label: str | None = None) -> dict[str, object]:
    return _part("note", role, 300, 480, 300, 20, parent="history", value=text, label=label)


def _outside(text: str) -> dict[str, object]:
    return _part("outside", "AXStaticText", 290, 780, 100, 18, parent="page", value=text)


def _who(name: str) -> dict[str, object]:
    return _part("who", "AXLink", 300, 460, 50, 20, parent=ROW, label=name)


BEFORE = _dm(draft=DRAFT)
SENT = _dm((*SEEN, DRAFT))
CASES: dict[str, tuple[Look, Look, Delivery]] = {
    "a new entry": (BEFORE, SENT, "sent"),
    "the first message of a chat, or one that was still loading": (
        _dm((), draft=DRAFT), _dm((DRAFT,)), "unknown"),
    "nothing was loaded before": (_dm((), draft=DRAFT), _dm((*SEEN, DRAFT)), "unknown"),
    "only a part was loaded before": (
        _dm(SEEN[:3], draft=DRAFT), _dm((*SEEN, DRAFT)), "unknown"),
    "older ones were loaded too": (
        _dm(SEEN[2:], draft=DRAFT), _dm((*SEEN, DRAFT)), "unknown"),
    "it was still connecting": (
        _with(BEFORE, _outside("Connecting…"), after="send"), SENT, "sent"),
    "a text about connecting that never goes away": (*(
        _with(look, _outside("Trying to connect"), after="send")
        for look in (BEFORE, SENT)), "sent"),
    "a look that was cut": (BEFORE, {**SENT, "truncated": True}, "sent"),
    "someone else's": (BEFORE, _with(SENT, _who("Priya Rao"), after=ROW), "unknown"),
    "with the user's name": (BEFORE, _with(SENT, _who("Kim Example"), after=ROW), "sent"),
    "an icon without a name": (BEFORE, _with(SENT, _note(None, "AXImage"), after=LAST), "unknown"),
    **{f"a button {name}": (BEFORE, _with(SENT, _note(None, "AXButton", name), after=LAST),
                            "unknown")
       for name in ("Retry", "Try again", "Tap to retry", "Resend", "Undelivered",
                    "Not delivered", "Error: retry", "Failed")},
    **{f"{said} before it": (BEFORE, _with(SENT, _note(said), after=ROW), "unknown")
       for said in ("Not delivered", "Failed", "Sending…", "Pending")},
    **{f"an unknown {role} after it: {name}": (
        BEFORE, _with(SENT, _note(None, role, name), after=LAST), "unknown")
       for role in ("AXButton", "AXImage")
       for name in ("Waiting for network", "Queued", "Clock icon")},
    **{f"{name}, and the text again in a list of chats": (
        BEFORE, _with(_with(SENT, note, after=LAST), _outside(DRAFT), after="send"), "unknown")
       for name, note in (("sending", _note("Sending…")),
                          ("not delivered", _note(None, "AXButton", "Not delivered")))},
    "a text about a failure, also in the list of chats": (
        _dm(draft="The build failed"), _with(
            _dm((*SEEN, "The build failed")), _outside("You: The build failed"), after="send"),
        "sent"),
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
    **{f"the app says: {said}": (BEFORE, _with(SENT, _note(said), after=LAST), "unknown")
       for said in ("Not delivered", "Couldn't send", "Couldn’t send. Try again", "Not sent",
                    "Message failed to send", "Failed")},
    **{f"new {where} the history: {said}": (
        BEFORE, _with(SENT, _outside(said), after=after), "unknown")
       for where, after in (("above", "head"), ("below", "send"))
       for said in ("Couldn't send your message", "You're offline", "No internet connection",
                    "Offline", "1 message in outbox", "Reconnecting…",
                    "Something failed. Retry")},
    "a button over the history": (BEFORE, _with(SENT, _part(
        "alert", "AXButton", 290, 60, 90, 20, parent="page", label="Try again"), after="head"),
        "unknown"),
    "a failure that stood outside before": (*(
        _with(look, _outside("Couldn't send your message"), after="head")
        for look in (BEFORE, SENT)), "sent"),  # it is about an older one
    "offline before": (
        _with(BEFORE, _outside("You’re offline"), after="head"), SENT, "unknown"),
    "another chat in the list tells of a failure": (BEFORE, _with(SENT, _part(
        "news", "AXStaticText", 0, 200, 250, 30, parent="side",
        value="Ben: I couldn't send it"), after="c2"), "unknown"),
    "the label of the message": (
        BEFORE, _with(SENT, **{LAST: {"label": "Failed", "value": DRAFT}}), "unknown"),
    "older messages that speak of it": (*(
        _dm(("The build failed", "I'm offline", *SEEN, *more), draft=draft)
        for more, draft in (((), DRAFT), ((DRAFT,), ""))), "sent"),
    "a failure told beside the field": (BEFORE, _with(SENT, _part(
        "alert", "AXStaticText", 290, 770, 300, 20, parent="box",
        value="Your message couldn't be sent."), after="send"), "unknown"),
    # Some apps write it above the message, so it isn't known which one it is about.
    **{f"right before it, there already: {said}": (
        _dm((*SEEN, said), draft=DRAFT), _dm((*SEEN, said, DRAFT)), "unknown")
       for said in ("Not delivered", "The build failed")},
    # A short message is no reason to overlook the notice that holds its words.
    **{f"the message {said!r} beside {notice!r}": (
        _dm(draft=said), _with(_dm((*SEEN, said)), _outside(notice), after="head"), "unknown")
       for said, notice in (("No", "No internet connection"), ("No", "Not sent"),
                            ("No", "No connection"), ("Error", "Error"))},
    "a reaction to the message before it": (
        _with(BEFORE, _note(None, "AXButton", "1 heart"), after=f"m{len(SEEN) - 1}"),
        _with(SENT, _note(None, "AXButton", "1 heart"), after=f"m{len(SEEN) - 1}"), "sent"),
}


@pytest.mark.parametrize("name", CASES)
def test_only_a_new_entry_shows_that_it_was_sent(name: str) -> None:
    looks = [Observation.model_validate(look) for look in CASES[name][:2]]
    assert delivery_of(_field(looks[0]), looks[0], looks[1], "Kim Example") == CASES[name][2]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", [SEND, RETURN])
async def test_a_message_that_shows_up_is_said_to_be_sent_once(step: dict[str, object]) -> None:
    said = f'I pressed send, and "{DRAFT}" now shows in the chat, with the message box empty.'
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
        f"With your approval I pressed “Send” in Chatter. {CHECK} Chatter says “Not delivered”.")


@pytest.mark.asyncio
async def test_a_message_that_is_not_seen_keeps_the_doubt() -> None:
    outcome = await _run(_Model(OBSERVE, SEND, _done(
        "I pressed send, and the box is empty. I can't tell whether it was sent.")),
        _Mac(BEFORE, BEFORE, _dm()), _User(APPROVE))
    assert outcome.summary == (
        f"With your approval I pressed “Send” in Chatter. {CHECK} The box is empty.")


def _sent(step: int = 3, target: str = "Send now", **over: str) -> ActionRecord:
    return ActionRecord(step, "press", "outward", "Slack", target, "done", "AXButton",
                        **{"approved_by": "click", **over})  # type: ignore[arg-type]


@pytest.mark.parametrize(("said", "heard"), [
    ("I pressed the send button. Anna has it.", " Anna has it."),
    ("I sent it.", ""), ("I sent the message.", ""),
    ("I pressed “Send now” and it shows in the chat.", ": it shows in the chat."),
    ("I sent it, and it shows in the chat.", ": it shows in the chat."),
    ("I sent the message to Anna at noon.", " I sent the message to Anna at noon.")])
def test_the_press_is_said_once(said: str, heard: str) -> None:
    start = "I sent it in Slack, with your approval"
    assert finished_summary(said, [_sent()], drafted_at=2, shown_as_sent={3}) == (
        start + (heard if heard.startswith(":") else f".{heard}"))


def test_code_names_every_step_with_who_agreed() -> None:
    unasked = _sent(approved_by="setting")
    assert finished_summary("", [unasked], drafted_at=2, shown_as_sent={3}) == (
        "I sent it in Slack.")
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


@pytest.mark.parametrize("said", [
    "The message couldn't be sent: Chatter shows Retry next to it.",
    "Chatter says it was not delivered.", "I can't tell whether it was sent.",
    "I'm not sure it went out.", "The message failed.", "It may not have gone through.",
    "The message stayed in the outbox.", "No luck, it never went out.", "Slack is offline.",
    "The clock is still there.",
    "Slack shows “Retry” beside it.", "It is still sending.", "It wasn't sent.", "Not sent.",
    "It seems to be stuck."])
def test_the_models_own_doubt_wins(said: str) -> None:
    heard = finished_summary(said, [_sent()], drafted_at=2, shown_as_sent={3})
    assert heard.startswith(f"With your approval I pressed “Send now” in Slack. {CHECK}")
    assert "I sent" not in heard


@pytest.mark.asyncio
async def test_a_failed_message_is_never_said_to_be_sent() -> None:
    failed = _with(SENT, _note(None, "AXButton", "Retry"), after=LAST)
    model = _Model(OBSERVE, SEND, _done("The message is in the chat."))
    outcome = await _run(model, _Mac(BEFORE, BEFORE, failed), _User(APPROVE))
    assert outcome.summary == (f"With your approval I pressed “Send” in Chatter. {CHECK} "
                               "The message is in the chat.")
    assert "so it was sent" not in _result(model)


@pytest.mark.asyncio
async def test_one_entry_counts_for_one_press() -> None:
    outcome = await _run(_Model(OBSERVE, SEND, SEND, _done("Done.")),
                         _Mac(*[BEFORE] * 7, SENT), _User(APPROVE, APPROVE))
    assert outcome.summary == (
        "With your approval I pressed “Send” in Chatter, but I saw nothing change. "
        f"{CHECK} I also sent a message in Chatter. Done.")


# In the window after a send, with the message in the chat.
TROUBLE = {
    "a failure": (_note(None, "AXButton", "Retry"), LAST),
    "a banner": (_outside("Couldn't send your message"), "head"),
    "offline": (_outside("You're offline"), "head"),
    "a reply that sounds like it": (_note("My build failed"), LAST)}


@pytest.mark.asyncio
@pytest.mark.parametrize(("said", "kept"), [
    ("I sent the message to Priya.", ""), ("I sent it.", ""),
    ("Your message was delivered.", ""), ("I can't tell whether it was sent.", ""),
    ("It wasn't sent.", " It wasn't sent."), ("The message failed.", " The message failed.")])
@pytest.mark.parametrize("trouble", TROUBLE)
async def test_what_is_not_proven_is_for_the_user_to_check(
        trouble: str, said: str, kept: str) -> None:
    part, after = TROUBLE[trouble]
    outcome = await _run(_Model(OBSERVE, SEND, _done(said), _done(said)),
                         _Mac(BEFORE, BEFORE, _with(SENT, part, after=after)), _User(APPROVE))
    assert outcome.summary == f"With your approval I pressed “Send” in Chatter. {CHECK}{kept}"


def test_a_run_that_ends_early_asks_to_check_too() -> None:
    assert ended_summary("I stopped.", [_sent()]) == (
        f"I stopped. Before that, with your approval I pressed “Send now” in Slack. {CHECK}")
    opened = ActionRecord(3, "key", "outward", "Safari", "return", "done", approved_by="click")
    assert CHECK not in ended_summary("I stopped.", [opened], addresses_opened={3})


@pytest.mark.asyncio
@pytest.mark.parametrize("trouble", TROUBLE)
async def test_trouble_that_shows_later_takes_the_proof_away(trouble: str) -> None:
    part, after = TROUBLE[trouble]
    outcome = await _run(
        _Model(OBSERVE, SEND, OBSERVE, _done("Done.")),
        _Mac(BEFORE, BEFORE, SENT, _with(SENT, part, after=after)), _User(APPROVE))
    assert outcome.summary == f"With your approval I pressed “Send” in Chatter. {CHECK} Done."


@pytest.mark.asyncio
async def test_an_answer_or_another_window_leaves_the_proof() -> None:
    for later in (_dm((*SEEN, DRAFT, "Fine with me")),
                  _with(_dm(title="Ben (DM) - Acme - Chatter"), _outside("Retry"), after="head")):
        outcome = await _run(_Model(OBSERVE, SEND, OBSERVE, _done("Done.")),
                             _Mac(BEFORE, BEFORE, SENT, later), _User(APPROVE))
        assert outcome.summary == "I sent it in Chatter, with your approval. Done."


@pytest.mark.asyncio
async def test_a_message_that_arrives_after_all_is_sent() -> None:
    failed = _with(SENT, _note("Not delivered"), after=LAST)
    outcome = await _run(_Model(OBSERVE, SEND, OBSERVE, _done("Done.")),
                         _Mac(BEFORE, BEFORE, failed, SENT), _User(APPROVE))
    assert outcome.summary == "I sent it in Chatter, with your approval. Done."


@pytest.mark.parametrize(("shown", "heard"), [
    ({6}, "I pressed “Send now” in Slack. {check} I also sent a message in Slack. Done."),
    ({3}, "I sent a message in Slack. I also pressed “Send now” in Slack. {check} Done."),
    ({3, 6}, "I sent a message in Slack. I also sent a message in Slack. I sent both. Done.")])
def test_each_send_has_its_own_result(shown: set[int], heard: str) -> None:
    assert finished_summary("I sent both. Done.", [_sent(), _sent(6)], drafted_at=5,
                            shown_as_sent=shown) == (
        "With your approval " + heard.format(check=CHECK))


def test_a_send_that_is_only_counted_is_to_be_checked_too() -> None:
    many = [_sent(at, "Delete") for at in (3, 4, 5)] + [_sent(6)]
    assert ended_summary("I stopped.", many).endswith(
        "1 more approved step came after that. Please check what was sent.")
    assert ended_summary("I stopped.", many, shown_as_sent={6}).endswith("came after that.")


@pytest.mark.asyncio
async def test_a_step_that_sends_no_message_proves_nothing() -> None:
    share = {**_chat(DRAFT)["elements"][2], "label": "Share"}  # type: ignore[index]
    outcome = await _run(_Model(OBSERVE, _press(), _done("Done.")),
                         _Mac(_chat(DRAFT, send=share), _chat(DRAFT, send=share), _chat()),
                         _User(APPROVE))
    assert outcome.summary == f"With your approval I pressed “Share” in Slack. {CHECK} Done."
