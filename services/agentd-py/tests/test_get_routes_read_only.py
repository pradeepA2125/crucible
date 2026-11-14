"""Every GET route is reviewed read-only (spec §4). A cross-site <img>/<script> GET
carries no Origin and is stopped only by the token, so a GET must never write.
A new GET route fails this test until its handler is reviewed and added here."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "agentd"

REVIEWED_READ_ONLY_GET_ROUTES = frozenset({
    ("api/routes.py", "/channels/{channel_id}/stream"),  # creates an empty replay entry
    ("api/routes.py", "/chat/attention"),
    # SELECT metadata + existing process/session state; no cursor/work mutation.
    ("api/routes.py", "/chat/activity"),
    ("api/routes.py", "/chat/lifecycle"),  # bounded metadata SELECT and existing registries only
    ("api/routes.py", "/chat/threads/{thread_id}/gate-decision"),  # bounded SELECT only
    ("api/routes.py", "/chat/threads"),
    # Bounded reads of stored chats for the god mode driver; no state is touched.
    ("api/routes.py", "/chat/history/search"),
    ("api/routes.py", "/chat/threads/{thread_id}/summary"),
    ("api/routes.py", "/chat/threads/{thread_id}/page"),
    ("api/routes.py", "/chat/threads/{thread_id}"),
    ("api/routes.py", "/chat/threads/{thread_id}/agents"),
    ("api/routes.py", "/chat/threads/{thread_id}/agents/{agent_id}"),
    ("api/routes.py", "/chat/threads/{thread_id}/checkpoints"),  # SELECT only, no controller blobs
    ("api/routes.py", "/chat/threads/{thread_id}/checkpoints/{seq}/baseline"),
    # Bounded no-follow read of a path the checkpoint itself recorded.
    ("api/routes.py", "/chat/threads/{thread_id}/checkpoints/{seq}/baseline/file"),
    ("api/routes.py", "/chat/threads/{thread_id}/live"),
    ("api/routes.py", "/chat/threads/{thread_id}/conversation/{message_id}"),
    ("api/routes.py", "/chat/threads/{thread_id}/rewind-preview"),
    ("api/routes.py", "/chat/threads/{thread_id}/sessions/{session_id}/transcript"),
    ("api/routes.py", "/chat/threads/{thread_id}/usage"),
    ("api/routes.py", "/chat/threads/{thread_id}/images/{asset_id}"),  # bounded reads only
    ("api/routes.py", "/chat/threads/{thread_id}/teams"),
    ("api/routes.py", "/chat/threads/{thread_id}/teams/{team_id}"),
    ("api/routes.py", "/config"),
    ("api/routes.py", "/index/status"),
    ("api/routes.py", "/mcp/servers"),
    ("api/routes.py", "/memory"),
    ("api/routes.py", "/memory/inspect"),
    # Reads existing thread/workspace membership and curation state only. It
    # never constructs a store, starts a worker, refreshes a model or retries jobs.
    ("api/routes.py", "/memory/curation"),
    ("api/routes.py", "/memory/snapshot"),  # existing durable store; scoped SELECT only
    ("api/routes.py", "/memory/{memory_id}/chain"),
    ("api/routes.py", "/skills"),
    ("api/routes.py", "/tasks/{task_id}"),
    ("api/routes.py", "/tasks/{task_id}/artifacts"),
    ("api/routes.py", "/tasks/{task_id}/events"),
    ("api/routes.py", "/tasks/{task_id}/result"),
    ("api/routes.py", "/tasks/{task_id}/stream-patch"),
    ("api/routes.py", "/workspaces/env-profile"),
    ("api/agents_routes.py", "/agents"),  # reads the catalog; trust/writes are POST/PUT/DELETE
    ("api/sandbox_routes.py", "/sandbox"),  # status and the workspace's two JSON files
    # Hashes and reads the trust-gated files and trust.json; writes nothing.
    ("api/project_trust_routes.py", "/project-trust"),
    ("api/chatgpt_auth_routes.py", "/attempts/{attempt_id}"),  # in-memory status only
    # Reads records, returns summaries without tokens. Model listing (may refresh, i.e.
    # write) is deliberately POST.
    ("api/chatgpt_auth_routes.py", "/registrations"),
    # Reviewed while running the full redesign regressions; these baseline
    # handlers read in-memory status / public account summaries, without refresh.
    ("api/claude_auth_routes.py", "/attempts/{attempt_id}"),
    ("api/claude_auth_routes.py", "/registrations"),
    # Reads the index snapshot (mtime-cached) for project names; writes nothing.
    ("api/routes.py", "/voice/vocabulary"),
    ("main.py", "/health"),
    ("main.py", "/v1/project/session"),  # in-memory public identity only, never keys or writes
})


def _get_routes() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in ROOT.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for deco in node.decorator_list:
                if (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Attribute)
                        and deco.func.attr in {"get", "api_route"} and deco.args
                        and isinstance(deco.args[0], ast.Constant)):
                    found.add((path.relative_to(ROOT).as_posix(), deco.args[0].value))
    return found


def test_every_get_route_is_reviewed() -> None:
    unreviewed = _get_routes() - REVIEWED_READ_ONLY_GET_ROUTES
    assert unreviewed == set(), f"review these GET routes for side effects: {unreviewed}"


def test_the_allowlist_has_no_stale_entries() -> None:
    assert REVIEWED_READ_ONLY_GET_ROUTES - _get_routes() == set()
