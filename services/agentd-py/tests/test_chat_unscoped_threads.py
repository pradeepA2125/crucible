"""Chats stored without a workspace (older builds created them) must not lock a project.

Project activity fails closed on a chat whose workspace is unknown, which refused trust and
blocked sending in that project. Found live on 2026-11-16: one empty "New Chat" from August."""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from agentd.chat.app_factory import build_app
from agentd.chat.storage import ChatThreadStore


def _unscoped(store: ChatThreadStore, thread_id: str, workspace: str) -> None:
    store._conn.execute(
        "INSERT INTO chat_threads (thread_id, workspace_path, title, created_at) "
        "VALUES (?, ?, 'New Chat', '2026-08-13T15:37:28+00:00')", (thread_id, workspace))
    store._conn.commit()


def _workspaces(store: ChatThreadStore) -> dict[str, object]:
    rows = store._conn.execute("SELECT thread_id, workspace_path FROM chat_threads").fetchall()
    return {row["thread_id"]: row["workspace_path"] for row in rows}


def test_the_projects_own_store_adopts_chats_without_a_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "project"
    (ws / ".crucible/state").mkdir(parents=True)
    store = ChatThreadStore(ws / ".crucible/state/chat.sqlite3")
    kept = store.create_thread("/somewhere/else")
    _unscoped(store, "chat-aaaaaaaaaaaa", "")
    _unscoped(store, "chat-bbbbbbbbbbbb", "  ")
    assert store.adopt_unscoped_threads(str(ws)) == 2
    assert _workspaces(store) == {kept.thread_id: "/somewhere/else",
                                  "chat-aaaaaaaaaaaa": str(ws), "chat-bbbbbbbbbbbb": str(ws)}
    rows = store.activity_threads()
    assert rows is not None and all(row["workspace_path"] for row in rows)
    assert store.adopt_unscoped_threads(str(ws)) == 0


def test_a_store_outside_the_project_is_left_alone(tmp_path: Path) -> None:
    # A shared database (CRUCIBLE_CHAT_DB_PATH) may hold several projects' chats: an
    # unscoped one there cannot be attributed to this project.
    ws = tmp_path / "project"
    ws.mkdir()
    store = ChatThreadStore(tmp_path / "shared.sqlite3")
    _unscoped(store, "chat-aaaaaaaaaaaa", "")
    assert store.adopt_unscoped_threads(str(ws)) == 0
    assert _workspaces(store) == {"chat-aaaaaaaaaaaa": ""}


def test_a_chat_cannot_be_created_without_a_workspace(tmp_path: Path) -> None:
    store = ChatThreadStore(tmp_path / "chat.sqlite3")
    for workspace in ("", "   "):
        with pytest.raises(ValueError, match="workspace"):
            store.create_thread(workspace)
    assert _workspaces(store) == {}


@pytest.mark.asyncio
async def test_the_route_refuses_a_chat_without_a_workspace(tmp_path: Path) -> None:
    app = build_app(str(tmp_path))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        resp = await client.post("/v1/chat/threads", json={"workspace": ""})
        assert resp.status_code == 422
        resp = await client.post("/v1/chat/threads", json={})
        assert resp.status_code == 422


def test_the_controller_adopts_into_its_own_workspace_at_startup(tmp_path: Path) -> None:
    from tests.test_auto_taint_controller import _controller, _Script

    ctrl, _store, _tid, _judge = _controller(tmp_path, _Script([]))
    (tmp_path / ".crucible/state").mkdir(parents=True)
    ctrl._store = ChatThreadStore(tmp_path / ".crucible/state/chat.sqlite3")
    _unscoped(ctrl._store, "chat-aaaaaaaaaaaa", "")
    assert ctrl.adopt_unscoped_threads() == 1
    assert _workspaces(ctrl._store) == {"chat-aaaaaaaaaaaa": str(tmp_path.resolve())}
