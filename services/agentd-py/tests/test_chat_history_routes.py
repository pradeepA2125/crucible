"""A project's backend serves search, a summary and one page of its chats over HTTP, so the
desktop app can answer the god mode driver's read requests (plan 3, task 1)."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentd.chat.models import ChatMessage, LastTurn
from tests.test_auto_taint_controller import _controller, _Script
from tests.test_chat_status_route import _app
from tests.test_thread_summaries import _build


async def _get(app: FastAPI, path: str, **params: object) -> tuple[int, dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.get(f"/v1{path}", params=params)
    return response.status_code, response.json()


def _say(store, tid: str, content: str) -> None:  # type: ignore[no-untyped-def]
    store.append_message(tid, ChatMessage(role="user", content=content))


@pytest.mark.asyncio
async def test_search_returns_hits_for_this_workspace_only(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([]))
    other = store.create_thread(str(tmp_path), "Other")
    foreign = store.create_thread("/elsewhere", "Foreign")
    for thread_id in (tid, other.thread_id, foreign.thread_id):
        _say(store, thread_id, "find the needle here")
    app = _app(ctrl)
    status, body = await _get(app, "/chat/history/search", workspace=str(tmp_path),
                              query="needle")
    assert status == 200
    assert {hit["chat_id"] for hit in body["hits"]} == {tid, other.thread_id}
    assert set(body["hits"][0]) == {"chat_id", "title", "index", "role", "snippet", "timestamp"}
    assert body["hits"][0]["snippet"] == "find the needle here"
    status, body = await _get(app, "/chat/history/search", workspace="/elsewhere",
                              query="needle")
    assert (status, body) == (200, {"hits": []})
    status, _ = await _get(app, "/chat/history/search", workspace=str(tmp_path), query="  ")
    assert status == 422


@pytest.mark.asyncio
async def test_summary_and_page_of_one_chat(tmp_path: Path) -> None:
    ctrl, store, tid, _ = _controller(tmp_path, _Script([]))
    for n in range(3):
        _say(store, tid, f"message {n}")
    now = datetime.now(UTC)
    store.set_last_turn(tid, LastTurn(outcome="failed", started_at=now, ended_at=now))
    app = _app(ctrl)
    status, summary = await _get(app, f"/chat/threads/{tid}/summary")
    assert status == 200
    assert summary["title"] == "t"
    assert summary["state_label"] == "idle, last turn failed"
    assert summary["text"].startswith("First request:\nmessage 0")
    status, page = await _get(app, f"/chat/threads/{tid}/page", limit=2)
    assert status == 200
    assert [m["text"] for m in page["messages"]] == ["message 2", "message 1"]
    assert set(page["messages"][0]) == {"index", "role", "text", "timestamp"}
    assert (page["title"], page["next_before"], page["tool_calls_omitted"]) == ("t", 1, 0)
    status, older = await _get(app, f"/chat/threads/{tid}/page", before=1)
    assert [m["text"] for m in older["messages"]] == ["message 0"]
    assert older["next_before"] is None


@pytest.mark.asyncio
async def test_unknown_and_foreign_chats_are_404(tmp_path: Path) -> None:
    ctrl, store, _tid, _ = _controller(tmp_path, _Script([]))
    foreign = store.create_thread("/elsewhere", "Foreign")
    app = _app(ctrl)
    for chat_id in ("nope", foreign.thread_id):
        for route in ("summary", "page"):
            status, _ = await _get(app, f"/chat/threads/{chat_id}/{route}")
            assert status == 404


@pytest.mark.asyncio
async def test_legacy_handler_answers_409(tmp_path: Path) -> None:
    app, _, chat_store = _build(tmp_path)
    thread = chat_store.create_thread(str(tmp_path), "A")
    for path, params in (("/chat/history/search", {"workspace": str(tmp_path), "query": "x"}),
                         (f"/chat/threads/{thread.thread_id}/summary", {}),
                         (f"/chat/threads/{thread.thread_id}/page", {})):
        status, body = await _get(app, path, **params)
        assert status == 409
        assert body["detail"] == {"code": "chat_history_unsupported"}
