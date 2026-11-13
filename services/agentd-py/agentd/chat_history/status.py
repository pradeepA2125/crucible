"""One line saying what a running chat is doing, for status lists and the driver's tiles
(god mode spec, "New backend data"). Built only from the progress snapshot, which holds
tool names, file paths, todo titles and card kinds: never tool output."""
from __future__ import annotations

ACTIVITY_MAX = 120


def _one_line(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= ACTIVITY_MAX else flat[:ACTIVITY_MAX - 1] + "…"


def activity_line(snapshot: dict[str, object] | None) -> str:
    """"" for a chat with no running turn. Otherwise the most specific thing known: a card
    it waits on, the todo in progress, the latest tool, or just that it is thinking."""
    if snapshot is None:
        return ""
    waiting = snapshot.get("waiting_on")
    if isinstance(waiting, list) and waiting:
        return (f"Waiting on a {waiting[0]} card" if len(waiting) == 1
                else f"Waiting on {len(waiting)} cards")
    todos = snapshot.get("todos")
    for todo in todos if isinstance(todos, list) else []:
        if isinstance(todo, dict) and todo.get("status") == "in_progress" and todo.get("title"):
            return _one_line(str(todo["title"]))
    tools = snapshot.get("recent_tools")
    last = tools[-1] if isinstance(tools, list) and tools else None
    if isinstance(last, dict) and last.get("tool"):
        path = last.get("path")
        return _one_line(f"{last['tool']} {path}" if path else str(last["tool"]))
    return "Thinking"
