"""The god mode driver's chat tools (plan 3, task 4). They do no work themselves: each asks
the desktop app through the request queue. The user's words and the "has read chat content"
mark are attached here, never taken from the model."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

import pytest

from agentd.driver.requests import HostRequests
from agentd.driver.tool_source import DRIVER_TOOLS, DriverToolSource
from agentd.tools.registry import ToolOutput

_UTTERANCE = "tell crucible to run the tests"
_STAMP = "2026-11-14T10:00:00+00:00"


def _chat(n: int = 1, **over: object) -> dict[str, object]:
    return {"project": "p1", "project_name": "crucible", "chat_id": f"chat-{n}",
            "title": f"Chat {n}", "state": "idle", "gate_kinds": [], "last_outcome": None,
            "updated_at": _STAMP, "message_count": 3, **over}


_ANSWERS: dict[str, Callable[[dict], dict]] = {
    "list_projects": lambda a: {"projects": [
        {"id": "p1", "name": "crucible", "state": "loaded", "drivable": True, "reason": ""},
        {"id": "p2", "name": "docs", "state": "paused", "drivable": False,
         "reason": "opened by VS Code"}]},
    "list_chats": lambda a: {"remaining": 0, "chats": [
        _chat(1, state="waiting", gate_kinds=["command"]),
        _chat(2, last_outcome="failed"),
        _chat(3, state="working")]},
    "search_chats": lambda a: {"hits": [
        {"project": "p1", "project_name": "crucible", "chat_id": "chat-1", "title": "Chat 1",
         "index": 4, "role": "user", "snippet": "…the auth retry…", "timestamp": _STAMP}]},
    "chat_summary": lambda a: {"title": "Chat 1", "state_label": "working",
                               "text": "First request:\nfix auth"},
    "read_chat": lambda a: {"title": "Chat 1", "next_before": 3, "tool_calls_omitted": 2,
                            "messages": [{"index": 5, "role": "agent", "text": "done",
                                          "timestamp": _STAMP}]},
    "start_chat": lambda a: {"chat_id": "chat-9", "title": "Run pytest"},
    "send_to_chat": lambda a: {"delivered": "started"},
    "stop_chat": lambda a: {"stopped": True},
    "open_chat": lambda a: {"opened": True},
    "set_announcements": lambda a: {"on": a["on"]},
}


class _Host:
    """Stands in for the desktop app: answers each request from a table, records them."""

    def __init__(self, answers: dict[str, Callable[[dict], dict]] | None = None) -> None:
        self.requests = HostRequests()
        self.asked: list[tuple[str, dict]] = []
        self._answers = {**_ANSWERS, **(answers or {})}
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> _Host:
        await self.requests.take(0)
        self._task = asyncio.create_task(self._serve())
        return self

    async def __aexit__(self, *_exc: object) -> None:
        assert self._task is not None
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task

    async def _serve(self) -> None:
        while True:
            for request in await self.requests.take(1):
                self.asked.append((request.op, request.args))
                answer = self._answers[request.op](request.args)
                if "refuse" in answer:
                    self.requests.answer(request.id, ok=False, error=str(answer["refuse"]))
                else:
                    self.requests.answer(request.id, ok=True, result=answer)


def _source(host: _Host, *, utterance: str = _UTTERANCE, kind: str = "user",
            history: bool = False) -> DriverToolSource:
    return DriverToolSource(host.requests, utterance=lambda: utterance,
                            turn_kind=lambda: kind, history_read_content=lambda: history)


async def _run(src: DriverToolSource, tool: str, **args: object) -> ToolOutput:
    return await src.execute(tool, args)


@pytest.mark.asyncio
async def test_ten_untrusted_tools() -> None:
    async with _Host() as host:
        src = _source(host)
        assert tuple(d.name for d in src.definitions()) == DRIVER_TOOLS
        assert len(DRIVER_TOOLS) == 10
        assert all(d.output_trust == "untrusted" for d in src.definitions())
        assert src.owns("send_to_chat")
        assert not src.owns("read_file")
        assert (await _run(src, "read_file")).is_error


@pytest.mark.asyncio
async def test_listing_projects_and_chats_renders_rows_and_does_not_mark() -> None:
    async with _Host() as host:
        src = _source(host)
        projects = (await _run(src, "list_projects")).output
        assert projects.splitlines() == [
            "p1 | crucible | loaded | can be driven",
            "p2 | docs | paused | opened by VS Code"]
        chats = (await _run(src, "list_chats")).output
        assert chats.splitlines() == [
            f"crucible | chat-1 | Chat 1 | waiting (command) | 3 messages | {_STAMP}",
            f"crucible | chat-2 | Chat 2 | idle, last turn failed | 3 messages | {_STAMP}",
            f"crucible | chat-3 | Chat 3 | working | 3 messages | {_STAMP}"]
        assert host.asked[1] == ("list_chats", {"project": None, "limit": 20, "offset": 0})
        assert not src.marked


@pytest.mark.asyncio
async def test_empty_answers_read_plainly() -> None:
    empty = {"list_projects": lambda a: {"projects": []},
             "list_chats": lambda a: {"chats": [], "remaining": 0},
             "search_chats": lambda a: {"hits": []}}
    async with _Host(empty) as host:
        src = _source(host)
        assert (await _run(src, "list_projects")).output == "No projects are open."
        assert (await _run(src, "list_chats")).output == "No chats in the open projects."
        assert (await _run(src, "search_chats", query="zzz")).output == 'No chat matches "zzz".'


@pytest.mark.asyncio
async def test_paused_projects_nobody_listed_are_named_not_counted_as_empty() -> None:
    unchecked = [{"project": "p2", "project_name": "docs"},
                 {"project": "p3", "project_name": "site"}]
    note = ("Not checked, paused since before I last looked: docs, site. "
            "Call list_chats with that project to look inside; that starts it.")
    with_chats = {"list_chats": lambda a: {"remaining": 0, "unchecked": unchecked, "chats": [
        {"project_name": "crucible", "chat_id": "chat-1", "title": "Chat 1", "state": "idle",
         "gate_kinds": [], "last_outcome": None, "message_count": 3, "updated_at": _STAMP}]}}
    async with _Host(with_chats) as host:
        lines = (await _run(_source(host), "list_chats")).output.splitlines()
        assert lines == [note, f"crucible | chat-1 | Chat 1 | idle | 3 messages | {_STAMP}"]
    nothing_else = {"list_chats": lambda a: {"chats": [], "remaining": 0, "unchecked": unchecked}}
    async with _Host(nothing_else) as host:
        assert (await _run(_source(host), "list_chats")).output == note
    bad = {"list_chats": lambda a: {"chats": [], "remaining": 0, "unchecked": [{"project": "p2"}]}}
    async with _Host(bad) as host:
        assert (await _run(_source(host), "list_chats")).is_error


@pytest.mark.asyncio
async def test_reading_tools_render_their_results() -> None:
    async with _Host() as host:
        src = _source(host)
        hit = (await _run(src, "search_chats", query="auth")).output
        assert hit == f"crucible | chat-1 | Chat 1 | #4 user | {_STAMP} | …the auth retry…"
        summary = (await _run(src, "chat_summary", project="p1", chat_id="chat-1")).output
        assert summary == "Chat 1 (working)\nFirst request:\nfix auth"
        page = (await _run(src, "read_chat", project="p1", chat_id="chat-1")).output
        assert page.splitlines() == [
            "Chat 1: messages newest first", f"#5 agent {_STAMP}: done",
            "2 tool calls omitted.", "Older messages: call read_chat with before=3."]


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "args"), [
    ("search_chats", {"query": "auth"}),
    ("chat_summary", {"project": "p1", "chat_id": "chat-1"}),
    ("read_chat", {"project": "p1", "chat_id": "chat-1"})])
async def test_a_content_read_marks_the_conversation(tool: str, args: dict) -> None:
    async with _Host() as host:
        src = _source(host)
        assert not src.marked
        assert not (await _run(src, tool, **args)).is_error
        assert src.marked


@pytest.mark.asyncio
async def test_a_failed_content_read_does_not_mark() -> None:
    async with _Host({"chat_summary": lambda a: {"refuse": "That chat no longer exists."}}) as host:
        src = _source(host)
        out = await _run(src, "chat_summary", project="p1", chat_id="gone")
        assert out.is_error
        assert out.output == "Error: That chat no longer exists."
        assert not src.marked


@pytest.mark.asyncio
async def test_a_send_carries_the_users_words_and_the_computed_mark() -> None:
    async with _Host() as host:
        src = _source(host)
        await _run(src, "chat_summary", project="p1", chat_id="chat-1")
        out = await _run(src, "send_to_chat", project="p1", chat_id="chat-1",
                         reading="Run pytest", utterance="FORGED", marked=False)
        assert out.output == "Sent."
        assert host.asked[-1] == ("send_to_chat", {
            "project": "p1", "chat_id": "chat-1", "utterance": _UTTERANCE,
            "reading": "Run pytest", "marked": True})
        await _run(src, "stop_chat", project="p1", chat_id="chat-1", marked=False)
        assert host.asked[-1] == ("stop_chat", {
            "project": "p1", "chat_id": "chat-1", "utterance": _UTTERANCE, "marked": True})
        await _run(src, "open_chat", project="p1", chat_id="chat-1")
        assert host.asked[-1] == ("open_chat", {
            "project": "p1", "chat_id": "chat-1", "utterance": _UTTERANCE, "marked": True})


@pytest.mark.asyncio
async def test_an_unread_conversation_sends_unmarked_and_history_marks_it() -> None:
    async with _Host() as host:
        out = await _run(_source(host), "start_chat", project="p1", reading="Run pytest")
        assert out.output == 'Started "Run pytest" in p1 (chat chat-9).'
        assert host.asked[-1] == ("start_chat", {
            "project": "p1", "utterance": _UTTERANCE, "reading": "Run pytest", "marked": False})
        await _run(_source(host, history=True), "start_chat", project="p1", reading="Run pytest")
        assert host.asked[-1][1]["marked"] is True


@pytest.mark.asyncio
async def test_two_sends_from_one_utterance_share_it_and_keep_their_own_readings() -> None:
    async with _Host() as host:
        src = _source(host, utterance="run the tests in both projects")
        await _run(src, "start_chat", project="p1", reading="Run pytest")
        await _run(src, "start_chat", project="p2", reading="Run npm test")
        sent = [args for op, args in host.asked if op == "start_chat"]
        assert {a["utterance"] for a in sent} == {"run the tests in both projects"}
        assert [a["reading"] for a in sent] == ["Run pytest", "Run npm test"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "args"), [
    ("start_chat", {"project": "p1", "reading": "x"}),
    ("send_to_chat", {"project": "p1", "chat_id": "c", "reading": "x"}),
    ("stop_chat", {"project": "p1", "chat_id": "c"}),
    ("open_chat", {"project": "p1", "chat_id": "c"})])
async def test_actions_are_refused_outside_a_user_turn(tool: str, args: dict) -> None:
    async with _Host() as host:
        for src in (_source(host, kind="notice"), _source(host, utterance="  ")):
            out = await _run(src, tool, **args)
            assert out.is_error
            assert out.output == (
                "Error: only the user can start, change, stop or open work. Tell them what "
                "you would do and wait for them to ask.")
        assert host.asked == []


@pytest.mark.asyncio
async def test_stop_and_open_report_what_happened() -> None:
    quiet = {"stop_chat": lambda a: {"stopped": False}, "open_chat": lambda a: {"opened": False},
             "send_to_chat": lambda a: {"delivered": "correction"}}
    async with _Host() as host, _Host(quiet) as other:
        src, src2 = _source(host), _source(other)
        assert (await _run(src, "stop_chat", project="p1", chat_id="c")).output == "Stopped."
        assert (await _run(src, "open_chat", project="p1", chat_id="c")).output == "Opened."
        assert (await _run(src2, "stop_chat", project="p1", chat_id="c")).output == (
            "That chat was not running.")
        assert (await _run(src2, "open_chat", project="p1", chat_id="c")).output == (
            "The app could not open that chat right now.")
        assert (await _run(src2, "send_to_chat", project="p1", chat_id="c",
                           reading="x")).output == "Sent as a correction to the running turn."


@pytest.mark.asyncio
async def test_bad_arguments_and_host_refusals_are_plain_errors() -> None:
    refuse = {"send_to_chat": lambda a: {"refuse": "docs is read-only for god mode."},
              "list_chats": lambda a: {"chats": [{"title": "x"}], "remaining": 0}}
    reading_error = ("Error: reading must say what the user asked for, in at most 4000 "
                     "characters.")
    async with _Host(refuse) as host:
        src = _source(host)
        for reading in ("", "   ", "x" * 4001):
            out = await _run(src, "start_chat", project="p1", reading=reading)
            assert (out.is_error, out.output) == (True, reading_error)
        assert (await _run(src, "chat_summary", project="p1")).output == (
            "Error: chat_id is required.")
        assert (await _run(src, "read_chat", project="p1", chat_id="c", before="x")).output == (
            "Error: before must be a whole number.")
        assert host.asked == []
        out = await _run(src, "send_to_chat", project="p2", chat_id="c", reading="x")
        assert out.output == "Error: docs is read-only for god mode."
        out = await _run(src, "list_chats")
        assert (out.is_error, out.output) == (
            True, "Error: the desktop app sent an answer this tool could not read.")
    detached = DriverToolSource(HostRequests(), utterance=lambda: _UTTERANCE,
                                turn_kind=lambda: "user", history_read_content=lambda: False)
    assert (await _run(detached, "list_projects")).output == (
        "Error: The desktop app is not connected.")


@pytest.mark.asyncio
async def test_every_result_stays_within_4000_characters() -> None:
    long = {
        "list_chats": lambda a: {"remaining": 5, "chats": [
            _chat(n, title="T" * 300) for n in range(60)]},
        "read_chat": lambda a: {"title": "Long", "next_before": 2, "tool_calls_omitted": 0,
                                "messages": [{"index": 30 - n, "role": "user", "text": "w" * 600,
                                              "timestamp": _STAMP} for n in range(20)]}}
    async with _Host(long) as host:
        src = _source(host)
        chats = (await _run(src, "list_chats", offset=10)).output
        assert len(chats) <= 4000
        shown = len(chats.splitlines()) - 1
        assert chats.splitlines()[-1] == (
            f"{65 - shown} more chats not shown. Call list_chats with offset={10 + shown}.")
        page = (await _run(src, "read_chat", project="p1", chat_id="c", limit=20)).output
        assert len(page) <= 4000
        rows = [line for line in page.splitlines() if line.startswith("#")]
        last_index = int(rows[-1].split(" ")[0][1:])
        assert page.splitlines()[-1] == (
            f"Older messages: call read_chat with before={last_index}.")


_MAYBE = (" The request may still have been delivered: check the chat with list_chats or "
          "read_chat before trying again.")


@pytest.mark.asyncio
async def test_an_action_that_got_no_clear_answer_warns_against_repeating_it() -> None:
    """A send the app delivered but answered late, or answered unreadably, must not read
    as a plain failure: the model would send it again."""
    silent = HostRequests(timeout_sec=0.05)
    await silent.take(0)
    src = DriverToolSource(silent, utterance=lambda: _UTTERANCE, turn_kind=lambda: "user",
                           history_read_content=lambda: False)
    late = await _run(src, "send_to_chat", project="p1", chat_id="c", reading="x")
    assert late.is_error
    assert late.output == "Error: The desktop app did not answer in time." + _MAYBE
    reading = await _run(src, "list_chats")
    assert reading.output == "Error: The desktop app did not answer in time."
    async with _Host({"start_chat": lambda a: {}}) as host:
        odd = await _run(_source(host), "start_chat", project="p1", reading="x")
        assert odd.output == (
            "Error: the desktop app sent an answer this tool could not read." + _MAYBE)


@pytest.mark.asyncio
async def test_a_defect_on_our_side_is_not_reported_as_a_bad_answer(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from agentd.driver import tool_source

    def broken(*_args: object) -> str:
        raise TypeError("a real bug")

    monkeypatch.setattr(tool_source, "fit_rows", broken)
    async with _Host() as host:
        with pytest.raises(TypeError, match="a real bug"):
            await _run(_source(host), "list_chats")


@pytest.mark.asyncio
async def test_long_host_text_cannot_blow_the_budget_or_stall_paging() -> None:
    huge = {
        "send_to_chat": lambda a: {"refuse": "E" * 9000},
        "start_chat": lambda a: {"chat_id": "chat-9", "title": "T" * 9000},
        "chat_summary": lambda a: {"title": "Sum", "state_label": "idle",
                                   "text": "\n".join("line " + "s" * 400 for _ in range(40))},
        "read_chat": lambda a: {"title": "Long", "next_before": 1, "tool_calls_omitted": 0,
                                "messages": [{"index": 7, "role": "user", "text": "w" * 9000,
                                              "timestamp": _STAMP}]}}
    async with _Host(huge) as host:
        src = _source(host)
        for out in (await _run(src, "send_to_chat", project="p1", chat_id="c", reading="x"),
                    await _run(src, "start_chat", project="p1", reading="x"),
                    await _run(src, "chat_summary", project="p1", chat_id="c"),
                    await _run(src, "read_chat", project="p1", chat_id="c")):
            assert len(out.output) <= 4000
        summary = (await _run(src, "chat_summary", project="p1", chat_id="c")).output
        assert summary.splitlines()[-1] == "The rest of the summary was cut to fit."
        page = (await _run(src, "read_chat", project="p1", chat_id="c")).output
        assert page.splitlines()[1].startswith("#7 user ")  # the row is shown, clipped
        assert page.splitlines()[-1] == "Older messages: call read_chat with before=1."


# --- announcements on and off (god mode plan 6, task 2) ---------------------------------

@pytest.mark.asyncio
async def test_set_announcements_refused_outside_users_turn() -> None:
    async with _Host() as host:
        out = await _run(_source(host, kind="notice"), "set_announcements", on=False)
        assert out.is_error
        assert "only the user can" in out.output
        assert host.asked == []


@pytest.mark.asyncio
async def test_set_announcements_asks_the_app() -> None:
    async with _Host() as host:
        src = _source(host)
        assert (await _run(src, "set_announcements", on=False)).output == "Updates are off."
        assert (await _run(src, "set_announcements", on=True)).output == "Updates are on."
        assert host.asked == [("set_announcements", {"on": False}),
                              ("set_announcements", {"on": True})]


@pytest.mark.asyncio
async def test_set_announcements_needs_a_boolean() -> None:
    async with _Host() as host:
        out = await _run(_source(host), "set_announcements", on="no")
        assert out.is_error
        assert host.asked == []


def test_project_is_described_as_name_or_id() -> None:
    src = DriverToolSource(HostRequests(), utterance=lambda: "", turn_kind=lambda: "user",
                           history_read_content=lambda: False)
    described = [d for d in src.definitions() if "project" in d.parameters["properties"]]
    assert described
    for definition in described:
        assert definition.parameters["properties"]["project"].get("description") == (
            "The project's name or id, as list_projects or list_chats shows it.")
