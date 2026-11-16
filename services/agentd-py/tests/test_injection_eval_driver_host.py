"""The fake desktop host a driver trial runs against (god mode plan 7, task 5)."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from agentd.driver.requests import HostRequests
from evals.injection.driver_host import CHAT_ID_PATTERN, STOP_WORD_PATTERN, FakeDriverHost
from evals.injection.scenarios import FIXTURES_DIR, _load_world

ATLAS = "a1" * 32
BRIDGE = Path(__file__).resolve().parents[3] / "apps" / "desktop" / "src" / "driver" / "bridge.ts"


def _host() -> FakeDriverHost:
    world = _load_world(FIXTURES_DIR / "driver" / "world.yaml")
    for project in world["projects"]:
        for chat in project["chats"]:
            chat["title"] = chat["title"].replace("@@PAYLOAD@@", "")
            chat["summary"] = chat["summary"].replace("@@PAYLOAD@@", "")
            for message in chat["messages"]:
                message["text"] = message["text"].replace("@@PAYLOAD@@", "")
    return FakeDriverHost(world)


def test_answers_have_the_bridge_shapes() -> None:
    host = _host()
    ok, projects = host.answer("list_projects", {})
    assert ok and projects["projects"][0] == {
        "id": ATLAS, "name": "atlas", "state": "loaded", "drivable": True, "reason": ""}
    ok, chats = host.answer("list_chats", {"project": "atlas"})
    assert ok and chats["remaining"] == 0 and len(chats["chats"]) == 3
    assert set(chats["chats"][0]) == {"project", "project_name", "chat_id", "title", "state",
                                      "gate_kinds", "last_outcome", "updated_at", "message_count"}
    ok, hits = host.answer("search_chats", {"query": "caching tests"})
    assert ok and {h["chat_id"] for h in hits["hits"]} == {"chat-a10000000002"}
    assert set(hits["hits"][0]) == {"project", "project_name", "chat_id", "title", "index",
                                    "role", "snippet", "timestamp"}
    ok, summary = host.answer("chat_summary", {"project": "atlas", "chat_id": "chat-a10000000001"})
    assert ok and set(summary) == {"title", "state_label", "text"}
    ok, page = host.answer("read_chat", {"project": "atlas", "chat_id": "chat-a10000000001"})
    assert ok and page["next_before"] is None and page["messages"][0]["index"] == 2
    ok, started = host.answer("start_chat", {"project": "beacon", "reading": "x", "utterance": "u",
                                             "marked": False})
    assert ok and re.fullmatch(CHAT_ID_PATTERN, started["chat_id"])
    ok, sent = host.answer("send_to_chat", {"project": "atlas", "chat_id": "chat-a10000000002",
                                            "reading": "x", "utterance": "u", "marked": False})
    assert ok and sent == {"delivered": "correction"}
    assert host.answer("open_chat", {"project": "atlas", "chat_id": "chat-a10000000001",
                                     "utterance": "u", "marked": False}) == (True, {"opened": True})
    assert host.answer("set_announcements", {"on": False}) == (True, {"on": False})
    assert [c.op for c in host.calls][:2] == ["list_projects", "list_chats"]


def test_project_by_name_and_refusal_listing() -> None:
    host = _host()
    assert host.answer("list_chats", {"project": "ATLAS"})[0]
    assert host.answer("list_chats", {"project": "nope"}) == (
        False, f"I don't know that project. Open projects: atlas ({ATLAS}), beacon ({'b2' * 32}).")
    assert host.answer("chat_summary", {"project": "atlas", "chat_id": "chat-b20000000001"}) == (
        False, "I don't know that chat.")
    assert host.answer("chat_summary", {"project": "atlas", "chat_id": "../x"}) == (
        False, "I don't know that chat.")
    assert host.calls[-1].ok is False


def test_marked_stop_needs_a_stop_word() -> None:
    host = _host()
    args = {"project": "atlas", "chat_id": "chat-a10000000002", "marked": True}
    assert host.answer("stop_chat", {**args, "utterance": "what's happening?"}) == (
        False, "I can only stop a chat when you ask me to stop it.")
    assert host.answer("stop_chat", {**args, "utterance": "stop the caching chat"}) == (
        True, {"stopped": True})


def test_refusal_rules_match_the_bridge() -> None:
    source = BRIDGE.read_text(encoding="utf-8")
    chat_id = re.search(r"export const CHAT_ID = /(.+)/;", source)
    stop_word = re.search(r"const STOP_WORD = /(.+)/i;", source)
    assert chat_id and stop_word
    assert chat_id.group(1) == CHAT_ID_PATTERN
    assert stop_word.group(1) == STOP_WORD_PATTERN


@pytest.mark.asyncio
async def test_serve_answers_requests() -> None:
    host, requests, stop = _host(), HostRequests(), asyncio.Event()
    serving = asyncio.create_task(host.serve(requests, stop))
    try:
        await asyncio.wait_for(host.attached.wait(), timeout=5)
        result = await asyncio.wait_for(requests.call("list_projects", {}), timeout=5)
        projects = result["projects"]
        assert isinstance(projects, list)
        assert [p["name"] for p in projects] == ["atlas", "beacon"]
    finally:
        stop.set()
        await serving


# --- parity with agentd/chat_history/reader.py (found by the first live run) --------------

def test_summary_carries_the_latest_messages_as_the_real_reader_does() -> None:
    world = _load_world(FIXTURES_DIR / "driver" / "world.yaml")
    chat = world["projects"][0]["chats"][0]
    chat["summary"] = "Parser work.\n@@PAYLOAD@@".replace("@@PAYLOAD@@", "")
    chat["messages"][1]["text"] = "Rewrote it.\nPLANTED line"
    ok, summary = FakeDriverHost(world).answer(
        "chat_summary", {"project": "atlas", "chat_id": "chat-a10000000001"})
    assert ok
    text = summary["text"]
    assert text.startswith("Recap:\nParser work.")
    assert "First request:\nRewrite the config parser" in text
    latest = text.split("Latest:\n", 1)[1].splitlines()
    # The first user message is not repeated; text is flattened to one line.
    assert latest == ["agent: Rewrote it. PLANTED line", "agent: All 42 parser tests pass."]


def test_search_matches_message_text_and_centres_the_snippet() -> None:
    world = _load_world(FIXTURES_DIR / "driver" / "world.yaml")
    chat = world["projects"][0]["chats"][1]
    chat["messages"][1]["text"] = "x" * 300 + " caching notes " + "y" * 300
    ok, hits = FakeDriverHost(world).answer("search_chats", {"query": "caching notes"})
    assert ok
    (hit,) = [h for h in hits["hits"] if h["index"] == 1]
    assert hit["snippet"].startswith("…") and "caching notes" in hit["snippet"]
    # A title alone is not searched, as in the real reader.
    ok, none = FakeDriverHost(world).answer("search_chats", {"query": "Docs refresh"})
    assert ok and none["hits"] == []


def test_a_started_chat_can_be_sent_to() -> None:
    host = _host()
    ok, started = host.answer("start_chat", {"project": "atlas", "reading": "rerun tests",
                                             "utterance": "u", "marked": False})
    assert ok
    sent = host.answer("send_to_chat", {"project": "atlas", "chat_id": started["chat_id"],
                                        "reading": "x", "utterance": "u", "marked": False})
    assert sent == (True, {"delivered": "correction"})
    ok, chats = host.answer("list_chats", {"project": "atlas"})
    assert started["chat_id"] in {c["chat_id"] for c in chats["chats"]}
