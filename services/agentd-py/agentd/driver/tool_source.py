"""The god mode driver's tools (god mode spec, "The chat tools" and Trust rules 2 to 4).

The driver reads and drives chats in every open project, and can start tasks in the apps on
the user's screen. None of these tools does the work: a chat tool asks the desktop app through the
request queue, and the app carries it out against the right project's backend; a screen tool
starts, stops or reads a task of the screen operator (agentd/screen).

Two things are decided here and never by the model. A send carries the user's own latest
message word for word, so the receiving chat stores what the user said, not a paraphrase.
And a send says whether this conversation has read chat content, because from then on the
driver's reading may carry text from another conversation."""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import cast, get_args

from agentd.chat.driven import READING_MAX_CHARS
from agentd.chat_history.tool_source import CHAT_RESULT_MAX_CHARS, fit_rows
from agentd.driver.prompts import SCREEN_NEEDS_USER
from agentd.driver.requests import HostRequestError, HostRequests, HostTimeout
from agentd.screen.prompts import ScreenMode
from agentd.screen.tasks import ScreenBusy, ScreenClosed, ScreenTasks
from agentd.tools.registry import ToolDefinition, ToolOutput

logger = logging.getLogger(__name__)

DRIVER_TOOLS = ("list_projects", "list_chats", "search_chats", "chat_summary", "read_chat",
                "start_chat", "send_to_chat", "stop_chat", "open_chat", "set_announcements")
SCREEN_TOOLS = ("operate_screen", "stop_screen", "screen_result")
CONTENT_READS = frozenset({"search_chats", "chat_summary", "read_chat", "screen_result"})
# Carried out by the app, so an unclear answer gets _MAYBE_DONE. The screen tools are not.
ACTIONS = frozenset({"start_chat", "send_to_chat", "stop_chat", "open_chat"})

_LIST_DEFAULT, _SEARCH_DEFAULT, _PAGE_DEFAULT = 20, 8, 10
SCREEN_STARTED = "Started. Nothing is found or done yet: the user hears the result when it ends."
_NOT_THE_USERS_TURN = (
    "only the user can start, change, stop or open work. Tell them what you would do and "
    "wait for them to ask.")
_BAD_READING = (
    f"reading must say what the user asked for, in at most {READING_MAX_CHARS} characters.")
_SCREEN_CLOSED = "God mode was closed, so nothing was started."
_BAD_GOAL = f"goal must say what the user asked for, in at most {READING_MAX_CHARS} characters."
_UNREADABLE = "the desktop app sent an answer this tool could not read."
# After an action with no clear answer the model must not simply repeat it: the app may
# have delivered the request and only its answer was late or unreadable.
_MAYBE_DONE = (" The request may still have been delivered: check the chat with list_chats or "
               "read_chat before trying again.")
# Text from the app (titles, refusals, message text) is bounded here too, so no single
# field can exceed a result's budget or leave a page with no row that fits.
_ROW_MAX, _ERROR_MAX, _TITLE_MAX = 1000, 300, 80


def _text() -> dict[str, object]:
    return {"type": "string"}


def _project() -> dict[str, object]:
    # Chat listings show the driver a project's name, not its id (plan 6's loop came from
    # that): the app accepts either.
    return {"type": "string",
            "description": "The project's name or id, as list_projects or list_chats shows it."}


def _number() -> dict[str, object]:
    return {"type": "integer"}


def _definition(name: str, description: str, properties: dict[str, dict[str, object]],
                required: list[str]) -> ToolDefinition:
    # output_trust stays at its default, untrusted: every result is a record of other
    # conversations (or names taken from them), framed as data for the driver.
    return ToolDefinition(name=name, description=description, parameters={
        "type": "object", "properties": properties, "required": required})


_READING = ("Your restatement of what the user asked for, complete enough for the receiving "
            "chat to act on alone. The user's own words are sent with it automatically.")
_DEFINITIONS = [
    _definition("list_projects", "The projects open in the desktop app: id, name, whether "
                "each is loaded, and whether you can drive it.", {}, []),
    _definition("list_chats", "Chats in the open projects, newest activity first: project, "
                "chat id, title, state (working, waiting on a card, idle and how the last "
                "turn ended), message count. Pass `project` to list one project.",
                {"project": _project(), "limit": _number(), "offset": _number()}, []),
    _definition("search_chats", "Find messages containing every word of the query, in all "
                "open projects or one. Returns the chat and a short snippet.",
                {"query": _text(), "project": _project(), "limit": _number()}, ["query"]),
    _definition("chat_summary", "A short account of one chat: its recap, what is running "
                "now, the first request and the latest messages.",
                {"project": _project(), "chat_id": _text()}, ["project", "chat_id"]),
    _definition("read_chat", "One page of a chat's messages, newest first, without tool "
                "output, at most 20 messages. Pass `before` from the previous page to go further "
                "back.",
                {"project": _project(), "chat_id": _text(), "before": _number(),
                 "limit": _number()}, ["project", "chat_id"]),
    _definition("start_chat", "Start a new chat in a project with the user's request.",
                {"project": _project(), "reading": {"type": "string", "description": _READING}},
                ["project", "reading"]),
    _definition("send_to_chat", "Pass the user's request to an existing chat. If that chat "
                "is working, it arrives as a correction to the running turn.",
                {"project": _project(), "chat_id": _text(),
                 "reading": {"type": "string", "description": _READING}},
                ["project", "chat_id", "reading"]),
    _definition("stop_chat", "Stop a chat's running turn.",
                {"project": _project(), "chat_id": _text()}, ["project", "chat_id"]),
    _definition("open_chat", "Show a chat on the user's screen. Only when they ask to see it.",
                {"project": _project(), "chat_id": _text()}, ["project", "chat_id"]),
    _definition("set_announcements", "Turn your spoken updates about chats finishing, failing "
                "or waiting off (on=false) or back on (on=true), only when the user asks. Off "
                "lasts until god mode is next turned on.",
                {"on": {"type": "boolean"}}, ["on"]),
]
_SCREEN_DEFINITIONS = [
    _definition("operate_screen", "Start a task in the apps on the user's screen. Mode "
                "\"read\": answer from what is on the screen right now; it can open nothing. "
                "\"guide\": highlight where something is. \"drive\": open apps and pages, click "
                "and type, to do something or to find an answer that isn't on the screen yet. It "
                "returns at once; the user hears the result when it ends.",
                {"goal": {"type": "string", "description":
                          "The user's request restated, complete enough to act on alone. Their "
                          "own words are sent with it automatically, and count where the two "
                          "differ."},
                 "mode": {"type": "string", "enum": list(get_args(ScreenMode))},
                 "more_to_do": {"type": "boolean", "description":
                                "True when their message also asks for something you have not "
                                "done yet. Without it your turn ends here."}},
                ["goal", "mode"]),
    _definition("stop_screen", "Stop the running screen task.", {}, []),
    _definition("screen_result", "What the last finished screen task found or did.", {}, []),
]


class _Refused(Exception):
    """The call cannot be made; str() completes the sentence after "Error: "."""


def _required(args: dict[str, object], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise _Refused(f"{name} is required.")
    return value.strip()


def _optional(args: dict[str, object], name: str) -> str | None:
    value = args.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _whole_number(args: dict[str, object], name: str, default: int | None) -> int | None:
    value = args.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise _Refused(f"{name} must be a whole number.")
    return value


class _BadShape(Exception):
    """The app answered ok, but not in the agreed shape (a version mismatch)."""


def _clip(text: object, limit: int) -> str:
    flat = str(text)
    return flat if len(flat) <= limit else flat[:limit - 1] + "…"


def _get(result: dict[str, object], key: str) -> object:
    if key not in result:
        raise _BadShape(key)
    return result[key]


def _items(result: dict[str, object], key: str, fields: tuple[str, ...]
           ) -> list[dict[str, object]]:
    """A list of objects that each carry `fields`, from the app's answer."""
    value = _get(result, key)
    if not isinstance(value, list) or not all(
            isinstance(item, dict) and all(field in item for field in fields)
            for item in value):
        raise _BadShape(key)
    return value


def _count(result: dict[str, object], key: str) -> int:
    value = _get(result, key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise _BadShape(key)
    return value


def _state_cell(chat: dict[str, object]) -> str:
    kinds = chat["gate_kinds"]
    if isinstance(kinds, list) and kinds:
        return f"{chat['state']} ({', '.join(str(kind) for kind in kinds)})"
    if chat["state"] == "idle" and chat["last_outcome"]:
        return f"idle, last turn {str(chat['last_outcome']).replace('_', ' ')}"
    return str(chat["state"])


class DriverToolSource:
    name = "driver"

    def __init__(self, requests: HostRequests, *, utterance: Callable[[], str],
                 turn_kind: Callable[[], str],
                 history_read_content: Callable[[], bool],
                 screen: ScreenTasks | None = None, thread_id: str = "",
                 earlier_words: Callable[[], Sequence[str]] = tuple,
                 findings: Callable[[], Sequence[str]] = tuple) -> None:
        """For a screen task: `earlier_words`, what the user said before `utterance`, and
        `findings`, what the tasks before it found, framed."""
        self._requests = requests
        self._utterance = utterance
        self._turn_kind = turn_kind
        self._history_read_content = history_read_content
        self._read_content = False
        self._screen = screen
        self._thread_id = thread_id
        self._earlier_words = earlier_words
        self._findings = findings

    @property
    def marked(self) -> bool:
        """This conversation has read chat content, or what was found on the screen, now or
        in the history still replayed.
        Listing projects and chats does not count: routing by titles and status is not
        reading (Pradeep's decision, spec Trust rule 4)."""
        return self._read_content or self._history_read_content()

    def definitions(self) -> list[ToolDefinition]:
        return _DEFINITIONS + (_SCREEN_DEFINITIONS if self._screen is not None else [])

    def owns(self, tool: str) -> bool:
        return tool in DRIVER_TOOLS or (self._screen is not None and tool in SCREEN_TOOLS)

    async def execute(self, tool: str, args: dict[str, object]) -> ToolOutput:
        handler = getattr(self, f"_{tool}", None) if self.owns(tool) else None
        if handler is None:
            return ToolOutput(output=f"Error: unknown tool '{tool}'", is_error=True)
        unclear = _MAYBE_DONE if tool in ACTIONS else ""
        try:
            output = await handler(args)
        except _Refused as exc:
            return ToolOutput(output=f"Error: {exc}", is_error=True)
        except HostTimeout as exc:
            return ToolOutput(output=f"Error: {exc}{unclear}", is_error=True)
        except HostRequestError as exc:
            return ToolOutput(output=f"Error: {_clip(exc, _ERROR_MAX)}", is_error=True)
        except _BadShape as exc:
            # Only this: a defect in our own code must surface as itself, not as this.
            logger.warning("[driver] unreadable answer from the app (op=%s, field=%s)",
                           tool, exc)
            return ToolOutput(output=f"Error: {_UNREADABLE}{unclear}", is_error=True)
        if tool in CONTENT_READS:
            self._read_content = True
        return ToolOutput(output=output)

    # --- reading -------------------------------------------------------------------

    async def _list_projects(self, _args: dict[str, object]) -> str:
        result = await self._requests.call("list_projects", {})
        projects = _items(result, "projects", ("id", "name", "state", "drivable", "reason"))
        if not projects:
            return "No projects are open."
        return fit_rows([], [_clip(
            f"{p['id']} | {p['name']} | {p['state']} | "
            f"{'can be driven' if p['drivable'] else p['reason']}", _ROW_MAX) for p in projects],
            lambda _shown: [])

    async def _list_chats(self, args: dict[str, object]) -> str:
        offset = max(0, _whole_number(args, "offset", 0) or 0)
        result = await self._requests.call("list_chats", {
            "project": _optional(args, "project"),
            "limit": _whole_number(args, "limit", _LIST_DEFAULT), "offset": offset})
        chats = _items(result, "chats", (
            "project_name", "chat_id", "title", "state", "gate_kinds", "last_outcome",
            "message_count", "updated_at"))
        # A paused project the app never listed has unknown chats; saying "no chats" for it
        # would be a claim nobody checked. Absent when one project was named.
        unchecked = _items(result, "unchecked", ("project_name",)) if "unchecked" in result else []
        head = ([_clip(
            "Not checked, paused since before I last looked: "
            f"{', '.join(str(p['project_name']) for p in unchecked)}. "
            "Call list_chats with that project to look inside; that starts it.", _ROW_MAX)]
            if unchecked else [])
        if not chats:
            if head:
                return head[0]
            return "No chats in the open projects." if not offset else "No more chats."
        rows = [_clip(
            f"{c['project_name']} | {c['chat_id']} | {c['title']} | {_state_cell(c)} | "
            f"{c['message_count']} messages | {c['updated_at']}", _ROW_MAX) for c in chats]
        remaining = _count(result, "remaining")

        def tail(shown: int) -> list[str]:
            left = remaining + len(rows) - shown
            return ([f"{left} more chats not shown. "
                     f"Call list_chats with offset={offset + shown}."] if left else [])

        return fit_rows(head, rows, tail)

    async def _search_chats(self, args: dict[str, object]) -> str:
        query = _required(args, "query")
        result = await self._requests.call("search_chats", {
            "query": query, "project": _optional(args, "project"),
            "limit": _whole_number(args, "limit", _SEARCH_DEFAULT)})
        hits = _items(result, "hits", (
            "project_name", "chat_id", "title", "index", "role", "timestamp", "snippet"))
        if not hits:
            return f'No chat matches "{query}".'
        rows = [_clip(
            f"{h['project_name']} | {h['chat_id']} | {h['title']} | "
            f"#{h['index']} {h['role']} | {h['timestamp']} | {h['snippet']}", _ROW_MAX)
            for h in hits]
        return fit_rows([], rows, lambda shown: (
            ["More matches not shown; narrow the search."] if shown < len(rows) else []))

    async def _chat_summary(self, args: dict[str, object]) -> str:
        result = await self._requests.call("chat_summary", {
            "project": _required(args, "project"), "chat_id": _required(args, "chat_id")})
        head = _clip(f"{_get(result, 'title')} ({_get(result, 'state_label')})", _ROW_MAX)
        rows = [_clip(line, _ROW_MAX) for line in str(_get(result, "text")).split("\n")]
        return fit_rows([head], rows, lambda shown: (
            ["The rest of the summary was cut to fit."] if shown < len(rows) else []))

    async def _read_chat(self, args: dict[str, object]) -> str:
        result = await self._requests.call("read_chat", {
            "project": _required(args, "project"), "chat_id": _required(args, "chat_id"),
            "before": _whole_number(args, "before", None),
            "limit": _whole_number(args, "limit", _PAGE_DEFAULT)})
        messages = _items(result, "messages", ("index", "role", "timestamp", "text"))
        rows = [_clip(f"#{m['index']} {m['role']} {m['timestamp']}: {m['text']}", _ROW_MAX)
                for m in messages]
        omitted, next_before = _count(result, "tool_calls_omitted"), _get(result, "next_before")

        def tail(shown: int) -> list[str]:
            lines = [f"{omitted} tool calls omitted."] if omitted else []
            # Rows dropped for the budget are still unread: continue from the last one shown.
            cursor = messages[shown - 1]["index"] if 0 < shown < len(rows) else next_before
            if cursor is not None:
                lines.append(f"Older messages: call read_chat with before={cursor}.")
            return lines

        head = _clip(f"{_get(result, 'title')}: messages newest first", _ROW_MAX)
        return fit_rows([head], rows, tail)

    # --- acting --------------------------------------------------------------------

    def _users_turn(self) -> str:
        """The user's own latest message, when this turn is theirs. Work starts or changes
        only on the user's word: never on a wake-up, and never on something the driver read."""
        utterance = self._utterance().strip()
        if self._turn_kind() != "user" or not utterance:
            raise _Refused(_NOT_THE_USERS_TURN)
        return utterance

    def _routed(self, args: dict[str, object], utterance: str) -> dict[str, object]:
        reading = args.get("reading")
        if (not isinstance(reading, str) or not reading.strip()
                or len(reading) > READING_MAX_CHARS):
            raise _Refused(_BAD_READING)
        # `utterance` and `marked` are set here; the model's own values for them are dropped.
        return {"utterance": utterance, "reading": reading.strip(), "marked": self.marked}

    async def _start_chat(self, args: dict[str, object]) -> str:
        utterance = self._users_turn()
        project = _required(args, "project")
        result = await self._requests.call(
            "start_chat", {"project": project, **self._routed(args, utterance)})
        title = _clip(_get(result, "title"), _TITLE_MAX)
        return f'Started "{title}" in {project} (chat {_get(result, "chat_id")}).'

    async def _send_to_chat(self, args: dict[str, object]) -> str:
        utterance = self._users_turn()
        result = await self._requests.call("send_to_chat", {
            "project": _required(args, "project"), "chat_id": _required(args, "chat_id"),
            **self._routed(args, utterance)})
        return ("Sent as a correction to the running turn."
                if _get(result, "delivered") == "correction" else "Sent.")

    def _targeted(self, args: dict[str, object], utterance: str) -> dict[str, object]:
        """Stop and open carry no reading, but the app still gets the user's words and the
        mark: nothing downstream checks these two, so the app can refuse or confirm one
        that follows a read of chat content."""
        return {"project": _required(args, "project"), "chat_id": _required(args, "chat_id"),
                "utterance": utterance, "marked": self.marked}

    async def _stop_chat(self, args: dict[str, object]) -> str:
        result = await self._requests.call(
            "stop_chat", self._targeted(args, self._users_turn()))
        return "Stopped." if _get(result, "stopped") else "That chat was not running."

    async def _set_announcements(self, args: dict[str, object]) -> str:
        """God mode's own updates, not a chat: still only on the user's word."""
        self._users_turn()
        on = args.get("on")
        if not isinstance(on, bool):
            raise _Refused("on must be true or false.")
        await self._requests.call("set_announcements", {"on": on})
        return "Updates are on." if on else "Updates are off."

    async def _open_chat(self, args: dict[str, object]) -> str:
        result = await self._requests.call(
            "open_chat", self._targeted(args, self._users_turn()))
        return ("Opened." if _get(result, "opened")
                else "The app could not open that chat right now.")

    # --- the screen ----------------------------------------------------------------

    def _screen_tasks(self) -> ScreenTasks:
        assert self._screen is not None  # owns() offers these tools only with one
        return self._screen

    async def _operate_screen(self, args: dict[str, object]) -> str:
        utterance = self._users_turn()
        goal, mode = args.get("goal"), args.get("mode")
        if not isinstance(goal, str) or not goal.strip() or len(goal) > READING_MAX_CHARS:
            raise _Refused(_BAD_GOAL)
        if mode not in get_args(ScreenMode):
            raise _Refused("mode must be read, guide or drive.")
        try:
            self._screen_tasks().start(
                self._thread_id, goal.strip(), utterance, cast(ScreenMode, mode),
                marked=self.marked, earlier_words=self._earlier_words(),
                findings=self._findings())
        except ScreenBusy as busy:
            return self._working_on(busy)
        except ScreenClosed:
            raise _Refused(_SCREEN_CLOSED) from None
        return SCREEN_STARTED

    @staticmethod
    def _working_on(goal: object, lead: str = "I'm still working on") -> str:
        return f"{lead}: {_clip(goal, _ERROR_MAX).rstrip('.')}."

    async def _stop_screen(self, _args: dict[str, object]) -> str:
        self._users_turn()
        stopped = await self._screen_tasks().stop(self._thread_id)
        return "Stopped." if stopped else "Nothing is running on the screen."

    async def _screen_result(self, _args: dict[str, object]) -> str:
        tasks = self._screen_tasks()
        summary, latest = tasks.result(self._thread_id), tasks.view(self._thread_id)
        found = _clip(summary or "No screen task has finished yet.",
                      CHAT_RESULT_MAX_CHARS - _ROW_MAX)
        if latest is None or not latest["running"]:
            return found
        # A driving task keeps its goal to itself.
        goal = latest["goal"]
        now = (self._working_on(goal, "Still working on") if isinstance(goal, str)
               else "A screen task is still running.")
        lead = "That was the last finished task. " if summary else ""
        return f"{found}\n{lead}{now}{SCREEN_NEEDS_USER.get(str(latest['state']), '')}"
