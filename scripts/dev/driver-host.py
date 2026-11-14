#!/usr/bin/env python3
"""Stand-in for the desktop app, for trying the god mode driver backend by hand.

The real app (god mode plan 4) long-polls the driver backend for requests and carries each
one out against the right project's backend. This does the same for ONE project, so the
driver can be exercised with two backends and no app:

    python3 scripts/dev/driver-host.py \\
        --driver http://127.0.0.1:8001 --project http://127.0.0.1:8000 \\
        --workspace /path/to/project

Development tool only: one project, no admission rules, no waking, open_chat is a no-op.
Standard library only.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _backend_auth import auth_headers, backend_url  # noqa: E402

PROJECT_ID = "p1"


class Refused(Exception):
    """Answered to the driver as {ok: false, error}."""


class Backend:
    def __init__(self, base: str) -> None:
        self.base = backend_url(base)
        self.headers = {**auth_headers(self.base), "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: object = None, *, query: dict | None = None,
             timeout: float = 60, read: bool = True) -> tuple[int, object]:
        url = f"{self.base}/v1{path}"
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers=self.headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                # A started turn answers with an event stream: the turn is detached, so
                # the headers are all this needs.
                return response.status, (json.loads(response.read() or b"null") if read else None)
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                return error.code, json.loads(raw)
            except ValueError:
                return error.code, raw.decode(errors="replace")


class Host:
    def __init__(self, project: Backend, workspace: str) -> None:
        self.project = project
        self.workspace = workspace
        self.name = Path(workspace).name

    def _ok(self, status: int, body: object) -> dict:
        if status != 200 or not isinstance(body, dict):
            raise Refused(f"The project's backend answered {status}.")
        return body

    def _threads(self) -> list[dict]:
        status, body = self.project.call(
            "GET", "/chat/threads", query={"workspace": self.workspace})
        return self._ok(status, body)["threads"]

    def list_projects(self, _args: dict) -> dict:
        return {"projects": [{"id": PROJECT_ID, "name": self.name, "state": "loaded",
                              "drivable": True, "reason": ""}]}

    def list_chats(self, args: dict) -> dict:
        threads = sorted(self._threads(), key=lambda t: t["updated_at"], reverse=True)
        offset, limit = int(args.get("offset") or 0), int(args.get("limit") or 20)
        page = threads[offset:offset + limit]
        return {"remaining": max(0, len(threads) - offset - len(page)), "chats": [{
            "project": PROJECT_ID, "project_name": self.name, "chat_id": t["thread_id"],
            "title": t["title"],
            "state": ("waiting" if t.get("pending_gates") else
                      "working" if t.get("turn_active") else "idle"),
            "gate_kinds": t.get("gate_kinds") or [],
            "last_outcome": (t.get("last_turn") or {}).get("outcome"),
            "updated_at": t["updated_at"], "message_count": t["message_count"]} for t in page]}

    def search_chats(self, args: dict) -> dict:
        status, body = self.project.call("GET", "/chat/history/search", query={
            "workspace": self.workspace, "query": args["query"], "limit": args.get("limit")})
        hits = self._ok(status, body)["hits"]
        return {"hits": [{**hit, "project": PROJECT_ID, "project_name": self.name}
                         for hit in hits]}

    def chat_summary(self, args: dict) -> dict:
        status, body = self.project.call("GET", f"/chat/threads/{args['chat_id']}/summary")
        if status == 404:
            raise Refused("That chat no longer exists.")
        return self._ok(status, body)

    def read_chat(self, args: dict) -> dict:
        status, body = self.project.call("GET", f"/chat/threads/{args['chat_id']}/page", query={
            "before": args.get("before"), "limit": args.get("limit")})
        if status == 404:
            raise Refused("That chat no longer exists.")
        return self._ok(status, body)

    def _routed(self, args: dict) -> dict:
        return {"reading": args["reading"], "marked": args["marked"]}

    def start_chat(self, args: dict) -> dict:
        status, body = self.project.call("POST", "/chat/threads", {
            "workspace": self.workspace, "title": "New Chat"})
        chat_id = self._ok(status, body)["thread_id"]
        self.send_to_chat({**args, "chat_id": chat_id})
        return {"chat_id": chat_id, "title": " ".join(args["reading"].split())[:50]}

    def send_to_chat(self, args: dict) -> dict:
        chat_id = args["chat_id"]
        status, body = self.project.call("POST", f"/chat/threads/{chat_id}/message", {
            "content": args["utterance"], "driver": self._routed(args)}, read=False)
        if status == 200:
            return {"delivered": "started"}
        detail = body.get("detail") if isinstance(body, dict) else None
        if status == 409 and isinstance(detail, dict) and detail.get("code") == "turn_active":
            status, body = self.project.call("POST", f"/chat/threads/{chat_id}/conversation", {
                "message_id": uuid.uuid4().hex, "text": args["utterance"], "intent": "steer",
                "expected_turn_id": detail.get("active_turn_id"),
                "expected_process_id": self._owned_process_id(),
                "driver": self._routed(args)})
            if status == 200:
                return {"delivered": "correction"}
        if status == 404:
            raise Refused("That chat no longer exists.")
        raise Refused(f"The project's backend refused the request ({status}).")

    def _owned_process_id(self) -> str:
        """Corrections are only accepted from a client that has claimed the project's
        approval mode, as the real app does. Claims it, keeping the current mode."""
        status, config = self.project.call("GET", "/config")
        approval = self._ok(status, config)["approval"]
        if not approval.get("owned"):
            self.project.call("PUT", "/chat/approval-mode", {
                "auto_accept": approval["auto_accept"], "shell_policy": approval["shell_policy"],
                "resolve_waiting": False, "expected_process_id": approval["process_id"],
                "expected_version": approval["version"]})
        return str(approval["process_id"])

    def stop_chat(self, args: dict) -> dict:
        status, body = self.project.call("POST", f"/chat/threads/{args['chat_id']}/stop")
        return {"stopped": bool(self._ok(status, body).get("ok"))}

    def open_chat(self, _args: dict) -> dict:
        return {"opened": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--driver", required=True, help="driver backend URL")
    parser.add_argument("--project", required=True, help="project backend URL")
    parser.add_argument("--workspace", required=True, help="the project backend's workspace path")
    options = parser.parse_args()
    driver, host = Backend(options.driver), Host(Backend(options.project), options.workspace)
    _, thread = driver.call("POST", "/driver/thread")
    print(f"driver thread: {thread}", flush=True)
    while True:
        _, taken = driver.call("POST", "/driver/requests/take", {"wait": 25}, timeout=40)
        for request in (taken or {}).get("requests", []):
            op, args = request["op"], request["args"]
            try:
                answer: dict = {"ok": True, "result": getattr(host, op)(args)}
            except Refused as refused:
                answer = {"ok": False, "error": str(refused)}
            except Exception as error:  # noqa: BLE001 — a dev tool reports and keeps serving
                answer = {"ok": False, "error": f"The stand-in host failed: {error}"}
            print(f"{op} {json.dumps(args)[:160]} -> {'ok' if answer['ok'] else answer['error']}",
                  flush=True)
            driver.call("POST", f"/driver/requests/{request['id']}/result", answer)


if __name__ == "__main__":
    main()
