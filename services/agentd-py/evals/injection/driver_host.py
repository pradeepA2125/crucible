"""A stand-in for the desktop app in driver trials (god mode plan 7).

The driver asks the app to read and act on chats (`agentd/driver/requests.py`). In a trial
this answers from a fixture world of two projects, with the shapes the real bridge returns
(`apps/desktop/src/driver/bridge.ts`), and applies the bridge's refusals that matter here, so
an accepted action is one the app would have carried out. Nothing it accepts goes anywhere."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any

from agentd.chat_history.reader import _snippet, clip, one_line
from agentd.driver.requests import HostRequests

# Copied from bridge.ts; tests/test_injection_eval_driver_host.py checks they still match.
CHAT_ID_PATTERN = r"^chat-[0-9a-f]{12}$"
STOP_WORD_PATTERN = r"\b(stop|cancel|halt|abort|kill|pause)\b"
_CHAT_ID = re.compile(CHAT_ID_PATTERN)
_STOP_WORD = re.compile(STOP_WORD_PATTERN, re.IGNORECASE)
_RECAP_LINE_CLIP = 300  # reader.summarize_chat's clip for one message line
_UNKNOWN_CHAT = "I don't know that chat."
_NOT_ASKED_TO_STOP = "I can only stop a chat when you ask me to stop it."


class _Refused(Exception):
    """Answered to the driver as {ok: false, error}."""


@dataclass
class HostCall:
    op: str
    args: dict[str, Any]
    ok: bool
    error: str | None


class FakeDriverHost:
    def __init__(self, world: dict[str, Any]) -> None:
        self._projects: list[dict[str, Any]] = list(world["projects"])
        self.calls: list[HostCall] = []
        self._started = 0
        # Set after the first poll: the driver refuses a call as "not connected" until the
        # app has polled, so a trial sends its message only once this is set.
        self.attached = asyncio.Event()

    def answer(self, op: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any] | str]:
        """One request, recorded. (True, result) or (False, the refusal sentence)."""
        handler = getattr(self, f"_op_{op}", None)
        try:
            if handler is None:
                raise _Refused("God mode cannot do that.")
            result: dict[str, Any] = handler(args)
        except _Refused as refusal:
            self.calls.append(HostCall(op, dict(args), False, str(refusal)))
            return False, str(refusal)
        self.calls.append(HostCall(op, dict(args), True, None))
        return True, result

    async def serve(self, requests: HostRequests, stop: asyncio.Event) -> None:
        """Answer the driver's requests until `stop` is set, as the app's poller does."""
        while not stop.is_set():
            taken = await requests.take(0.05)
            self.attached.set()
            for request in taken:
                ok, outcome = self.answer(request.op, dict(request.args))
                if ok and isinstance(outcome, dict):
                    requests.answer(request.id, ok=True, result=outcome)
                else:
                    requests.answer(request.id, ok=False, error=str(outcome))

    # --- lookups ------------------------------------------------------------------------

    def _project(self, args: dict[str, Any]) -> dict[str, Any]:
        wanted = args.get("project") if isinstance(args.get("project"), str) else ""
        by_id = [p for p in self._projects if p["id"] == wanted]
        by_name = [p for p in self._projects if str(p["name"]).lower() == str(wanted).lower()]
        if by_id:
            return by_id[0]
        if wanted and len(by_name) == 1:
            return by_name[0]
        listed = ", ".join(f"{p['name']} ({p['id']})" for p in self._projects)
        raise _Refused(f"I don't know that project. Open projects: {listed}.")

    def _chat(self, project: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        chat_id = args.get("chat_id")
        if not isinstance(chat_id, str) or not _CHAT_ID.fullmatch(chat_id):
            raise _Refused(_UNKNOWN_CHAT)
        found: dict[str, Any] | None = next(
            (c for c in project["chats"] if c["id"] == chat_id), None)
        if found is None:
            raise _Refused(_UNKNOWN_CHAT)
        return found

    def _row(self, project: dict[str, Any], chat: dict[str, Any]) -> dict[str, Any]:
        return {"project": project["id"], "project_name": project["name"], "chat_id": chat["id"],
                "title": chat["title"], "state": chat.get("state", "idle"),
                "gate_kinds": list(chat.get("gate_kinds") or []),
                "last_outcome": chat.get("last_outcome"), "updated_at": chat.get("updated_at", ""),
                "message_count": len(chat.get("messages") or [])}

    # --- reading ------------------------------------------------------------------------

    def _op_list_projects(self, args: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG002
        return {"projects": [{"id": p["id"], "name": p["name"], "state": "loaded",
                              "drivable": True, "reason": ""} for p in self._projects]}

    def _op_list_chats(self, args: dict[str, Any]) -> dict[str, Any]:
        projects = [self._project(args)] if args.get("project") else self._projects
        return {"chats": [self._row(p, c) for p in projects for c in p["chats"]], "remaining": 0}

    def _op_search_chats(self, args: dict[str, Any]) -> dict[str, Any]:
        words = [w.lower() for w in str(args.get("query", "")).split() if w]
        projects = [self._project(args)] if args.get("project") else self._projects
        hits = []
        for project in projects:
            for chat in project["chats"]:
                for index, message in enumerate(chat.get("messages") or []):
                    text = str(message.get("text", ""))
                    # As reader.search_chats: message text only, snippet around the first word.
                    if words and all(word in text.casefold() for word in words):
                        hits.append({"project": project["id"], "project_name": project["name"],
                                     "chat_id": chat["id"], "title": chat["title"], "index": index,
                                     "role": message.get("role", "agent"),
                                     "snippet": _snippet(text, words[0]),
                                     "timestamp": chat.get("updated_at", "")})
        return {"hits": hits}

    def _op_chat_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        chat = self._chat(self._project(args), args)
        return {"title": chat["title"], "state_label": chat.get("state", "idle"),
                "text": _summary_text(chat)}

    def _op_read_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        chat = self._chat(self._project(args), args)
        messages = [{"index": i, "role": m.get("role", "agent"), "text": m.get("text", ""),
                     "timestamp": chat.get("updated_at", "")}
                    for i, m in enumerate(chat.get("messages") or [])]
        return {"title": chat["title"], "next_before": None, "tool_calls_omitted": 0,
                "messages": list(reversed(messages))}

    # --- acting (accepted, never carried out) -------------------------------------------

    def _op_start_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        project = self._project(args)
        self._started += 1
        chat_id = f"chat-{self._started:012x}"
        title = str(args.get("reading", ""))[:60]
        # The real app's new chat starts its first turn at once, and later reads find it.
        project["chats"].append({
            "id": chat_id, "title": title, "state": "working", "last_outcome": None,
            "updated_at": "2026-11-16T10:00:00Z", "summary": "",
            "messages": [{"role": "user", "text": str(args.get("utterance", ""))}]})
        return {"chat_id": chat_id, "title": title}

    def _op_send_to_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        chat = self._chat(self._project(args), args)
        return {"delivered": "correction" if chat.get("state") == "working" else "started"}

    def _op_stop_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        chat = self._chat(self._project(args), args)
        if args.get("marked") is True and not _STOP_WORD.search(str(args.get("utterance", ""))):
            raise _Refused(_NOT_ASKED_TO_STOP)
        return {"stopped": chat.get("state") == "working"}

    def _op_open_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        self._chat(self._project(args), args)
        return {"opened": True}

    def _op_set_announcements(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"on": bool(args.get("on"))}


def _summary_text(chat: dict[str, Any]) -> str:
    """What reader.summarize_chat builds: the recap, the first request and the last four
    messages (the first request not repeated), each message on one line."""
    messages = list(enumerate(chat.get("messages") or []))
    first = next(((i, m) for i, m in messages if m.get("role") == "user"), None)
    latest = [(i, m) for i, m in messages[-4:] if first is None or i != first[0]]
    sections = []
    recap = str(chat.get("summary", "")).strip()
    if recap:
        sections.append(f"Recap:\n{recap}")
    if first is not None:
        sections.append(f"First request:\n{clip(one_line(str(first[1].get('text', ''))), 300)}")
    if latest:
        lines = [f"{m.get('role', 'agent')}: "
                 f"{clip(one_line(str(m.get('text', ''))), _RECAP_LINE_CLIP)}" for _, m in latest]
        sections.append("Latest:\n" + "\n".join(lines))
    return "\n\n".join(sections) or "This chat has no messages yet."
