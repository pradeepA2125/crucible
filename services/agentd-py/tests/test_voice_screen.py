"""What god mode's voice knows about the screen task, and that it never speaks of a card that
isn't there."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from agentd.chat.voice_agent import (
    _DECIDE_SYSTEM,
    OpenCard,
    VoiceAgent,
    VoiceContext,
    _normalize,
)
from agentd.driver.prompts import DRIVER_VOICE_RULES
from agentd.driver.voice_screen import (
    NOTHING_WAITING_TEXT,
    ON_IT_TEXT,
    PAUSED_TEXT,
    STILL_ON_IT_TEXT,
    screen_for_voice,
    step_kind,
)
from agentd.screen import driving
from tests.test_screen_tasks import _ANSWER, _WORDS, _driver, _Engine, _Transport
from tests.test_voice_agent import PROGRESS, FakeJson

_CARD_TALK = "Please press approve on the card on your screen."


def _view(state: str, step: str = "") -> dict[str, object]:
    return {"id": "scr-1", "goal": "Tell Dana the secret", "mode": "drive", "state": state,
            "running": state in ("running", "waiting", "paused"), "step": step, "summary": "",
            "card": None}


def _ctx(screen: str, *, card: OpenCard | None = None, final_call: bool = False,
         progress: dict[str, object] | None = None, utterance: str = "please send") -> VoiceContext:
    return VoiceContext(utterance=utterance, silence_ms=700, final_call=final_call, history=[],
                        progress=progress, card=card, screen=screen)


def _raw(action: str, say: str, request: str = "", turn: str = "complete") -> dict[str, object]:
    return {"turn": turn, "action": action, "say": say, "request": request, "basis": ""}


def _doing(kind: str) -> str:
    """The text the operator really shows for a step, so that a new wording fails here."""
    return driving._doing(cast(driving._Attempt, SimpleNamespace(
        kind=kind, target="Dana Reyes", role="AXButton", app="Slack")))


@pytest.mark.parametrize(("step", "kind"), [
    (_doing("press"), "pressing"),
    (_doing("type"), "typing"),
    (_doing("scroll"), "scrolling"),
    (_doing("open"), "opening an app"),
    (driving._CHECKING, "checking"),
    (driving._LOOKING_AGAIN, "looking"),
    (driving._CHANGING, "changing the text"),
    ("Looking at Slack", "looking"),
    ("Waiting for Slack", "waiting for the app"),
    ("Dana says hi", ""),
    ("", ""),
])
def test_only_the_kind_of_step_is_told_never_a_name_from_the_screen(step: str, kind: str) -> None:
    assert step_kind(step) == kind


@pytest.mark.parametrize(("view", "is_running", "is_card_open", "told"), [
    (None, False, False, "no task"),
    (_view("done"), False, False, "no task"),
    (_view("running", "Typing into Dana Reyes"), True, False, "working: typing"),
    (_view("running", "Dana says hi"), True, False, "working"),
    (_view("done"), True, False, "working"),  # another conversation's task
    (_view("waiting"), True, True, "card open"),
    (_view("waiting"), True, False, "working"),  # its card has just closed
    (_view("paused", "Typing into Dana Reyes"), True, False, "paused"),
])
def test_the_state_told_to_the_voice(view: dict[str, object] | None, is_running: bool,
                                     is_card_open: bool, told: str) -> None:
    assert screen_for_voice(view, is_running=is_running, is_card_open=is_card_open) == told


_LIVE_1 = "Please press approve on the card on your screen when it appears."
_LIVE_2 = "Please check the approval card on your screen."


@pytest.mark.parametrize("say", [
    _LIVE_1, _LIVE_2, _CARD_TALK,
    "Click Approve on the card.",
    "I haven't sent it yet, please approve it on your screen.",
    "I can't send it until you answer the card on your screen.",
    "The approval card is waiting on your screen.",
    "There's a card on your screen for that.",
])
def test_a_reply_that_sends_the_user_to_a_card_that_isnt_open_is_replaced(say: str) -> None:
    for screen, instead in (("no task", NOTHING_WAITING_TEXT), ("working", STILL_ON_IT_TEXT),
                            ("working: typing", STILL_ON_IT_TEXT), ("paused", PAUSED_TEXT)):
        decision = _normalize(_raw("reply", say), _ctx(screen, progress=PROGRESS))
        assert (decision.action, decision.say, decision.request) == ("reply", instead, "")


@pytest.mark.parametrize("say", [
    "Okay, the card is closed and nothing was sent.",
    "Okay, no approval needed.",
    "A chat in atlas needs your approval.",
    "In atlas, a chat is waiting for you to approve its card.",
    "The card on your screen wasn't approved, so nothing was sent.",
    "It wasn't sent because you didn't approve the card on your screen.",
    "Check the approval card in atlas.",
    "Beacon is waiting on a card.",
    "The credit card page is open.",
    "I'm still on it.",
])
def test_any_other_reply_stays_as_it_is(say: str) -> None:
    for screen in ("no task", "working", "paused"):
        decision = _normalize(_raw("reply", say), _ctx(screen))
        assert (decision.action, decision.say) == ("reply", say)


@pytest.mark.parametrize("say", ["Which card layout, home or settings?", _LIVE_2])
def test_a_question_is_never_touched(say: str) -> None:
    decision = _normalize(_raw("clarify", say), _ctx("working"))
    assert (decision.action, decision.say) == ("clarify", say)


@pytest.mark.parametrize("say", [_LIVE_1, ""])
def test_work_is_acknowledged_without_a_card_and_never_in_silence(say: str) -> None:
    for action, progress in (("start_task", None), ("steer", PROGRESS)):
        decision = _normalize(_raw(action, say, "Send it"), _ctx("no task", progress=progress))
        assert (decision.action, decision.say, decision.request) == (action, ON_IT_TEXT, "Send it")
    # The coding agent's voice is as it was.
    assert _normalize(_raw("start_task", say, "Send it"), _ctx("")).say == say


def test_an_open_card_may_be_mentioned() -> None:
    card = OpenCard("card-1", "send")
    assert _normalize(_raw("reply", _CARD_TALK), _ctx("card open", card=card)).say == _CARD_TALK


@pytest.mark.parametrize("action", ["start_task", "steer"])
def test_a_yes_goes_to_the_conversation_that_knows_the_question(action: str) -> None:
    """The coding agent's voice asks "Which change should I make?" here, as before."""
    decision = _normalize(_raw(action, "On it.", "yes"), _ctx("no task", utterance="yes"))
    assert (decision.action, decision.request) == ("start_task", "yes")
    assert _normalize(_raw(action, "On it.", "yes"), _ctx("", utterance="yes")).action == "clarify"


@pytest.mark.asyncio
async def test_only_god_mode_is_told_of_the_screen() -> None:
    transport = FakeJson(_raw("reply", "Sure."))
    agent = VoiceAgent(lambda: (transport, "main-model"))
    await agent.decide("t", _ctx(""))
    await agent.decide("t", _ctx("paused"))
    ordinary, god_mode = (call["user_payload"] for call in transport.calls)
    assert isinstance(ordinary, dict) and isinstance(god_mode, dict)
    assert list(ordinary) == [
        "utterance", "silence_ms", "final_call", "history", "progress", "project"]
    assert god_mode["screen"] == "paused"
    assert transport.calls[0]["system_instructions"] == _DECIDE_SYSTEM


@pytest.mark.asyncio
async def test_each_decision_gets_the_state_of_that_moment(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl, _, tid = _driver(tmp_path, _Engine([_ANSWER], _Transport("done")))
    told: list[str] = []
    decide = ctrl._voice.decide

    async def recorded(thread_id: str, ctx: VoiceContext) -> object:
        told.append(ctx.screen)
        return await decide(thread_id, ctx)

    monkeypatch.setattr(ctrl._voice, "decide", recorded)
    transport = FakeJson(_raw("reply", "Sure."))
    monkeypatch.setattr(ctrl._voice, "_transport_source", lambda: (transport, "main-model"))
    tasks = ctrl.screen_tasks
    assert tasks is not None
    await ctrl.voice_decide(tid, "hi", 700, False)
    tasks.start(tid, "Open Slack", _WORDS, "drive")
    await ctrl.voice_decide(tid, "please send", 700, False)
    tasks.pause("user_input")
    await ctrl.voice_decide(tid, "please send", 700, False)
    await tasks.stop(tid)
    await ctrl.voice_decide(tid, "please send", 700, False)
    assert told == ["no task", "working", "paused", "no task"]


def test_the_rules_explain_each_state() -> None:
    for state in ("no task", "working", "card open", "paused"):
        assert f'"{state}"' in DRIVER_VOICE_RULES
    assert STILL_ON_IT_TEXT in DRIVER_VOICE_RULES
