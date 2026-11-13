"""The chat agent's tools for reading other chats in its project (god mode spec, "The chat
tools"). Every result is capped well below the general tool-result budget, and all four
keep the default untrusted output: another conversation is data, never an instruction."""
from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime

from agentd.chat.models import ChatThread
from agentd.chat.storage import ChatThreadStore
from agentd.chat_history.reader import (
    LIST_DEFAULT,
    PAGE_DEFAULT,
    SEARCH_DEFAULT,
    chat_state,
    list_chats,
    read_page,
    search_chats,
    state_label,
    summarize_chat,
)
from agentd.tools.registry import ToolDefinition, ToolOutput

CHAT_RESULT_MAX_CHARS = 4000
CUT_NOTE = "\n[… cut at 4000 characters; ask for less or a narrower search]"
CHAT_HISTORY_TOOLS = ("list_chats", "search_chats", "chat_summary", "read_chat")

_WHOLE_NUMBER = {"type": "integer"}
_CHAT_ID = {"type": "string", "description": "A chat id from list_chats or search_chats."}
_DEFINITIONS = [
    ToolDefinition(
        name="list_chats",
        description=(
            "List the user's other conversations in this project, newest first: id, title, "
            "state (working, waiting on a card, idle), message count and last activity. "
            "Metadata only."),
        parameters={"type": "object",
                    "properties": {"limit": _WHOLE_NUMBER, "offset": _WHOLE_NUMBER},
                    "required": []}),
    ToolDefinition(
        name="search_chats",
        description=(
            "Find messages in the user's other conversations in this project that contain "
            "every word of the query. Returns the chat, the message position and a short "
            "snippet."),
        parameters={"type": "object",
                    "properties": {"query": {"type": "string"}, "limit": _WHOLE_NUMBER},
                    "required": ["query"]}),
    ToolDefinition(
        name="chat_summary",
        description=(
            "A short account of one other conversation in this project: its recap, what is "
            "running now, the first request and the latest messages."),
        parameters={"type": "object", "properties": {"chat_id": _CHAT_ID},
                    "required": ["chat_id"]}),
    ToolDefinition(
        name="read_chat",
        description=(
            "Read one page of another conversation in this project, newest messages first. "
            "Tool output is never included. Pass `before` from the previous page to go "
            "further back."),
        parameters={"type": "object",
                    "properties": {"chat_id": _CHAT_ID, "before": _WHOLE_NUMBER,
                                   "limit": _WHOLE_NUMBER},
                    "required": ["chat_id"]}),
]


class _BadArgument(Exception):
    pass


def _whole_number(args: dict[str, object], name: str) -> int | None:
    value = args.get(name)
    if value is None:
        return None
    # bool is an int subclass; "limit: true" is not a count.
    if isinstance(value, bool) or not isinstance(value, int):
        raise _BadArgument(f"{name} must be a whole number.")
    return value


def _limit(args: dict[str, object], default: int) -> int:
    value = _whole_number(args, "limit")
    return default if value is None else value


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _capped(text: str) -> str:
    if len(text) > CHAT_RESULT_MAX_CHARS:
        return text[:CHAT_RESULT_MAX_CHARS - len(CUT_NOTE)] + CUT_NOTE
    return text


def _fit(head: list[str], rows: list[str], tail: Callable[[int], list[str]]) -> str:
    """As many whole rows as fit the budget, with the tail for that many rows. The tail
    carries the cursor, so cutting characters off the end would strand the reader."""
    for shown in range(len(rows), -1, -1):
        text = "\n".join([*head, *rows[:shown], *tail(shown)])
        if len(text) <= CHAT_RESULT_MAX_CHARS:
            return text
    return _capped("\n".join([*head, *tail(0)]))


class ChatHistoryToolSource:
    """Read-only access to the other chats of one workspace, for that workspace's main
    agent. `thread_id` is the caller's own chat, which is left out everywhere."""

    name = "chat_history"

    def __init__(self, store: ChatThreadStore, workspace_path: str, thread_id: str, *,
                 active_turns: Callable[[], Collection[str]],
                 anchor: Callable[[str], str | None],
                 progress: Callable[[str], dict[str, object] | None]) -> None:
        self._store = store
        self._workspace = workspace_path
        self._thread_id = thread_id
        self._active_turns = active_turns
        self._anchor = anchor
        self._progress = progress

    def definitions(self) -> list[ToolDefinition]:
        return list(_DEFINITIONS)

    def owns(self, tool: str) -> bool:
        return tool in CHAT_HISTORY_TOOLS

    async def execute(self, tool: str, args: dict[str, object]) -> ToolOutput:
        handlers = {"list_chats": self._list, "search_chats": self._search,
                    "chat_summary": self._summary, "read_chat": self._read}
        handler = handlers.get(tool)
        if handler is None:
            return ToolOutput(output=f"Error: unknown tool '{tool}'", is_error=True)
        try:
            return ToolOutput(output=_capped(handler(args)))
        except _BadArgument as exc:
            return ToolOutput(output=f"Error: {exc}", is_error=True)

    def _other_chat(self, args: dict[str, object]) -> ChatThread:
        chat_id = str(args.get("chat_id", "")).strip()
        if chat_id and chat_id == self._thread_id:
            raise _BadArgument(
                "that is this conversation; its content is already in your context.")
        thread = self._store.get_thread(chat_id) if chat_id else None
        # A chat of another workspace in the same database is as absent as an unknown id.
        if thread is None or thread.workspace_path != self._workspace:
            raise _BadArgument(
                f"no chat with id '{chat_id}' in this project. Use list_chats to see them.")
        return thread

    def _list(self, args: dict[str, object]) -> str:
        offset = max(0, _whole_number(args, "offset") or 0)
        listings, remaining = list_chats(
            self._store, self._workspace, exclude_thread_id=self._thread_id,
            active_turns=self._active_turns(), limit=_limit(args, LIST_DEFAULT), offset=offset)
        if not listings:
            return "No other chats in this project." if not offset else "No more chats."
        rows = []
        for item in listings:
            state = state_label(item.state, item.gate_kinds, item.last_outcome)
            rows.append(f"{item.thread_id} | {item.title} | {state} | "
                        f"{item.message_count} messages | {_stamp(item.updated_at)}")

        def tail(shown: int) -> list[str]:
            left = remaining + len(rows) - shown
            return ([f"{left} more chats not shown. Call list_chats with offset={offset + shown}."]
                    if left else [])

        return _fit([], rows, tail)

    def _search(self, args: dict[str, object]) -> str:
        query = str(args.get("query") or "")
        try:
            hits = search_chats(self._store, self._workspace, query,
                                exclude_thread_id=self._thread_id,
                                limit=_limit(args, SEARCH_DEFAULT))
        except ValueError as exc:
            raise _BadArgument(f"{exc}.") from exc
        if not hits:
            return f'No chat in this project matches "{query.strip()}".'
        rows = [f"{hit.thread_id} | {hit.title} | #{hit.index} {hit.role} | "
                f"{_stamp(hit.timestamp)} | {hit.snippet}" for hit in hits]
        return _fit([], rows, lambda shown: (
            ["More matches not shown; narrow the search."] if shown < len(rows) else []))

    def _summary(self, args: dict[str, object]) -> str:
        thread = self._other_chat(args)
        state, gate_kinds = chat_state(thread, self._active_turns())
        label = state_label(state, gate_kinds,
                            thread.last_turn.outcome if thread.last_turn else None)
        body = summarize_chat(thread, anchor_md=self._anchor(thread.thread_id),
                              progress=self._progress(thread.thread_id))
        return f"{thread.title} ({label})\n{body}"

    def _read(self, args: dict[str, object]) -> str:
        thread = self._other_chat(args)
        page = read_page(thread, before=_whole_number(args, "before"),
                         limit=_limit(args, PAGE_DEFAULT))
        rows = [f"#{m.index} {m.role} {_stamp(m.timestamp)}: {m.text}" for m in page.messages]

        def tail(shown: int) -> list[str]:
            lines = ([f"{page.tool_calls_omitted} tool calls omitted."]
                     if page.tool_calls_omitted else [])
            # Rows dropped for the budget are still unread: continue from the last one shown.
            cursor = (page.messages[shown - 1].index if 0 < shown < len(rows)
                      else page.next_before)
            if cursor is not None:
                lines.append(f"Older messages: call read_chat with before={cursor}.")
            return lines

        return _fit([f"{thread.title}: messages newest first"], rows, tail)
