"""Who says what a step does, and what is done when nobody can."""
from __future__ import annotations

import pytest

from agentd.driver.requests import HostTimeout
from agentd.screen.judging import Judge, is_surely_harmless
from agentd.screen.prompts import Observation
from agentd.screen.run import ScreenRun
from tests.test_screen_driving import (
    DRAFT,
    OBSERVE,
    Step,
    _chat,
    _done,
    _key,
    _Mac,
    _Model,
    _press,
    _run,
    _type,
)

LOOK = Observation.model_validate({"observation": 1, **_chat(DRAFT)})


async def _judged(step: Step, *answers: object, model: str = "small") -> tuple[str, _Model]:
    asked = _Model(*answers)  # type: ignore[arg-type]
    return await Judge(asked, model).effect_of(ScreenRun(
        "g", "u", "drive", lambda _step: None, ""), step, LOOK), asked


@pytest.mark.asyncio
async def test_a_model_that_is_not_known_to_judge_well_is_asked_again() -> None:
    effect, model = await _judged(_press("e2", "harmless"), {"why": "", "effect": "sends"})
    assert effect == "sends"
    assert "Element e2 is clicked" in str(model.payloads[0]["step"])
    assert DRAFT in str(model.payloads[0]["window"])


@pytest.mark.asyncio
@pytest.mark.parametrize(("step", "model"), [
    (_press("e2", "sends"), "small"), (_press("e2", "harmless"), "claude-sonnet-5-6"),
    (_press("e1", "harmless"), "small"), (_key("escape"), "small")])
async def test_what_needs_no_second_word_costs_no_call(step: Step, model: str) -> None:
    effect, asked = await _judged(step, model=model)
    assert effect == ("sends" if step["effect"] == "sends" else "harmless") and not asked.payloads


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    HostTimeout("No answer."), {"why": ""}, {"why": "", "effect": "fine"}])
async def test_without_an_answer_the_step_is_announced(answer: object) -> None:
    assert (await _judged(_press("e2", "harmless"), answer))[0] == "sends"


def test_only_what_can_do_nothing_is_never_judged() -> None:
    for keys in ("return", "space", "delete", "cmd+return", "cmd+s"):
        assert not is_surely_harmless(_key(keys), LOOK)
    assert not is_surely_harmless(_press("e2"), LOOK)


@pytest.mark.asyncio
async def test_a_send_that_the_model_calls_harmless_is_still_announced(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("agentd.screen.judging._JUDGE_WHILE_CHOOSING", set())
    steps: list[str] = []
    model = _Model(OBSERVE, _type(), _press("e2", "harmless"), {"why": "", "effect": "sends"},
                   _done("Sent.", "yes"))
    mac = _Mac(_chat(), _chat(DRAFT), _chat(DRAFT), _chat())
    await _run(model, mac, steps=steps)
    assert any(step.startswith("Sending in Slack") for step in steps) and len(mac.acts) == 2
