import asyncio
from collections.abc import Collection
from pathlib import Path

from agentd.chat.models import ChatMessage
from agentd.chat.storage import ChatThreadStore
from agentd.chat_history.tool_source import (
    CHAT_HISTORY_TOOLS,
    ChatHistoryToolSource,
)
from agentd.tools.registry import ToolOutput


def _store(tmp_path: Path) -> ChatThreadStore:
    return ChatThreadStore(tmp_path / "chat.sqlite3")


def _say(store: ChatThreadStore, tid: str, role: str, content: str, **meta: object) -> None:
    store.append_message(tid, ChatMessage(role=role, content=content, metadata=meta))  # type: ignore[arg-type]


def _source(store: ChatThreadStore, me: str = "", active: Collection[str] = (),
            anchor: str | None = None,
            progress: dict[str, object] | None = None) -> ChatHistoryToolSource:
    return ChatHistoryToolSource(store, "/ws", me, active_turns=lambda: active,
                                 anchor=lambda _t: anchor, progress=lambda _t: progress)


def _run(src: ChatHistoryToolSource, tool: str, **args: object) -> ToolOutput:
    return asyncio.run(src.execute(tool, args))


def test_definitions_are_four_untrusted_tools(tmp_path: Path) -> None:
    src = _source(_store(tmp_path))
    assert tuple(d.name for d in src.definitions()) == CHAT_HISTORY_TOOLS
    assert CHAT_HISTORY_TOOLS == ("list_chats", "search_chats", "chat_summary", "read_chat")
    assert all(d.output_trust == "untrusted" for d in src.definitions())
    assert src.owns("read_chat")
    assert not src.owns("read_file")


def test_list_then_summary_then_read(tmp_path: Path) -> None:
    store = _store(tmp_path)
    t = store.create_thread("/ws", "Auth work")
    _say(store, t.thread_id, "user", "add rate limiting")
    _say(store, t.thread_id, "agent", "done")
    src = _source(store, active={t.thread_id}, progress={"doing": "tests"})
    listed = _run(src, "list_chats")
    assert not listed.is_error
    assert listed.output.startswith(f"{t.thread_id} | Auth work | working | 2 messages | ")
    summary = _run(src, "chat_summary", chat_id=t.thread_id).output
    assert summary.splitlines()[0] == "Auth work (working)"
    assert "Running now:" in summary
    page = _run(src, "read_chat", chat_id=t.thread_id, limit=1).output
    assert page.splitlines()[0] == "Auth work: messages newest first"
    assert "#1 agent" in page
    assert page.endswith("Older messages: call read_chat with before=1.")
    older = _run(src, "read_chat", chat_id=t.thread_id, before=1).output
    assert "#0 user" in older
    assert "add rate limiting" in older
    assert "Older messages" not in older


def test_waiting_chat_names_its_cards_and_search_formats_a_hit(tmp_path: Path) -> None:
    from agentd.chat.models import PendingGate

    store = _store(tmp_path)
    t = store.create_thread("/ws", "Deploy")
    _say(store, t.thread_id, "user", "ship the release")
    _say(store, t.thread_id, "agent", "", tool_events=[{"id": "1"}])
    store.add_controller_gate(t.thread_id, PendingGate(gate_id="g1", kind="command", payload={}))
    src = _source(store)
    listed = _run(src, "list_chats").output
    assert f"{t.thread_id} | Deploy | waiting (command) | 1 messages | " in listed
    hit = _run(src, "search_chats", query="release").output
    assert hit.startswith(f"{t.thread_id} | Deploy | #0 user | ")
    assert hit.endswith("| ship the release")
    assert "1 tool calls omitted." in _run(src, "read_chat", chat_id=t.thread_id).output


def test_empty_project_and_no_hits(tmp_path: Path) -> None:
    src = _source(_store(tmp_path))
    assert _run(src, "list_chats").output == "No other chats in this project."
    assert _run(src, "search_chats", query="zzz").output == 'No chat in this project matches "zzz".'


def test_list_says_how_many_chats_were_left_out(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for n in range(3):
        store.create_thread("/ws", f"c{n}")
    out = _run(_source(store), "list_chats", limit=2).output
    assert out.endswith("\n1 more chats not shown. Call list_chats with offset=2.")


def test_refuses_other_workspace_unknown_and_own_chat(tmp_path: Path) -> None:
    store = _store(tmp_path)
    foreign = store.create_thread("/elsewhere", "X")
    me = store.create_thread("/ws", "Me")
    src = _source(store, me=me.thread_id)
    for chat_id in (foreign.thread_id, "nope"):
        for tool in ("read_chat", "chat_summary"):
            out = _run(src, tool, chat_id=chat_id)
            assert out.is_error
            assert out.output == (
                f"Error: no chat with id '{chat_id}' in this project. Use list_chats to see them.")
    own = _run(src, "chat_summary", chat_id=me.thread_id)
    assert own.is_error
    assert own.output == "Error: that is this conversation; its content is already in your context."


def test_bad_arguments_are_clear_errors(tmp_path: Path) -> None:
    store = _store(tmp_path)
    t = store.create_thread("/ws", "A")
    src = _source(store)
    blank = _run(src, "search_chats", query="  ")
    assert blank.is_error
    assert blank.output == "Error: query is empty."
    assert _run(src, "search_chats").output == "Error: query is empty."
    bad = _run(src, "read_chat", chat_id=t.thread_id, before="x")
    assert bad.is_error
    assert bad.output == "Error: before must be a whole number."
    assert _run(src, "list_chats", limit=True).output == "Error: limit must be a whole number."
    assert _run(src, "nope").is_error


def test_every_result_stays_within_4000_characters(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for _ in range(49):
        quiet = store.create_thread("/ws", "T" * 300)
        _say(store, quiet.thread_id, "user", "needle " + "y" * 5_000)
    t = store.create_thread("/ws", "T" * 300)
    for _ in range(20):
        _say(store, t.thread_id, "user", "needle " + "y" * 5_000)
    _say(store, t.thread_id, "user", "needle " + "y" * 200_000)
    src = _source(store, anchor="a" * 50_000)
    outputs = [
        _run(src, "list_chats", limit=50),
        _run(src, "search_chats", query="needle", limit=20),
        _run(src, "chat_summary", chat_id=t.thread_id),
        _run(src, "read_chat", chat_id=t.thread_id, limit=20),
    ]
    assert all(not o.is_error for o in outputs)
    assert all(len(o.output) <= 4000 for o in outputs)


def _ids(output: str) -> list[str]:
    return [line.split(" | ")[0] for line in output.splitlines() if line.startswith("chat-")]


def test_a_long_list_is_cut_at_whole_rows_and_pages_by_offset(tmp_path: Path) -> None:
    store = _store(tmp_path)
    ids = {store.create_thread("/ws", "T" * 300).thread_id for _ in range(50)}
    src = _source(store)
    seen: list[str] = []
    offset = 0
    for _ in range(20):
        out = _run(src, "list_chats", limit=50, offset=offset).output
        assert len(out) <= 4000
        rows = _ids(out)
        assert rows, out
        seen.extend(rows)
        last = out.splitlines()[-1]
        if not last.endswith(f"offset={offset + len(rows)}."):
            break
        offset += len(rows)
    assert len(seen) == 50
    assert set(seen) == ids


def test_a_page_of_long_messages_keeps_whole_lines_and_a_cursor_that_skips_nothing(
        tmp_path: Path) -> None:
    store = _store(tmp_path)
    t = store.create_thread("/ws", "Long")
    for n in range(12):
        _say(store, t.thread_id, "user", f"m{n} " + "w" * 900)
    src = _source(store)
    seen: list[int] = []
    before: int | None = None
    for _ in range(20):
        args: dict[str, object] = {"chat_id": t.thread_id}
        if before is not None:
            args["before"] = before
        out = _run(src, "read_chat", **args).output
        assert len(out) <= 4000
        lines = out.splitlines()
        rows = [line for line in lines if line.startswith("#")]
        assert rows, out
        assert all(line.endswith("more characters]") for line in rows)  # none cut mid-line
        seen.extend(int(line.split(" ")[0][1:]) for line in rows)
        if not lines[-1].startswith("Older messages: call read_chat with before="):
            break
        before = int(lines[-1].rsplit("=", 1)[1].rstrip("."))
    assert seen == list(range(11, -1, -1))


def test_search_results_are_cut_at_whole_hits(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for _ in range(20):
        t = store.create_thread("/ws", "T" * 300)
        _say(store, t.thread_id, "user", "needle " + "y" * 500)
    out = _run(_source(store), "search_chats", query="needle", limit=20).output
    assert len(out) <= 4000
    lines = out.splitlines()
    assert lines[-1] == "More matches not shown; narrow the search."
    assert all(line.startswith("chat-") and line.endswith("…") for line in lines[:-1])


def test_idle_chat_shows_how_its_last_turn_ended(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from agentd.chat.models import LastTurn

    store = _store(tmp_path)
    t = store.create_thread("/ws", "Deploy")
    _say(store, t.thread_id, "user", "ship it")
    now = datetime.now(UTC)
    store.set_last_turn(t.thread_id, LastTurn(outcome="failed", started_at=now, ended_at=now))
    src = _source(store)
    assert f"{t.thread_id} | Deploy | idle, last turn failed | 1 messages | " in _run(
        src, "list_chats").output
    summary = _run(src, "chat_summary", chat_id=t.thread_id).output
    assert summary.splitlines()[0] == "Deploy (idle, last turn failed)"
    working = _source(store, active={t.thread_id})
    assert "| Deploy | working | " in _run(working, "list_chats").output
