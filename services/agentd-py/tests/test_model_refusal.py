"""A provider that declines is not a reply to correct."""
from __future__ import annotations

import pytest

from agentd.providers.openai_native import native_actions
from agentd.providers.refusal import ModelRefused, find_refusal
from agentd.screen.prompts import screen_step_schema, screen_system_prompt
from tests.test_screen_driving import OBSERVE, _chat, _Mac, _Model, _run


@pytest.mark.asyncio
async def test_a_refusal_ends_the_task_at_once_and_says_what_can_help() -> None:
    model = _Model(OBSERVE, ModelRefused("Claude", "reasoning_extraction"))
    outcome = await _run(model, _Mac(_chat()))
    assert outcome.state == "failed" and len(model.payloads) == 2
    assert "declined" in outcome.summary and "Another model" in outcome.summary


def test_it_is_found_behind_another_error_and_names_its_category() -> None:
    wrapped = RuntimeError("no step")
    wrapped.__cause__ = ModelRefused("Claude", "reasoning_extraction")
    found = find_refusal(wrapped)
    assert found is not None
    assert str(found) == "Claude declined this request (reasoning extraction)."
    assert find_refusal(RuntimeError("x")) is None


@pytest.mark.parametrize("mode", ["read", "guide", "drive"])
def test_the_operator_is_never_asked_for_its_reasoning(mode: str) -> None:
    """Claude Sonnet 5.5 declines every request that does (25 December 2026)."""
    prompt = screen_system_prompt(mode, framed=True)  # type: ignore[arg-type]
    for union in ({"tight": True}, {"anyof": True}, {}):
        schema = screen_step_schema(mode, has_picture=True, **union)  # type: ignore[arg-type]
        assert "thought" not in str(schema)
    assert '"thought"' not in prompt


def test_a_step_without_fields_is_an_empty_object_for_openai() -> None:
    actions = native_actions(screen_step_schema("drive", anyof=True), "screen_step")
    tools = {tool["name"]: tool["parameters"] for tool in actions.tools[0]["tools"]}
    assert tools["list_apps"] == {
        "type": "object", "properties": {}, "required": [], "additionalProperties": False}
    assert actions.decode_call("list_apps", "{}") == {"type": "list_apps"}
