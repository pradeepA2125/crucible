"""Reading other chats in a project without loading them whole (god mode spec, "The chat
tools"): a metadata listing, then bounded pages. Tool output is never returned, only
counted. Pure functions over ChatThreadStore; the tool source renders and caps them."""
from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from agentd.chat.models import (
    SCREEN_MARKER,
    ChatMessage,
    ChatThread,
    TurnOutcome,
    is_screen_message,
)
from agentd.chat.storage import ChatThreadStore

MESSAGE_CLIP = 600
LIST_DEFAULT, LIST_MAX = 20, 50
PAGE_DEFAULT, PAGE_MAX = 10, 20
SNIPPET_CHARS = 160
SEARCH_DEFAULT, SEARCH_MAX = 8, 20
HITS_PER_CHAT = 2
_SNIPPET_LEAD = 60

ChatState = Literal["working", "waiting", "idle"]


@dataclass(frozen=True)
class ChatListing:
    thread_id: str
    title: str
    updated_at: datetime
    message_count: int
    state: ChatState
    gate_kinds: tuple[str, ...]
    last_outcome: TurnOutcome | None = None


@dataclass(frozen=True)
class PageMessage:
    index: int
    role: Literal["user", "agent"]
    text: str
    timestamp: datetime


@dataclass(frozen=True)
class ChatPage:
    messages: list[PageMessage]
    next_before: int | None
    tool_calls_omitted: int


@dataclass(frozen=True)
class SearchHit:
    thread_id: str
    title: str
    index: int
    role: Literal["user", "agent"]
    snippet: str
    timestamp: datetime


def one_line(text: str) -> str:
    """Message text on a single line. Results are line-oriented (`#3 user …: text`), so a
    line break inside a message could otherwise pose as another message."""
    return " ".join(text.split())


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]} [… {len(text) - limit} more characters]"


def readable_messages(thread: ChatThread) -> list[tuple[int, ChatMessage]]:
    """The messages a reader of another chat sees: written text only. Cards, dispatch
    records and pills-only messages are skipped; their position in the chat is kept."""
    return [(index, message) for index, message in enumerate(thread.messages)
            if message.type == "text" and message.content.strip()]


def chat_state(thread: ChatThread,
               active_turns: Collection[str]) -> tuple[ChatState, tuple[str, ...]]:
    # Cards first: a command, edit or MCP card is awaited inside the running turn, so a
    # chat parked at one is still in active_turns.
    if thread.pending_controller_gates:
        return "waiting", tuple(sorted({gate.kind for gate in thread.pending_controller_gates}))
    if thread.thread_id in active_turns:
        return "working", ()
    return "idle", ()


def finished_outcome(thread: ChatThread) -> TurnOutcome | None:
    """How the last turn ended; None while one is running or when none is on record."""
    last = thread.last_turn
    return last.outcome if last is not None and last.outcome != "running" else None


def state_label(state: ChatState, gate_kinds: tuple[str, ...],
                last_outcome: TurnOutcome | None) -> str:
    """How a chat's state reads in a result row: the cards it waits on, or for an idle
    chat how its last turn ended."""
    if gate_kinds:
        return f"{state} ({', '.join(gate_kinds)})"
    if state == "idle" and last_outcome is not None:
        return f"idle, last turn {last_outcome.replace('_', ' ')}"
    return state


def list_chats(store: ChatThreadStore, workspace: str, *, exclude_thread_id: str,
               active_turns: Collection[str], limit: int = LIST_DEFAULT,
               offset: int = 0) -> tuple[list[ChatListing], int]:
    """Newest activity first, without the caller's own chat, starting `offset` chats in.
    The second value is how many chats remain after the ones returned."""
    listings: list[ChatListing] = []
    for thread in store.list_threads(workspace, light=True):
        if thread.thread_id == exclude_thread_id:
            continue
        state, gate_kinds = chat_state(thread, active_turns)
        listings.append(ChatListing(
            thread_id=thread.thread_id, title=thread.title,
            updated_at=thread.messages[-1].timestamp if thread.messages else thread.created_at,
            message_count=len(readable_messages(thread)), state=state, gate_kinds=gate_kinds,
            last_outcome=finished_outcome(thread)))
    listings.sort(key=lambda item: item.updated_at, reverse=True)
    start = max(0, offset)
    kept = listings[start:start + max(1, min(limit, LIST_MAX))]
    return kept, max(0, len(listings) - start - len(kept))


def _shown_text(message: ChatMessage) -> str:
    """A page's text is shown to the user (god mode's Stage), where the marker on a screen
    result is noise. The stored message keeps it."""
    if is_screen_message(message):
        return message.content.removeprefix(SCREEN_MARKER)
    return message.content


def read_page(thread: ChatThread, *, before: int | None = None,
              limit: int = PAGE_DEFAULT) -> ChatPage:
    """One page of a chat, newest first. `before` is a message position from an earlier
    page; one past the end (a chat rewound since) simply means "from the end"."""
    end = len(thread.messages) if before is None else max(0, min(before, len(thread.messages)))
    candidates = [(index, message) for index, message in readable_messages(thread) if index < end]
    chosen = candidates[-max(1, min(limit, PAGE_MAX)):]
    if not chosen:
        return ChatPage(messages=[], next_before=None, tool_calls_omitted=0)
    lowest = chosen[0][0]
    omitted = sum(len(message.metadata.get("tool_events") or [])
                  for message in thread.messages[lowest:end])
    return ChatPage(
        messages=[PageMessage(index=index, role=message.role,
                              text=clip(one_line(_shown_text(message)), MESSAGE_CLIP),
                              timestamp=message.timestamp)
                  for index, message in reversed(chosen)],
        next_before=lowest if len(candidates) > len(chosen) else None,
        tool_calls_omitted=omitted)


def summarize_chat(thread: ChatThread, *, anchor_md: str | None,
                   progress: dict[str, object] | None) -> str:
    """A short account of a chat from what is already stored: no model call. A long chat
    has a recap and a compaction summary; a short one falls back to its own messages."""
    readable = readable_messages(thread)
    first = next(((index, message) for index, message in readable if message.role == "user"),
                 None)
    latest = [(index, message) for index, message in readable[-4:]
              if first is None or index != first[0]]
    sections: list[str] = []
    if thread.recap.strip():
        sections.append(f"Recap:\n{thread.recap.strip()}")
    if anchor_md and anchor_md.strip():
        sections.append(f"Earlier, compacted:\n{clip(anchor_md.strip(), 1200)}")
    if progress:
        sections.append(f"Running now:\n{clip(json.dumps(progress, sort_keys=True), 600)}")
    if first is not None:
        sections.append(f"First request:\n{clip(one_line(first[1].content), 300)}")
    if latest:
        lines = [f"{message.role}: {clip(one_line(message.content), 300)}" for _, message in latest]
        sections.append("Latest:\n" + "\n".join(lines))
    return "\n\n".join(sections) or "This chat has no messages yet."


def last_answer(thread: ChatThread) -> tuple[str, str]:
    """The user's newest request and what the agent finally answered to it, in full; ""
    for an answer that isn't there."""
    at = max((index for index, message in readable_messages(thread) if message.role == "user"),
             default=-1)
    if at < 0:
        return "", ""
    answer = next((message.content for index, message in reversed(readable_messages(thread))
                   if index > at and message.role == "agent"), "")
    return thread.messages[at].content, answer


def _snippet(text: str, term: str) -> str:
    flat = one_line(text)
    found = flat.casefold().find(term)
    start = max(0, min(found, len(flat)) - _SNIPPET_LEAD)
    end = min(len(flat), start + SNIPPET_CHARS)
    return ("…" if start else "") + flat[start:end] + ("…" if end < len(flat) else "")


def search_chats(store: ChatThreadStore, workspace: str, query: str, *,
                 exclude_thread_id: str, limit: int = SEARCH_DEFAULT) -> list[SearchHit]:
    """Messages containing every word of the query as plain text, newest first, a couple
    per chat. Matching is literal: no pattern syntax, so punctuation is safe."""
    terms = query.casefold().split()
    if not terms:
        raise ValueError("query is empty")
    hits: list[SearchHit] = []
    for thread in store.list_threads(workspace, light=True):
        if thread.thread_id == exclude_thread_id:
            continue
        matched = [(index, message) for index, message in readable_messages(thread)
                   if all(term in message.content.casefold() for term in terms)]
        hits.extend(SearchHit(
            thread_id=thread.thread_id, title=thread.title, index=index, role=message.role,
            snippet=_snippet(message.content, terms[0]), timestamp=message.timestamp)
            for index, message in matched[-HITS_PER_CHAT:])
    hits.sort(key=lambda hit: (hit.timestamp, hit.index), reverse=True)
    return hits[:max(1, min(limit, SEARCH_MAX))]
