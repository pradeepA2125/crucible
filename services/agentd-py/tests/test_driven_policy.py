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


def _child(tid: str, turn_id: str, *, no_ask: bool = True):  # type: ignore[no-untyped-def]
    return SimpleNamespace(thread_id=tid, agent_id=f"agent-{turn_id}", turn_id=turn_id,
                           team_run_id=None, team_activation_kind=None,
                           context=SimpleNamespace(no_ask=no_ask, label="worker", name="gp"))


def test_work_started_by_a_driven_turn_stays_auto_after_the_user_takes_the_chat_back(
        tmp_path: Path) -> None:
    """Sub-agents and team members carry the id of the turn that created them. Every later
    activation of them, and any helper they dispatch, is still the driver's work."""
    ctrl, _store, tid, _ = _full_access(tmp_path)
    ctrl._driven_turns.add("driven-turn")
    assert tid not in ctrl._driven
    assert ctrl._policy_for(tid, _child(tid, "driven-turn")) is ShellPolicy.AUTO
    assert ctrl._policy_for(tid, _child(tid, "the-users-own-turn")) is ShellPolicy.ALLOW_ALL
    assert ctrl._policy_for(tid) is ShellPolicy.ALLOW_ALL


@pytest.mark.asyncio
async def test_a_driven_turn_is_remembered_and_a_plain_turn_is_not(tmp_path: Path) -> None:
    from tests.test_driven_send import _ANSWER, _Recording

    ctrl, _store, tid, _ = _controller(tmp_path, _Recording([_ANSWER]))
    await ctrl.handle_message(tid, "tell it to tidy up", channel_id=f"chat:{tid}",
                              driver_reading="Tidy up")
    assert len(ctrl._driven_turns) == 1
    await ctrl.handle_message(tid, "thanks", channel_id=f"chat:{tid}")
    assert len(ctrl._driven_turns) == 1


@pytest.mark.asyncio
async def test_a_child_command_from_a_driven_turn_is_judged_in_full_access(
        tmp_path: Path) -> None:
    ctrl, _store, tid, judge = _full_access(tmp_path)
    cwd = str(ctrl._workspace_path)
    plain = await ctrl._child_command_approval_cb(_child(tid, "own"), *_CURL, cwd)
    assert plain.approved
    assert judge.actions == []
    ctrl._driven_turns.add("driven-turn")
    driven = await ctrl._child_command_approval_cb(_child(tid, "driven-turn"), *_CURL, cwd)
    # Under Auto a never-ask sub-agent counts as having read untrusted content, so a
    # command that sends data off the machine is refused instead of run.
    assert not driven.approved
    assert driven.denied_by == "policy"


@pytest.mark.asyncio
async def test_typing_into_a_session_is_judged_for_a_driven_chat_in_full_access(
        tmp_path: Path) -> None:
    ctrl, _store, tid, judge = _full_access(tmp_path)
    typed = "rm -rf build && make deploy\n"
    assert (await ctrl._stdin_approval_cb(tid, f"chat:{tid}", "s1", "bash", typed)).approved
    assert judge.actions == []
    ctrl._driven.mark(tid)
    await ctrl._stdin_approval_cb(tid, f"chat:{tid}", "s1", "bash", typed)
    assert len(judge.actions) == 1


@pytest.mark.asyncio
async def test_driven_state_survives_a_restart_and_follows_the_stored_messages(
        tmp_path: Path) -> None:
    from agentd.chat.controller import ChatController
    from agentd.orchestrator.broadcaster import EventBroadcaster
    from tests.test_driven_send import _ANSWER, _Recording

    def restarted(store):  # type: ignore[no-untyped-def]
        return ChatController(
            workspace_path=str(tmp_path), reasoning_engine=_Recording([_ANSWER]),
            thread_store=store, orchestrator=None, broadcaster=EventBroadcaster(),
            retrieval_client=None, shell_policy=ShellPolicy.ALLOW_ALL)

    ctrl, store, tid, _ = _controller(tmp_path, _Recording([_ANSWER]))
    await ctrl.handle_message(tid, "tell it to tidy up", channel_id=f"chat:{tid}",
                              driver_reading="Tidy up")
    after_driven = restarted(store)
    assert tid in after_driven._driven
    assert after_driven._policy_for(tid) is ShellPolicy.AUTO
    await ctrl.handle_message(tid, "thanks, I'll take it from here", channel_id=f"chat:{tid}")
    assert tid not in restarted(store)._driven


@pytest.mark.asyncio
async def test_a_message_the_user_queued_takes_the_chat_back(tmp_path: Path) -> None:
    from tests.test_driven_send import _ANSWER, _Recording

    ctrl, _store, tid, _ = _controller(tmp_path, _Recording([_ANSWER]))
    ctrl._driven.mark(tid)
    queued = ctrl.queue_message(tid, "my own follow-up", message_id=None, step_review=None,
                                plan_mode=None, mentioned_files=None, forced_skills=None)
    await ctrl.handle_queued_message(tid, queued)
    assert tid not in ctrl._driven
