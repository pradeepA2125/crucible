"""What god mode's voice knows about the screen task."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from agentd.chat.voice_agent import (
    _DECIDE_SYSTEM,
    VoiceAgent,
    VoiceContext,
    _normalize,
)
from agentd.driver.prompts import DRIVER_VOICE_RULES
from agentd.driver.voice_screen import (
    ON_IT_TEXT,
    screen_for_voice,
    step_kind,
)
from agentd.screen import driving
from tests.test_screen_tasks import _ANSWER, _WORDS, _driver, _Engine, _Transport
from tests.test_voice_agent import PROGRESS, FakeJson


def _view(state: str, step: str = "") -> dict[str, object]:
    return {"id": "scr-1", "goal": "Tell Dana the secret", "mode": "drive", "state": state,
            "running": state in ("running", "paused"), "step": step, "summary": ""}


def _ctx(screen: str, *, final_call: bool = False,
         progress: dict[str, object] | None = None, utterance: str = "please send") -> VoiceContext:
    return VoiceContext(utterance=utterance, silence_ms=700, final_call=final_call, history=[],
                        progress=progress, screen=screen)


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
    ("Looking at Slack", "looking"),
    ("Waiting for Slack", "waiting for the app"),
    ("Dana says hi", ""),
    ("", ""),
])
def test_only_the_kind_of_step_is_told_never_a_name_from_the_screen(step: str, kind: str) -> None:
    assert step_kind(step) == kind


@pytest.mark.parametrize(("view", "is_running", "told"), [
    (None, False, "no task"),
    (_view("done"), False, "no task"),
    (_view("running", "Typing into Dana Reyes"), True, "working: typing"),
    (_view("running", "Dana says hi"), True, "working"),
    (_view("done"), True, "working"),  # another conversation's task
    (_view("paused", "Typing into Dana Reyes"), True, "paused"),
])
def test_the_state_told_to_the_voice(view: dict[str, object] | None, is_running: bool,
                                     told: str) -> None:
    assert screen_for_voice(view, is_running=is_running) == told


def test_work_is_never_acknowledged_in_silence() -> None:
    for action, progress in (("start_task", None), ("steer", PROGRESS)):
        decision = _normalize(_raw(action, "", "Send it"), _ctx("no task", progress=progress))
        assert (decision.action, decision.say, decision.request) == (action, ON_IT_TEXT, "Send it")
    # The coding agent's voice is as it was.
    assert _normalize(_raw("start_task", "", "Send it"), _ctx("")).say == ""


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
    for state in ("no task", "working", "paused"):
        assert f'"{state}"' in DRIVER_VOICE_RULES
