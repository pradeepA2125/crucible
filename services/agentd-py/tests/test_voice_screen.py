"""What god mode's voice knows about the screen task, and that it never speaks of a card that
isn't there."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from agentd.chat.voice_agent import (
    _DECIDE_SYSTEM,
    VOICE_CHECKIN_TEXT,
    OpenCard,
    VoiceAgent,
    VoiceContext,
    _normalize,
)
from agentd.driver.prompts import DRIVER_VOICE_RULES
from agentd.driver.voice_screen import (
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


@pytest.mark.parametrize(("screen", "raw", "action", "say"), [
    ("working: typing", _raw("reply", _CARD_TALK), "reply", STILL_ON_IT_TEXT),
    ("working", _raw("clarify", "Did you approve it?"), "reply", STILL_ON_IT_TEXT),
    ("working", _raw("start_task", _CARD_TALK, "Send it"), "start_task", ON_IT_TEXT),
    ("paused", _raw("reply", _CARD_TALK), "reply", PAUSED_TEXT),
    ("no task", _raw("reply", _CARD_TALK), "start_task", ON_IT_TEXT),
    ("no task", _raw("start_task", _CARD_TALK, "Send it"), "start_task", ON_IT_TEXT),
    # Nothing to put right.
    ("working", _raw("reply", "I'm still on it."), "reply", "I'm still on it."),
    ("no task", _raw("reply", "Sure."), "reply", "Sure."),
])
def test_a_card_that_isnt_open_is_never_mentioned(
        screen: str, raw: dict[str, object], action: str, say: str) -> None:
    decision = _normalize(raw, _ctx(screen))
    assert (decision.action, decision.say) == (action, say)
    if action == "start_task":
        assert decision.request in ("Send it", "please send")


def test_with_a_turn_running_a_request_to_go_on_corrects_it() -> None:
    decision = _normalize(_raw("reply", _CARD_TALK), _ctx("no task", progress=PROGRESS))
    assert (decision.action, decision.request) == ("steer", "please send")


def test_half_a_sentence_starts_nothing() -> None:
    listening = _normalize(_raw("listen", _CARD_TALK, turn="cut_off"), _ctx("no task"))
    assert listening.action == "listen"
    asked = _normalize(_raw("listen", _CARD_TALK, turn="cut_off"), _ctx("no task", final_call=True))
    assert (asked.action, asked.say) == ("clarify", VOICE_CHECKIN_TEXT)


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
