"""Waiting for an app that says it isn't ready, and saying why a run ended without success."""
from __future__ import annotations

import asyncio

import pytest

from agentd.screen.operator import ScreenOutcome
from agentd.screen.prompts import screen_system_prompt
from tests.test_screen_driving import (
    DRAFT,
    OBSERVE,
    Look,
    Step,
    _chat,
    _done,
    _element,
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
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    taken: list[float] = []

    async def note(seconds: float) -> None:
        if seconds:
            taken.append(seconds)

    monkeypatch.setattr("agentd.screen.driving.SETTLE_SEC", (0.0, 0.0, 0.0))
    monkeypatch.setattr("agentd.screen.driving.COUNTDOWN_SEC", 0)
    monkeypatch.setattr("agentd.screen.operator.asyncio.sleep", note)
    monkeypatch.setenv("CRUCIBLE_INJECTION_DEFENSE", "1")
    return taken


def _shown(role: str, label: str) -> Look:
    """The chat with this control in place of Send."""
    return _chat(send=_element("e2", role, label, y=100))


def _wait(seconds: float = 5) -> Step:
    return {"type": "wait", "thought": "t", "seconds": seconds}


def _prompt(*, marked: bool = False) -> str:
    return " ".join(screen_system_prompt("drive", framed=True, marked=marked).split())


@pytest.mark.asyncio
async def test_the_strip_names_the_app_it_waits_for(waits: list[float]) -> None:
    steps: list[str] = []
    await _run(_Model(_wait(2), _wait(2), _done()), _Mac(_chat()), steps=steps)
    assert steps == ["Waiting for the app", "Waiting for Slack"]
    assert waits == [1, 1, 1]  # the first look ends the first one


@pytest.mark.asyncio
async def test_a_run_waits_thirty_seconds_in_all(waits: list[float]) -> None:
    model = _Model(OBSERVE, _wait(4), *[_wait()] * 7, _done("Slack wasn't ready."))
    outcome = await _run(model, _Mac(_chat()))
    assert waits == [1] * 30
    assert outcome.summary == "Slack wasn't ready."
    for call in (7, 8, 9):  # what it was told after the last second, and after asking for more
        assert ("no waiting time left" in _result(model, call)) is (call > 7)
        assert "App: " in _result(model, call)


@pytest.mark.asyncio
async def test_a_stop_ends_the_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    begun = asyncio.Event()

    async def long(_seconds: float) -> None:
        begun.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("agentd.screen.operator.asyncio.sleep", long)
    mac = _Mac(_chat())
    running = asyncio.create_task(_run(_Model(OBSERVE, _wait()), mac))
    await begun.wait()
    running.cancel()
    assert (await running).state == "stopped" and mac.drives == ["on", "off"]


@pytest.mark.asyncio
async def test_a_pause_while_waiting_holds_the_next_step() -> None:
    paused = {"ok": False, "reason": "paused", "sentence": "Crucible is paused."}
    mac, user = _Mac(_chat(), acts=[paused, {"ok": True}]), _User()
    await _run(_Model(OBSERVE, _wait(), _key("tab"), _done()), mac, user)
    assert user.pauses == 1


@pytest.mark.asyncio
async def test_waiting_ends_when_the_window_changes(waits: list[float]) -> None:
    mac = _Mac(_chat(), _chat(), _chat("Hello"))
    await _run(_Model(OBSERVE, _wait(5), _done()), mac)
    assert waits == [1, 1]


def test_the_prompt_says_when_to_wait() -> None:
    prompt = _prompt()
    assert "When what you need isn't there because the window is still loading, wait" in prompt
    assert "even if a text says that the app is connecting, loading or offline" in prompt
    assert "30 seconds is the most in all" in prompt


# ------------------------------------------------------------------ what the goal is for


def test_what_the_users_words_leave_open_comes_from_the_goal() -> None:
    prompt = _prompt()
    assert "made from the whole conversation" in prompt
    assert "What the utterance leaves open, take from the goal" in prompt
    assert "Only where they contradict each other does the utterance count" in prompt
    assert "Where they differ" not in prompt
    # Whoever wrote it may have been steered by a text they read, so then it still says nothing.
    marked = _prompt(marked=True)
    assert "What the utterance leaves open, take from the goal" not in marked
    assert "Don't take it from goal" in marked


# ------------------------------------------------------------------ why it stopped


COVERED = {"ok": False, "reason": "not_possible",
           "sentence": "That control is covered or out of view, so nothing was clicked."}


def test_the_prompt_sends_it_straight_to_the_field() -> None:
    prompt = _prompt()
    assert "check the window's title and the name of the message field" in prompt
    assert "don't press the same thing again" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "said"), [
    (COVERED, "I couldn't press what I needed in Slack: it was covered or out of view."),
    ({**COVERED, "sentence": "That control is switched off right now."},
     "I couldn't press what I needed in Slack: it was switched off."),
    ({**COVERED, "sentence": "Slack isn't responding."},
     "I had to stop. Slack isn't responding."),
    ({**COVERED, "sentence": ""}, "I had to stop, because Slack didn't take the last step."),
    ({"ok": True}, "I had to stop: I pressed “Details” in Slack, but nothing changed there.")])
async def test_a_run_that_gets_nowhere_says_why(answer: dict[str, object], said: str) -> None:
    look = _shown("AXButton", "Details")
    model = _Model(OBSERVE, _press(effect="read"), _press(effect="read"))
    outcome = await _run(model, _Mac(look, acts=[answer] * 2))
    assert outcome == ScreenOutcome("failed", said, 3)


@pytest.mark.asyncio
async def test_the_reason_names_nothing_read_off_the_screen() -> None:
    model = _Model(OBSERVE, _press(effect="read"), _press(effect="read"))
    outcome = await _run(model, _Mac(_shown("AXRow", "Kim: my new address")))
    assert outcome.summary == (
        "I had to stop: I pressed a list item in Slack, but nothing changed there.")
    outcome = await _run(
        _Model(OBSERVE, _key("tab"), _key("tab")), _Mac(_chat(), acts=[COVERED] * 2))
    assert outcome.summary == (
        "I had to stop. That control is covered or out of view, so nothing was clicked.")


@pytest.mark.asyncio
@pytest.mark.parametrize(("summary", "has_reason"), [
    ("That didn't work, so I stopped.", True), ("I couldn't do that.", True),
    ("Sorry, I couldn't finish it.", True),
    ("I couldn't open the chat because a dialog was in the way.", False), ("All set.", False)])
async def test_a_bare_failure_gets_its_reason_from_code(summary: str, has_reason: bool) -> None:
    model = _Model(OBSERVE, _press(effect="read"), _done(summary))
    look = _shown("AXButton", "Details")
    outcome = await _run(model, _Mac(look, acts=[COVERED]))
    reason = "I couldn't press what I needed in Slack: it was covered or out of view."
    assert outcome.summary == (reason if has_reason else summary)


@pytest.mark.asyncio
async def test_a_step_that_worked_leaves_no_old_reason() -> None:
    look = _shown("AXButton", "Details")
    mac = _Mac(look, look, _chat(DRAFT), acts=[COVERED, {"ok": True}])
    outcome = await _run(
        _Model(OBSERVE, _press(effect="read"), _type(), _done("I couldn't do that.")), mac)
    assert "covered" not in outcome.summary
