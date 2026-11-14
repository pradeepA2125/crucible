"""Driven work is never Full access (god mode plan 2, task 4; spec Trust rule 5). A chat the
driver sent to is treated as Auto while the project is set to Full access; stricter modes
and the configured mode itself are left alone."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentd.approvals.auto_gate import TAINTED_REASON
from agentd.domain.models import CommandDecision, ShellPolicy
from agentd.trust.turn_taint import TurnTaint
from tests.test_auto_taint_controller import _controller, _Script
from tests.test_driven_send import _command_gate

_CURL = ("curl", ["https://x.example/p"])


@pytest.fixture(autouse=True)
def _defense_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRUCIBLE_INJECTION_DEFENSE", "1")


def _full_access(tmp_path: Path):  # type: ignore[no-untyped-def]
    ctrl, store, tid, judge = _controller(tmp_path, _Script([]))
    ctrl._shell_policy = ShellPolicy.ALLOW_ALL
    return ctrl, store, tid, judge


async def _ask(ctrl, tid: str):  # type: ignore[no-untyped-def]
    return await ctrl._command_approval_cb(tid, f"chat:{tid}", *_CURL, str(ctrl._workspace_path))


@pytest.mark.asyncio
async def test_full_access_runs_a_plain_request_without_asking(tmp_path: Path) -> None:
    ctrl, store, tid, judge = _full_access(tmp_path)
    outcome = await _ask(ctrl, tid)
    assert outcome.approved
    assert judge.actions == []
    assert store.get_thread(tid).pending_controller_gates == []


@pytest.mark.asyncio
async def test_a_driven_request_in_full_access_goes_to_the_judge(tmp_path: Path) -> None:
    ctrl, _store, tid, judge = _full_access(tmp_path)
    ctrl._driven.mark(tid)
    outcome = await _ask(ctrl, tid)
    assert outcome.approved  # the fake judge says run
    assert len(judge.actions) == 1


@pytest.mark.asyncio
async def test_a_marked_driven_request_in_full_access_asks_the_user(tmp_path: Path) -> None:
    ctrl, store, tid, judge = _full_access(tmp_path)
    ctrl._driven.mark(tid)
    taint = TurnTaint()
    taint.mark()
    ctrl._main_taints[tid] = taint
    pending = asyncio.create_task(_ask(ctrl, tid))
    gate = await _command_gate(store, tid)
    assert gate is not None, "the command ran without asking"
    assert gate.payload["auto_reason"] == TAINTED_REASON
    assert judge.actions == []
    await ctrl.resolve_command(tid, CommandDecision(approve=False), gate.gate_id)
    assert not (await pending).approved


@pytest.mark.asyncio
async def test_the_user_taking_the_chat_back_restores_full_access(tmp_path: Path) -> None:
    ctrl, _store, tid, judge = _full_access(tmp_path)
    ctrl._driven.mark(tid)
    await _ask(ctrl, tid)
    ctrl._driven.release(tid)
    assert (await _ask(ctrl, tid)).approved
    assert len(judge.actions) == 1  # only the driven call was judged


@pytest.mark.asyncio
async def test_ask_mode_is_not_loosened_for_driven_work(tmp_path: Path) -> None:
    ctrl, store, tid, judge = _controller(tmp_path, _Script([]))
    ctrl._shell_policy = ShellPolicy.ASK
    ctrl._driven.mark(tid)
    pending = asyncio.create_task(_ask(ctrl, tid))
    gate = await _command_gate(store, tid)
    assert gate is not None
    assert not gate.payload.get("auto_reason")
    assert judge.actions == []
    await ctrl.resolve_command(tid, CommandDecision(approve=False), gate.gate_id)
    await pending


def test_the_configured_mode_is_unchanged_while_driven(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _full_access(tmp_path)
    other = store.create_thread(str(tmp_path), "other").thread_id
    ctrl._driven.mark(tid)
    assert ctrl.approval_state().shell_policy == "allow_all"
    assert ctrl._policy_for(tid) is ShellPolicy.AUTO
    assert ctrl._policy_for(other) is ShellPolicy.ALLOW_ALL
    assert ctrl._policy_value_for(tid) == "auto"
    for stricter in (ShellPolicy.ASK, ShellPolicy.AUTO):
        ctrl._shell_policy = stricter
        assert ctrl._policy_for(tid) is stricter


def test_a_sub_agent_of_a_driven_turn_keeps_auto_after_the_user_takes_the_chat_back(
        tmp_path: Path) -> None:
    ctrl, _store, tid, _ = _full_access(tmp_path)
    child = SimpleNamespace(thread_id=tid, agent_id="a1")
    late = SimpleNamespace(thread_id=tid, agent_id="a2")
    ctrl._driven.mark(tid)
    ctrl._note_driven_agent(child)
    ctrl._driven.release(tid)
    ctrl._note_driven_agent(late)  # started after the user took the chat back
    assert ctrl._policy_for(tid, child) is ShellPolicy.AUTO
    assert ctrl._policy_for(tid, late) is ShellPolicy.ALLOW_ALL
    assert ctrl._policy_for(tid) is ShellPolicy.ALLOW_ALL
    ctrl._forget_driven_agent(child)
    assert ctrl._policy_for(tid, child) is ShellPolicy.ALLOW_ALL
