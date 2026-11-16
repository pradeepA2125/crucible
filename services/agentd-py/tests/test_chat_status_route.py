"""Every chat reports its last outcome and what it is doing (god mode plan 2, task 2)."""
from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentd.api.routes import build_router
from agentd.chat.models import ChatMessage, LastTurn
from agentd.chat.storage import ChatThreadStore
from agentd.chat_history.status import activity_line
from agentd.storage.in_memory import InMemoryTaskStore
from agentd.workspace.shadow import ShadowWorkspaceManager
from tests.test_auto_taint_controller import _controller, _Script
from tests.test_thread_summaries import _build

_BASE: dict[str, object] = {
    "phase": "ACTIVE", "started_at": "2026-11-14T10:00:00+00:00", "recent_tools": [],
    "todos": [], "waiting_on": [], "agents_running": 0}


def test_activity_line_priority() -> None:
    assert activity_line(None) == ""
    assert activity_line(_BASE) == "Thinking"
    one = {**_BASE, "recent_tools": [{"tool": "read_file", "path": "src/a.py"}]}
    assert activity_line(one) == "read_file src/a.py"
    tools = {**_BASE, "recent_tools": [{"tool": "read_file", "path": "src/a.py"},
                                       {"tool": "run_command"}]}
    assert activity_line(tools) == "run_command"
    todo = {**tools, "todos": [{"title": "Done thing", "status": "done"},
                               {"title": "Add rate limiting\nto the API", "status": "in_progress"}]}
    assert activity_line(todo) == "Add rate limiting to the API"
    assert activity_line({**todo, "waiting_on": ["command"]}) == "Waiting on a command card"
    assert activity_line({**todo, "waiting_on": ["command", "edit"]}) == "Waiting on 2 cards"


def test_activity_line_is_clipped_and_survives_odd_shapes() -> None:
    long = activity_line({**_BASE, "todos": [{"title": "x" * 300, "status": "in_progress"}]})
    assert len(long) == 120
    assert long.endswith("…")
    assert activity_line({"recent_tools": "nope", "todos": None, "waiting_on": 7}) == "Thinking"


def test_light_listing_skips_heavy_columns(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "c.sqlite3")
    t = store.create_thread("/ws", "A")
    store.set_controller_history(t.thread_id, [{"role": "user", "content": "x" * 1000}])
    store.append_message(t.thread_id, ChatMessage(role="user", content="hi"))
    now = datetime.now(UTC)
    store.set_last_turn(t.thread_id, LastTurn(outcome="failed", started_at=now, ended_at=now))
    light = store.list_threads("/ws", light=True)[0]
    assert light.controller_conversation_history is None
    assert [m.content for m in light.messages] == ["hi"]
    assert light.last_turn is not None
    assert store.list_threads("/ws")[0].controller_conversation_history is not None


def _app(ctrl) -> FastAPI:  # type: ignore[no-untyped-def]
    app = FastAPI()
    app.include_router(build_router(
        InMemoryTaskStore(), None, ShadowWorkspaceManager(Path(ctrl._workspace_path) / "sh"),
        None, ctrl))
    return app


async def _threads(app: FastAPI, workspace: str) -> list[dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get("/v1/chat/threads", params={"workspace": workspace})
    assert response.status_code == 200
    return response.json()["threads"]


@pytest.mark.asyncio
async def test_idle_chat_reports_its_last_outcome(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([]))
    now = datetime.now(UTC)
    store.set_last_turn(tid, LastTurn(outcome="failed", started_at=now, ended_at=now))
    (summary,) = await _threads(_app(ctrl), str(tmp_path))
    assert summary["last_turn"]["outcome"] == "failed"
    assert summary["turn_started_at"] is None
    assert summary["doing"] == ""


@pytest.mark.asyncio
async def test_thread_listing_carries_turn_kind(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([]))
    now = datetime.now(UTC)
    store.set_last_turn(tid, LastTurn(outcome="completed", started_at=now, ended_at=now,
                                      turn_kind="user"))
    (summary,) = await _threads(_app(ctrl), str(tmp_path))
    assert summary["last_turn"]["turn_kind"] == "user"


@pytest.mark.asyncio
async def test_running_chat_reports_when_it_started_and_what_it_is_doing(tmp_path: Path) -> None:
    never = asyncio.Event()

    class _Slow:
        async def create_controller_step(self, **_kwargs):  # type: ignore[no-untyped-def]
            await never.wait()

    ctrl, _store, tid, _ = _controller(tmp_path, _Slow())
    task = ctrl.launch_turn(tid, ctrl.handle_message(tid, "go", channel_id=f"chat:{tid}"))
    await asyncio.sleep(0.05)
    try:
        (summary,) = await _threads(_app(ctrl), str(tmp_path))
        assert summary["turn_active"] is True
        assert summary["doing"] == "Thinking"
        assert datetime.fromisoformat(summary["turn_started_at"]) <= datetime.now(UTC)
        assert summary["last_turn"] is None
    finally:
        await ctrl.stop_turn(tid)
        with contextlib.suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_legacy_handler_reports_empty_status(tmp_path: Path) -> None:
    app, _, chat_store = _build(tmp_path)
    chat_store.create_thread(str(tmp_path), "A")
    (summary,) = await _threads(app, str(tmp_path))
    assert (summary["last_turn"], summary["turn_started_at"], summary["doing"]) == (None, None, "")
