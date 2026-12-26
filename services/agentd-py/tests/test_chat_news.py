"""God mode knows when a chat it sent work to finishes: it says what came out, remembers it, and
goes by how the chat stands now instead of by what it said earlier."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from agentd.chat.controller import turn_starts_tainted
from agentd.chat.models import ChatMessage, ChatThread
from agentd.chat.voice_agent import VoiceAgentUnavailable, VoiceContext
from agentd.chat_history.reader import last_answer
from agentd.driver.chat_news import (
    ChatStatus,
    chats_for_voice,
    news_message,
)
from agentd.driver.requests import HostRequests
from agentd.driver.routes import build_driver_router
from agentd.driver.shared_memory import conversation_for_voice, since_last_request
from tests.test_driver_mode import _driver, _Recording

RESULT = {"project": "orchard", "title": "Review", "request": "review it", "answer": "Three gaps."}


class _Voice:
    def __init__(self, says: str = "The orchard review is done: three gaps.") -> None:
        self.says = says
        self.asked: list[dict[str, object]] = []
        self.ctx: VoiceContext | None = None

    async def tell(self, thread_id: str, system: str, payload: dict[str, object]) -> str:
        self.asked.append(payload)
        if not self.says:
            raise VoiceAgentUnavailable("no provider is configured")
        return self.says


def _god_mode(tmp_path: Path, says: str = "The orchard review is done: three gaps."):  # type: ignore[no-untyped-def]
    controller, *_ = _driver(tmp_path, _Recording([]), HostRequests())
    controller._voice = _Voice(says)
    app = FastAPI()
    app.include_router(build_driver_router(
        controller.driver_requests, controller._store, controller._workspace_path,
        teller=controller))
    return controller, app


async def _post(app: FastAPI, path: str, body: object) -> tuple[int, dict]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        response = await client.post(f"/v1/driver{path}", json=body)
    return response.status_code, response.json()


async def _messages(controller, app: FastAPI) -> list[ChatMessage]:  # type: ignore[no-untyped-def]
    _, thread = await _post(app, "/thread", None)
    return controller._store.get_thread(thread["thread_id"]).messages


@pytest.mark.asyncio
async def test_a_result_is_put_into_words_and_remembered_as_others_text(tmp_path: Path) -> None:
    controller, app = _god_mode(tmp_path)
    status, body = await _post(app, "/news", {
        "results": [RESULT], "plain": "orchard finished.", "others": "site is waiting."})
    assert (status, body) == (
        200, {"say": "The orchard review is done: three gaps. site is waiting."})
    assert controller._voice.asked == [{"chats": [RESULT]}]
    messages = await _messages(controller, app)
    assert [m.metadata["chat_news"] for m in messages] == ["result", "status"]
    voice = conversation_for_voice(messages)
    assert [each["role"] for each in voice] == ["you, from a chat", "you"]
    assert "agent-content" in voice[0]["text"] and "agent-content" not in voice[1]["text"]
    assert controller._driver_has_read_content(controller._store.list_threads(
        controller._workspace_path)[0].thread_id)


@pytest.mark.asyncio
async def test_without_a_model_the_apps_own_sentence_is_told(tmp_path: Path) -> None:
    controller, app = _god_mode(tmp_path, says="")
    _, body = await _post(app, "/news", {"results": [RESULT], "plain": "orchard finished."})
    assert body == {"say": "orchard finished."}
    (message,) = await _messages(controller, app)
    assert message.metadata["chat_news"] == "status"


@pytest.mark.asyncio
async def test_nothing_to_tell_asks_no_model_and_stores_nothing(tmp_path: Path) -> None:
    controller, app = _god_mode(tmp_path)
    assert await _post(app, "/news", {}) == (200, {"say": ""})
    assert controller._voice.asked == [] and await _messages(controller, app) == []


@pytest.mark.asyncio
async def test_a_malformed_report_is_refused(tmp_path: Path) -> None:
    _, app = _god_mode(tmp_path)
    assert (await _post(app, "/news", {"results": [{"project": "x"}]}))[0] == 422
    assert (await _post(app, "/chats", {"chats": [
        {"project": "x", "title": "t", "state": "asleep"}]}))[0] == 422


def test_the_driver_hears_the_news_with_the_next_request_and_that_marks_the_turn() -> None:
    ended = [ChatMessage(role="user", content="review it", metadata={"voice": True})]
    told = since_last_request([*ended, news_message("Three gaps.", holds_answer=True)])
    assert "You told the user about a chat:" in told and "| Three gaps." in told
    assert turn_starts_tainted({"goal": "go on" + told})
    plain = since_last_request([*ended, news_message("orchard finished.", holds_answer=False)])
    assert "You: orchard finished." in plain
    assert not turn_starts_tainted({"goal": "go on" + plain})


def test_the_voice_reads_the_state_in_words() -> None:
    at = datetime(2026, 12, 26, 8, 10, tzinfo=UTC)
    assert [each["state"] for each in chats_for_voice([
        ChatStatus(project="p", title="t", state="completed", since=at),
        ChatStatus(project="p", title="t", state="working", since=at),
        ChatStatus(project="p", title="t", state="completed", since=at - timedelta(hours=3)),
        ChatStatus(project="p", title="t", state="waiting")], at + timedelta(minutes=4))] == [
        "finished 4 minutes ago", "still working, for 4 minutes", "finished 3 hours ago",
        "waiting for the user"]


@pytest.mark.asyncio
async def test_the_voice_gets_the_chats_as_last_reported(tmp_path: Path) -> None:
    controller, app = _god_mode(tmp_path)
    await _post(app, "/chats", {"chats": [
        {"project": "orchard", "title": "Review", "state": "completed",
         "since": datetime.now(UTC).isoformat()}]})
    seen: list[VoiceContext] = []

    async def decide(thread_id: str, ctx: VoiceContext) -> None:
        seen.append(ctx)
        raise VoiceAgentUnavailable("enough")

    controller._voice.decide = decide
    _, thread = await _post(app, "/thread", None)
    with pytest.raises(VoiceAgentUnavailable):
        await controller.voice_decide(thread["thread_id"], "Is it done?", 700, False)
    assert seen[0].chats == [
        {"project": "orchard", "chat": "Review", "state": "finished less than a minute ago"}]


def test_the_last_answer_is_whole_and_belongs_to_the_newest_request() -> None:
    long = "x" * 5000
    thread = ChatThread(thread_id="chat-000000000001", workspace_path="/w", title="t", messages=[
        ChatMessage(role="user", content="first"), ChatMessage(role="agent", content="one"),
        ChatMessage(role="user", content="second"), ChatMessage(role="agent", content=long)])
    assert last_answer(thread) == ("second", long)
    thread.messages.pop()
    assert last_answer(thread) == ("second", "")
