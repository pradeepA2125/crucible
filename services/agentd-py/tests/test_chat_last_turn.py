"""A chat records how its last turn ended (god mode plan 2, task 1)."""
from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentd.chat.models import LastTurn, NoticeRecord
from agentd.chat.storage import ChatThreadStore
from agentd.providers.plan_access import PlanUsageLimitReached
from tests.test_auto_taint_controller import _controller, _Script

_ANSWER = {"type": "answer", "thought": "t", "answer": "ok"}


class _Raises:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def create_controller_step(self, **_kwargs):  # type: ignore[no-untyped-def]
        raise self._exc


async def _turn(ctrl, tid: str) -> None:  # type: ignore[no-untyped-def]
    await ctrl.handle_message(tid, "go", channel_id=f"chat:{tid}")


@pytest.mark.asyncio
async def test_answer_records_completed_with_times(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))
    assert store.get_thread(tid).last_turn is None
    await _turn(ctrl, tid)
    last = store.get_thread(tid).last_turn
    assert last is not None
    assert last.outcome == "completed"
    assert last.started_at <= last.ended_at


@pytest.mark.asyncio
async def test_engine_error_records_failed(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Raises(RuntimeError("no content")))
    await _turn(ctrl, tid)
    assert store.get_thread(tid).last_turn.outcome == "failed"


@pytest.mark.asyncio
async def test_provider_access_stop_records_provider_stopped(tmp_path: Path) -> None:
    stop = PlanUsageLimitReached("limit reached", code="usage_limit_reached", status=429)
    ctrl, store, tid, _ = _controller(tmp_path, _Raises(stop))
    await _turn(ctrl, tid)
    assert store.get_thread(tid).last_turn.outcome == "provider_stopped"


@pytest.mark.asyncio
async def test_stop_records_stopped(tmp_path: Path) -> None:
    never = asyncio.Event()

    class _Slow:
        async def create_controller_step(self, **_kwargs):  # type: ignore[no-untyped-def]
            await never.wait()

    ctrl, store, tid, _ = _controller(tmp_path, _Slow())
    task = ctrl.launch_turn(tid, ctrl.handle_message(tid, "go", channel_id=f"chat:{tid}"))
    await asyncio.sleep(0.05)
    await ctrl.stop_turn(tid)
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert store.get_thread(tid).last_turn.outcome == "stopped"


@pytest.mark.asyncio
async def test_a_turn_that_ends_by_asking_records_nothing(tmp_path: Path) -> None:
    step = {"type": "clarify", "thought": "t", "question": "which module?",
            "options": ["src/tax.py", "src/taxutil.py"]}
    ctrl, store, tid, _ = _controller(tmp_path, _Script([step]))
    await _turn(ctrl, tid)
    thread = store.get_thread(tid)
    assert [g.kind for g in thread.pending_controller_gates] == ["clarify"]
    assert thread.last_turn is None


@pytest.mark.asyncio
async def test_a_turn_that_crashes_outside_the_loop_records_failed(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))

    async def boom() -> None:
        raise RuntimeError("before the loop")

    await ctrl.launch_turn(tid, boom(), channel_id=f"chat:{tid}")
    assert store.get_thread(tid).last_turn.outcome == "failed"
    assert tid not in ctrl._active_turns


def test_old_rows_and_bad_json_read_as_none(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "c.sqlite3")
    t = store.create_thread("/ws", "A")
    assert store.get_thread(t.thread_id).last_turn is None
    store._conn.execute("UPDATE chat_threads SET last_turn_json = ? WHERE thread_id = ?",
                        ("{not json", t.thread_id))
    store._conn.commit()
    assert store.get_thread(t.thread_id).last_turn is None
    assert store.list_threads("/ws")[0].last_turn is None


def test_set_last_turn_round_trips(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "c.sqlite3")
    t = store.create_thread("/ws", "A")
    now = datetime.now(UTC)
    store.set_last_turn(t.thread_id, LastTurn(outcome="failed", started_at=now, ended_at=now))
    assert store.get_thread(t.thread_id).last_turn == LastTurn(
        outcome="failed", started_at=now, ended_at=now)
    assert store.list_threads("/ws")[0].last_turn.outcome == "failed"


@pytest.mark.asyncio
async def test_a_running_turn_is_marked_so_a_killed_one_is_not_left_looking_finished(
        tmp_path: Path) -> None:
    never = asyncio.Event()

    class _Slow:
        async def create_controller_step(self, **_kwargs):  # type: ignore[no-untyped-def]
            await never.wait()

    ctrl, store, tid, _ = _controller(tmp_path, _Slow())
    now = datetime.now(UTC)
    store.set_last_turn(tid, LastTurn(outcome="completed", started_at=now, ended_at=now))
    task = ctrl.launch_turn(tid, ctrl.handle_message(tid, "go", channel_id=f"chat:{tid}"))
    await asyncio.sleep(0.05)
    assert store.get_thread(tid).last_turn.outcome == "running"
    # The process dies here: a fresh controller over the same store reconciles at startup.
    fresh, _, _, _ = _controller(tmp_path, _Script([_ANSWER]))
    fresh._store = store
    assert fresh.reconcile_interrupted_turns() == 1
    assert store.get_thread(tid).last_turn.outcome == "failed"
    assert fresh.reconcile_interrupted_turns() == 0
    await ctrl.stop_turn(tid)
    with contextlib.suppress(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_a_stop_before_the_loop_starts_records_stopped(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))
    now = datetime.now(UTC)
    store.set_last_turn(tid, LastTurn(outcome="completed", started_at=now, ended_at=now))

    async def stuck_before_the_loop() -> None:
        await asyncio.Event().wait()

    task = ctrl.launch_turn(tid, stuck_before_the_loop(), channel_id=f"chat:{tid}")
    await asyncio.sleep(0.02)
    assert await ctrl.stop_turn(tid)
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert store.get_thread(tid).last_turn.outcome == "stopped"


def _no_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    async def unsupported(*_args, **_kwargs):  # type: ignore[no-untyped-def]
        return SimpleNamespace(supported=False, reason="no vision")

    monkeypatch.setattr("agentd.providers.image_capabilities.resolve_image_capability",
                        unsupported)


@pytest.mark.asyncio
async def test_an_image_the_model_cannot_read_records_failed_before_the_loop(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_vision(monkeypatch)
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))
    monkeypatch.setattr(ctrl, "_message_image_refs", lambda *_a, **_k: [{"asset_id": "a"}])
    await _turn(ctrl, tid)
    assert store.get_thread(tid).last_turn.outcome == "failed"


@pytest.mark.asyncio
async def test_an_image_in_history_the_model_cannot_read_records_failed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_vision(monkeypatch)
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))
    seed = [{"role": "user", "content": "see this", "image_refs": [{"asset_id": "a"}]}]
    outcome = await ctrl._run_loop(tid, f"chat:{tid}", "go", seed_history=seed,
                                   step_review=None)
    assert outcome.kind == "answer"
    assert store.get_thread(tid).last_turn.outcome == "failed"


# --- which kind of turn ended (god mode plan 6, task 1) ---------------------------------

_CLARIFY = {"type": "clarify", "thought": "t", "question": "which module?",
            "options": ["src/tax.py", "src/taxutil.py"]}


@pytest.mark.asyncio
async def test_last_turn_records_user_turn_kind(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER]))
    await _turn(ctrl, tid)
    last = store.get_thread(tid).last_turn
    assert last.outcome == "completed"
    assert last.turn_kind == "user"


@pytest.mark.asyncio
async def test_last_turn_records_notice_turn_kind(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_ANSWER, _ANSWER]))
    await _turn(ctrl, tid)
    store.insert_notice(NoticeRecord(
        notice_id="n1", thread_id=tid, source_kind="agent", source_id="a1",
        kind="agent_finished",
        payload={"label": "x", "name": "explore", "status": "completed", "report": "ok",
                 "files_changed": []},
        delivery="wake", created_at=datetime.now(UTC)))
    await ctrl.handle_notices(tid)
    last = store.get_thread(tid).last_turn
    assert last.outcome == "completed"
    assert last.turn_kind == "notice"


@pytest.mark.asyncio
async def test_last_turn_records_continuation_kind(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([_CLARIFY, _ANSWER]))
    await _turn(ctrl, tid)
    await ctrl.resolve_clarify(tid, "src/tax.py", channel_id=f"chat:{tid}", goal="go")
    last = store.get_thread(tid).last_turn
    assert last.outcome == "completed"
    assert last.turn_kind == "continuation"


def test_old_last_turn_rows_read_without_kind(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "c.sqlite3")
    t = store.create_thread("/ws", "A")
    old = ('{"outcome": "completed", "started_at": "2026-11-15T09:00:00Z", '
           '"ended_at": "2026-11-15T09:01:00Z"}')
    store._conn.execute("UPDATE chat_threads SET last_turn_json = ? WHERE thread_id = ?",
                        (old, t.thread_id))
    store._conn.commit()
    last = store.get_thread(t.thread_id).last_turn
    assert last.outcome == "completed"
    assert last.turn_kind is None
