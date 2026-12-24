"""God mode's driver may leave "thought" out: a right action without it was refused and asked for
again, about 9 s each time. The coding agent's schema still asks for it."""
from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from agentd.chat.controller_prompts import controller_response_schema
from agentd.providers.claude_subscription import schema_problem
from agentd.providers.contracts import narrow_schema_for_type
from agentd.providers.openai_native import native_actions
from agentd.providers.openai_strict_schema import encode_strict_schema
from tests.test_screen_tasks import _WORDS, _driver, _Engine, _Transport

_ACTIONS: list[dict[str, object]] = [
    {"type": "answer", "answer": "Nothing is running."},
    {"type": "tool_calls", "calls": [{"id": "c1", "tool": "list_projects", "args": {}}]},
    {"type": "clarify", "question": "Which project?", "options": []},
    {"type": "progress", "note": "Looking."},
]
_SHAPES = ["flat", "tight", "anyof"]


def _schema(phase: str, shape: str) -> dict[str, object]:
    return controller_response_schema(
        phase=phase, tight=shape == "tight", anyof=shape == "anyof")


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("action", _ACTIONS, ids=lambda a: str(a["type"]))
def test_the_driver_may_leave_the_thought_out(
        action: dict[str, object], shape: str) -> None:
    schema = _schema("DRIVER", shape)
    assert schema_problem(action, schema) is None
    assert schema_problem({**action, "thought": "why"}, schema) is None


@pytest.mark.parametrize("shape", _SHAPES)
@pytest.mark.parametrize("phase", ["ACTIVE", "PLAN", "AGENT"])
def test_the_coding_agent_may_not(phase: str, shape: str) -> None:
    schema = _schema(phase, shape)
    note = {"type": "progress", "note": "Looking."}
    assert schema_problem(note, schema) is not None
    assert schema_problem({**note, "thought": "why"}, schema) is None


def test_a_narrower_schema_for_another_try_does_not_ask_for_it_either() -> None:
    incomplete: dict[str, object] = {"type": "answer"}
    driver = narrow_schema_for_type(controller_response_schema(phase="DRIVER"), incomplete)
    coding = narrow_schema_for_type(controller_response_schema(phase="ACTIVE"), incomplete)
    assert driver is not None and driver["required"] == ["type", "answer"]
    assert coding is not None and coding["required"] == ["type", "thought", "answer"]
    # A schema with no list of its own, such as a union, is narrowed as before.
    union = narrow_schema_for_type(
        controller_response_schema(phase="ACTIVE", anyof=True), incomplete)
    assert union is not None and union["required"] == ["type", "thought", "answer"]


def test_a_past_action_without_a_thought_can_be_sent_again() -> None:
    schema = controller_response_schema(
        phase="DRIVER", allowed_types=["answer"], anyof=True)  # the last step: no tools
    actions = native_actions(schema, "controller")
    assert actions.encode_action(_ACTIONS[1]) is not None


def test_a_strict_reply_with_an_empty_thought_reads_as_one_without() -> None:
    """The ChatGPT plan has to send every field, so one it leaves out arrives as null."""
    codec = encode_strict_schema(controller_response_schema(phase="DRIVER"))
    required = cast(list[str], codec.schema["required"])
    assert "thought" in required
    said = {**dict.fromkeys(required), **_ACTIONS[0]}
    assert codec.decode(said) == _ACTIONS[0]


@pytest.mark.asyncio
async def test_an_action_without_a_thought_is_carried_out(tmp_path: Path) -> None:
    engine = _Engine([_ACTIONS[1], _ACTIONS[0]], _Transport("done"))
    ctrl, store, tid = _driver(tmp_path, engine)
    await ctrl.handle_message(tid, _WORDS, channel_id=f"chat:{tid}")
    assert len(engine.seen) == 2
    thread = store.get_thread(tid)
    assert thread is not None and thread.messages[-1].content == "Nothing is running."
