from __future__ import annotations

import base64
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from agentd.chat.approval import (
    ApprovalConflict,
    ApprovalManaged,
    ApprovalModeRequest,
    ApprovalState,
)
from agentd.chat.models import (
    ChatCommandDecisionRequest,
    ChatMcpDecisionRequest,
    ChatThread,
    GateAmbiguousError,
    GateNotFoundError,
    TeamPlanDecisionRequest,
    is_voice_message,
)
from agentd.chat.rewind import RewindStore, resolve_rewind_anchor
from agentd.domain.models import (
    AbortRequest,
    CommandDecision,
    CommandDecisionResponse,
    Diagnostic,
    McpToolDecision,
    PlanFeedbackRequest,
    RejectPatchRequest,
    ResumeTaskRequest,
    ResumeTaskResponse,
    ReviewPrefRequest,
    ScopeDecisionRequest,
    ScopeDecisionResponse,
    ShellPolicy,
    StepDecisionRequest,
    StepProgress,
    TaskArtifactEntry,
    TaskArtifactsResponse,
    TaskBudget,
    TaskCreateRequest,
    TaskCreateResponse,
    TaskEvent,
    TaskRecord,
    TaskResult,
    TaskStatus,
    TaskView,
    ValidationDecisionRequest,
    ValidationDecisionResponse,
)
from agentd.domain.state_machine import transition
from agentd.orchestrator.engine import AgentOrchestrator
from agentd.retrieval.artifact_client import RetrievalArtifactClient
from agentd.storage.base import TaskStore
from agentd.teams.validation import TeamInputError, TeamPlanConflict, TeamPlanInvalid
from agentd.workspace.shadow import ShadowWorkspaceManager

# Backend-internal ChatThread fields kept off the wire: seed substrate for the
# controller's KV-cache prefix, large and with no UI consumer (and a strict-Zod
# client would reject the unexpected keys).
if TYPE_CHECKING:
    from agentd.chat.controller import ChatController

_THREAD_INTERNAL_FIELDS = {"controller_conversation_history", "controller_retrieval_seed"}


class ProviderValidateRequest(BaseModel):
    backend: str
    model: str | None = None
    credentials: dict[str, str] = {}


class ProviderContextTestRequest(BaseModel):
    backend: str
    model: str | None = None
    credentials: dict[str, str] = {}
    context_window: int = Field(ge=1024, le=10_000_000)


class ProviderSwapRequest(BaseModel):
    backend: str
    model: str | None = None
    credentials: dict[str, str] = {}
    # Absent means "leave the window as it is" — a model-only hot-swap must not
    # reset what the user declared in Settings. Bounds are sanity rails, not model
    # facts: 0 would make every turn compact forever, and the ceiling catches a
    # fat-fingered extra digit before it silently disables compaction entirely.
    context_window: int | None = Field(default=None, ge=1024, le=10_000_000)
    # Absent means "leave the rung as it is", matching context_window: a model-only
    # hot-swap from the composer must not reset the dial. An unrecognized value is
    # a 400 rather than a silent fallback — the user picked something, and quietly
    # ignoring it is how a dial becomes a placebo.
    reasoning_effort: str | None = None


class McpUpsertRequest(BaseModel):
    entry: dict[str, object]
    disabled: list[str] = []


class McpDisabledRequest(BaseModel):
    disabled: list[str] = []


class McpSecretsRequest(BaseModel):
    # name -> value; null clears the saved value (the environment applies again).
    values: dict[str, str | None]
    disabled: list[str] = []


class McpToolFiltersRequest(BaseModel):
    enabled_tools: list[str] | None = None
    disabled_tools: list[str] = []
    disabled: list[str] = []


def _effort_support_payload(support: object) -> dict[str, object]:
    """EffortSupport to JSON. Sorted so the payload is stable across restarts and
    the frontend's dedup/diffing never sees spurious churn."""
    return support.payload()  # type: ignore[attr-defined]


def _to_task_result(task: TaskRecord) -> TaskResult:
    selected_patch = None
    patch_candidates = []
    if task.latest_patch_v2:
        patch_candidates = [*task.latest_patch_v2.candidates]
        if task.selected_candidate_id:
            selected_patch = next(
                (
                    item
                    for item in patch_candidates
                    if item.candidate_id == task.selected_candidate_id
                ),
                None,
            )
        if selected_patch is None and patch_candidates:
            selected_patch = patch_candidates[0]
    elif task.latest_patch:
        selected_patch = task.latest_patch

    plan_step_ids = [step.id for step in task.plan.steps] if task.plan else []
    completed_plan_step_ids = [
        step_id for step_id in task.completed_step_ids if step_id in plan_step_ids
    ]
    total_steps = len(plan_step_ids)
    completed_steps = len(completed_plan_step_ids)
    current_step_id: str | None = None
    if task.plan:
        for step in task.plan.steps:
            if step.id not in completed_plan_step_ids:
                current_step_id = step.id
                break

    step_progress = (
        StepProgress(
            total_steps=total_steps,
            completed_steps=completed_steps,
            remaining_steps=max(total_steps - completed_steps, 0),
            current_step_id=current_step_id,
        )
        if task.plan
        else None
    )

    return TaskResult(
        task_id=task.task_id,
        goal=task.goal,
        status=task.status,
        plan=task.plan,
        patch=selected_patch,
        patch_candidates=patch_candidates,
        selected_candidate_id=task.selected_candidate_id,
        modified_files=task.modified_files,
        diagnostics=task.diagnostics,
        promoted_at=task.promoted_at,
        shadow_workspace_path=task.shadow_workspace_path,
        step_progress=step_progress,
        execution_trace=task.execution_trace[-50:],
        artifacts_root_path=task.artifacts_root_path,
        plan_markdown=task.plan_markdown,
        resume_of_task_id=task.resume_of_task_id,
        failure_summary=task.failure_summary,
        run_summary=task.run_summary,
        task_narrative=task.task_narrative,
    )


def _to_task_view(task: TaskRecord) -> TaskView:
    return TaskView(
        task_id=task.task_id,
        goal=task.goal,
        status=task.status,
        modified_files=task.modified_files,
        diagnostics=task.diagnostics,
        plan_markdown=task.plan_markdown,
        resume_of_task_id=task.resume_of_task_id,
        failure_summary=task.failure_summary,
        run_summary=task.run_summary,
        task_narrative=task.task_narrative,
    )


def _list_task_artifacts(task: TaskRecord) -> list[TaskArtifactEntry]:
    root_value = task.artifacts_root_path
    if not root_value:
        return []

    root = Path(root_value)
    if not root.exists() or not root.is_dir():
        return []

    entries: list[TaskArtifactEntry] = []
    for file_path in sorted(path for path in root.rglob("*") if path.is_file()):
        relative = file_path.relative_to(root).as_posix()
        parts = relative.split("/")
        step_id: str | None = None
        attempt: int | None = None
        for part in parts:
            if part.startswith("step-"):
                step_id = part.removeprefix("step-")
            elif part.startswith("attempt-"):
                try:
                    attempt = int(part.removeprefix("attempt-"))
                except ValueError:
                    attempt = None

        name = file_path.name.lower()
        kind = "other"
        if "checkpoint" in name:
            kind = "checkpoint"
        elif "preflight" in name:
            kind = "preflight"
        elif "validation" in name:
            kind = "validation"
        elif "ranking" in name:
            kind = "ranking"
        elif "plan" in name:
            kind = "plan"
        elif "patch" in name:
            kind = "patch"

        candidate_id: str | None = None
        if "preflight-" in name:
            candidate_id = name.split("preflight-", maxsplit=1)[1].removesuffix(".json")
        elif "validation-" in name:
            candidate_id = name.split("validation-", maxsplit=1)[1].removesuffix(".json")

        entries.append(
            TaskArtifactEntry(
                relative_path=relative,
                kind=kind,  # type: ignore[arg-type]
                step_id=step_id,
                attempt=attempt,
                candidate_id=candidate_id,
            )
        )
    return entries


def build_router(
    store: TaskStore,
    orchestrator: AgentOrchestrator,
    workspace_manager: ShadowWorkspaceManager,
    retrieval_client: RetrievalArtifactClient | None = None,
    chat_agent: object | None = None,
    provider_runtime: object | None = None,
    mcp_manager: object | None = None,
    local_models: object | None = None,
) -> APIRouter:
    async def require_project_scope(request: Request) -> None:
        from agentd.project_ownership import OWNER
        if not OWNER.active or request.method in {"GET", "HEAD"}:
            return
        workspace = request.query_params.get("workspace")
        if workspace and Path(workspace).resolve() != Path(OWNER.root):
            raise HTTPException(409, "Mutation workspace differs from its owning project.")
        thread_id = request.path_params.get("thread_id")
        if thread_id and chat_agent is not None:
            thread = chat_agent._store.get_thread(thread_id)
            if thread is not None and Path(thread.workspace_path).resolve() != Path(OWNER.root):
                raise HTTPException(409, "Conversation belongs to another project.")
        task_id = request.path_params.get("task_id")
        if task_id:
            try:
                task = await store.get(task_id)
            except KeyError:
                return  # existing route owns the not-found response
            if Path(task.workspace_path).resolve() != Path(OWNER.root):
                raise HTTPException(409, "Task belongs to another project.")

    router = APIRouter(prefix="/v1", tags=["tasks"], dependencies=[Depends(require_project_scope)])

    def approval_report() -> dict[str, object]:
        read = getattr(chat_agent, "approval_state", None)
        return read().model_dump() if callable(read) else {"supported": False}

    def require_approval(expected: object) -> None:
        if expected is None:
            return  # old clients retain the original admission behavior
        if not isinstance(expected, str) or not expected:
            raise HTTPException(
                status_code=422, detail="expected_process_id must be a nonempty string")
        state = approval_report()
        if not state.get("owned") or state.get("process_id") != expected:
            raise HTTPException(status_code=409, detail={
                "code": "approval_not_confirmed", "process_id": state.get("process_id")})

    @router.get("/config")
    async def get_config() -> dict[str, object]:
        """Feature-flag capabilities for the frontend to gate task-path UI."""
        from agentd.chat.controller_factory import (
            is_controller_enabled,
            is_driver_mode,
            is_mcp_enabled,
            is_memory_enabled,
            is_skills_enabled,
            is_subagents_enabled,
            is_task_subsystem_enabled,
            is_teams_enabled,
        )
        from agentd.exec_sessions.config import is_exec_sessions_enabled
        from agentd.trust.config import is_injection_defense_enabled

        return {
            "approval": approval_report(),
            "shell_policy": getattr(getattr(chat_agent, "_shell_policy", None), "value", "ask"),
            "task_subsystem_enabled": is_task_subsystem_enabled(),
            "chat_controller_enabled": is_controller_enabled(),
            "code_context_mode": "on_demand",
            "memory_enabled": is_memory_enabled(),
            "local_models": (
                local_models.payload() if local_models is not None  # type: ignore[attr-defined]
                else {"embedder": {"state": "disabled", "error": None},
                      "reranker": {"state": "disabled", "error": None}}
            ),
            "skills_enabled": is_skills_enabled(),
            "mcp_enabled": is_mcp_enabled(),
            "driver_mode": is_driver_mode(),
            "exec_sessions_enabled": is_exec_sessions_enabled(),
            "subagents_enabled": is_subagents_enabled(),
            "teams_enabled": is_teams_enabled() and is_subagents_enabled(),
            "injection_defense": is_injection_defense_enabled(),
            "provider": (
                {
                    "backend": provider_runtime.backend,  # type: ignore[attr-defined]
                    "model": provider_runtime.model,  # type: ignore[attr-defined]
                    # Drives the composer's "Using ChatGPT plan" label (UI/UX guidelines).
                    # Only when it can serve requests: the backend starts on chatgpt
                    # before anyone signs in, which is not "using the plan".
                    "uses_chatgpt_plan": (
                        provider_runtime.backend == "chatgpt"  # type: ignore[attr-defined]
                        and not getattr(provider_runtime, "config_error", None)
                    ),
                    # The effective window — seeded from CRUCIBLE_MEMORY_WINDOW_TOKENS
                    # at startup, overwritten by a settings-panel save. The panel
                    # pre-fills its field from this, so what it shows is what the
                    # running process is actually using.
                    "context_window": provider_runtime.context_window,  # type: ignore[attr-defined]
                    "reasoning_effort": (
                        provider_runtime.reasoning_effort.value  # type: ignore[attr-defined]
                        if getattr(provider_runtime, "reasoning_effort", None) is not None
                        else None
                    ),
                    "reasoning_effort_support": _effort_support_payload(
                        await provider_runtime.effort_support()  # type: ignore[attr-defined]
                    ),
                    "reasoning_effort_note": provider_runtime.reasoning_effort_note,  # type: ignore[attr-defined]
                    # Present only when the configured provider could not be
                    # built at startup. The backend runs anyway so this route
                    # (and the settings UI that fixes it) stay reachable —
                    # see providers/unconfigured.py.
                    **(
                        {"error": provider_runtime.config_error}  # type: ignore[attr-defined]
                        if getattr(provider_runtime, "config_error", None)
                        else {}
                    ),
                }
                if provider_runtime is not None
                else None
            ),
        }

    @router.put("/config/provider")
    async def put_config_provider(body: ProviderSwapRequest) -> dict[str, object]:
        """Hot-swap the reasoning provider/model in-process (applies next turn).

        Known v1 limitation: the memory-harness summarizer keeps its
        construction-time transport until the next restart.
        """
        from agentd.providers.reasoning_effort import parse_effort
        from agentd.providers.validate import ProviderValidationError

        if provider_runtime is None:
            raise HTTPException(status_code=409, detail="provider hot-swap unavailable")

        requested_effort = None
        if body.reasoning_effort is not None:
            requested_effort = parse_effort(body.reasoning_effort)
            if requested_effort is None:
                raise HTTPException(
                    status_code=400,
                    detail=f"unknown reasoning_effort {body.reasoning_effort!r}",
                )
        try:
            result = await provider_runtime.swap(  # type: ignore[attr-defined]
                backend=body.backend,
                model=body.model,
                credentials=body.credentials or None,
                context_window=body.context_window,
                reasoning_effort=requested_effort,
                **({"reset_reasoning_effort": True}
                   if "reasoning_effort" in body.model_fields_set and body.reasoning_effort is None
                   else {}),
            )
        except (ProviderValidationError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, **result}

    @router.post("/providers/validate")
    async def validate_provider(body: ProviderValidateRequest) -> dict[str, object]:
        """One cheap ping against a (backend, model, credentials) triple.

        Always 200; `ok` is the signal — the setup wizard renders `error` verbatim.
        Credentials are request-scoped and never persisted or logged.
        """
        from agentd.providers.validate import ProviderValidationError, ping_provider

        try:
            result = await ping_provider(body.backend, body.model, body.credentials)
        except ProviderValidationError as exc:
            return {"ok": False, "error": str(exc)}
        # json_mode/warning are omitted rather than sent as nulls: they are only
        # meaningful for the backends that get probed, and an absent key reads
        # unambiguously as "nothing to say" on the client.
        payload: dict[str, object] = {"ok": True, "model": result.model}
        if result.json_mode is not None:
            payload["json_mode"] = result.json_mode
        if result.warning is not None:
            payload["warning"] = result.warning
        return payload

    @router.post("/providers/context-test")
    async def context_test(body: ProviderContextTestRequest) -> dict[str, object]:
        """Verify a DECLARED context window by passphrase recall.

        Always 200, like validate — `ok` says the call completed and `recalled`
        says the window is real. They are separate because a provider can return
        HTTP 200 with an empty answer for an over-long prompt (measured on NVIDIA
        NIM: a 600,058-token prompt, every token billed, completion_tokens: 1).

        Expensive and opt-in: one full window of input tokens per call. Never
        invoked as part of a save. Credentials are request-scoped, never persisted.
        """
        from agentd.providers.context_probe import run_context_test

        result = await run_context_test(
            backend=body.backend,
            model=body.model,
            credentials=body.credentials or None,
            window_tokens=body.context_window,
        )
        # Omit-when-nothing-to-say, mirroring validate_provider: an absent key reads
        # unambiguously as "no information" on the client.
        payload: dict[str, object] = {"ok": result.ok, "recalled": result.recalled}
        if result.prompt_tokens is not None:
            payload["prompt_tokens"] = result.prompt_tokens
            payload["exact"] = result.exact
        if result.error is not None:
            payload["error"] = result.error
        return payload

    def _mcp_server_listing() -> dict[str, object]:
        from agentd.mcp.admin import read_raw_servers
        from agentd.mcp.config import TOOL_FILTERS_MALFORMED, parse_tool_filters
        from agentd.mcp.secrets import secret_references

        if mcp_manager is None:
            return {"enabled": False, "servers": []}
        secrets = mcp_manager.secrets  # type: ignore[attr-defined]
        statuses = {s.name: s for s in mcp_manager.statuses()}  # type: ignore[attr-defined]
        inventory = mcp_manager.tool_inventory()  # type: ignore[attr-defined]
        # An untrusted mcp.json connects nothing; its servers are listed for review.
        trusted = mcp_manager.loader.is_trusted()  # type: ignore[attr-defined]
        servers = []
        for name, entry in read_raw_servers(
            mcp_manager.loader.config_path  # type: ignore[attr-defined]
        ).items():
            status = statuses.get(name)
            # The loader skips a malformed entry; never pass its raw values on, or the
            # client's schema rejects the whole listing and Settings cannot load.
            filters = parse_tool_filters(entry)
            transport = str(
                entry.get("type") or ("stdio" if entry.get("command") else "http")
            )
            servers.append(
                {
                    "name": name,
                    "transport": transport,
                    "enabled_in_file": entry.get("enabled") is True,
                    "state": (status.state if status else
                              "not_connected" if trusted else "untrusted"),
                    "detail": (getattr(status, "detail", None) if status
                               else TOOL_FILTERS_MALFORMED if filters is None else None),
                    "tool_count": getattr(status, "tool_count", 0) if status else 0,
                    "tools": [t.model_dump() for t in inventory.get(name, [])],
                    "enabled_tools": (filters or {}).get("enabled_tools"),
                    "disabled_tools": (filters or {}).get("disabled_tools", []),
                    # Names and where each value comes from; never a value.
                    "secrets": [
                        {"name": var, "source": "saved" if secrets.get(var) is not None
                         else "environment" if var in os.environ else None}
                        for var in secret_references(entry)
                    ],
                }
            )
        return {"enabled": True, "trusted": trusted, "servers": servers}

    @router.get("/mcp/servers")
    async def list_mcp_servers() -> dict[str, object]:
        return _mcp_server_listing()

    @router.put("/mcp/servers/{name}")
    async def put_mcp_server(name: str, body: McpUpsertRequest) -> dict[str, object]:
        from agentd.mcp.admin import upsert_server

        if mcp_manager is None:
            raise HTTPException(status_code=409, detail="MCP is disabled")
        try:
            upsert_server(
                mcp_manager.loader.config_path, name, body.entry  # type: ignore[attr-defined]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await mcp_manager.reconcile(  # type: ignore[attr-defined]
            mcp_manager.loader.load(),  # type: ignore[attr-defined]
            disabled=frozenset(body.disabled),
        )
        return _mcp_server_listing()

    @router.delete("/mcp/servers/{name}")
    async def delete_mcp_server(name: str, body: McpDisabledRequest) -> dict[str, object]:
        from agentd.mcp.admin import remove_server

        if mcp_manager is None:
            raise HTTPException(status_code=409, detail="MCP is disabled")
        if not remove_server(mcp_manager.loader.config_path, name):  # type: ignore[attr-defined]
            raise HTTPException(status_code=404, detail=f"no MCP server named {name!r}")
        await mcp_manager.reconcile(  # type: ignore[attr-defined]
            mcp_manager.loader.load(),  # type: ignore[attr-defined]
            disabled=frozenset(body.disabled),
        )
        return _mcp_server_listing()

    @router.put("/mcp/servers/{name}/tools")
    async def put_mcp_server_tools(name: str, body: McpToolFiltersRequest) -> dict[str, object]:
        from agentd.mcp.admin import set_tool_filters

        if mcp_manager is None:
            raise HTTPException(status_code=409, detail="MCP is disabled")
        if not set_tool_filters(
            mcp_manager.loader.config_path,  # type: ignore[attr-defined]
            name, body.enabled_tools, body.disabled_tools,
        ):
            raise HTTPException(status_code=404, detail=f"no MCP server named {name!r}")
        await mcp_manager.reconcile(  # type: ignore[attr-defined]
            mcp_manager.loader.load(),  # type: ignore[attr-defined]
            disabled=frozenset(body.disabled),
        )
        return _mcp_server_listing()

    @router.put("/mcp/secrets")
    async def put_mcp_secrets(body: McpSecretsRequest) -> dict[str, object]:
        """Saves values for ${VAR} references, then reconnects only the servers using them.
        The host persists them (keychain / SecretStorage); the backend keeps them in memory."""
        if mcp_manager is None:
            raise HTTPException(status_code=409, detail="MCP is disabled")
        try:
            mcp_manager.secrets.update(body.values)  # type: ignore[attr-defined]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await mcp_manager.reconnect_using(  # type: ignore[attr-defined]
            frozenset(body.values), disabled=frozenset(body.disabled)
        )
        return _mcp_server_listing()

    @router.post("/mcp/servers/{name}/reconnect")
    async def reconnect_mcp_server(name: str, body: McpDisabledRequest) -> dict[str, object]:
        if mcp_manager is None:
            raise HTTPException(status_code=409, detail="MCP is disabled")
        await mcp_manager.reconnect(  # type: ignore[attr-defined]
            name, disabled=frozenset(body.disabled)
        )
        return _mcp_server_listing()

    @router.get("/skills")
    async def list_skills(workspace: str) -> dict:
        """Read-only skill catalog for the composer's /-autocomplete (gated by the flag)."""
        from agentd.chat.controller_factory import is_skills_enabled

        if not is_skills_enabled():
            return {"skills": []}
        from agentd.skills.loader import SkillCatalogLoader

        # Untrusted skills are listed so the composer can grey them out and offer review.
        loader = SkillCatalogLoader(workspace)
        trusted = loader.is_trusted()
        return {"skills": [{"name": m.name, "description": m.description, "trusted": trusted}
                           for m in loader.load_untrusted()]}

    # ------------------------------------------------------------------
    # Phase 3 — read-only memory inspector (no mutation; gated by the memory flag).
    # Self-resolve the store + workspace from env (no build_router signature change).
    # ------------------------------------------------------------------
    def _memory_store():  # noqa: ANN202 — mypy infers MemoryStore from the return
        from agentd.memory.config import MemoryConfig
        from agentd.memory.store import MemoryStore

        return MemoryStore(MemoryConfig.from_env(os.environ).db_path)

    @router.get("/memory")
    async def browse_memories(
        scope_kind: str, scope_id: str, kind: str | None = None, include_retired: bool = False,
    ) -> list[dict]:
        from agentd.chat.controller_factory import is_memory_enabled

        if not is_memory_enabled():
            return []
        st = _memory_store()
        return [m.model_dump(mode="json")
                for m in st.list_memories(scope_kind, scope_id, kind, include_retired)]

    @router.get("/memory/{memory_id}/chain")
    async def memory_chain(memory_id: str) -> list[dict]:
        from agentd.chat.controller_factory import is_memory_enabled

        if not is_memory_enabled():
            return []
        return [m.model_dump(mode="json")
                for m in _memory_store().get_supersede_chain(memory_id)]

    @router.get("/memory/snapshot")
    async def memory_snapshot(thread_id: str) -> dict:
        from agentd.chat.controller_factory import is_memory_enabled

        chat_store = getattr(chat_agent, "_store", None)
        thread = chat_store.get_thread(thread_id) if chat_store is not None else None
        workspace = os.getenv("CRUCIBLE_WORKSPACE_PATH", "")
        if thread is None or thread.workspace_path != workspace:
            raise HTTPException(status_code=404, detail="Thread not found")
        harness = getattr(chat_agent, "_memory_harness", None)
        if not is_memory_enabled():
            return {"pipeline": "disabled", "status": "disabled", "memories": []}
        if harness is None:
            return {"pipeline": "unavailable", "status": "unavailable", "memories": []}
        if not harness.recall_v2:
            return {"pipeline": "legacy", "status": "ready", "memories": []}
        store = harness.durable_store
        if store is None:
            return {"pipeline": "durable", "status": "unavailable", "memories": []}
        context = harness.scope_context(thread_id)
        return {
            "pipeline": "durable", "status": "ready",
            "memories": [m.model_dump(mode="json") for m in
                         store.list_memories(context, include_retired=True)],
        }

    @router.get("/memory/curation")
    async def inspect_curation(thread_id: str) -> dict:
        # Resolve only this backend's workspace and known human thread; never a
        # bare machine-wide entry/source ID supplied by another repository.
        chat_store = getattr(chat_agent, "_store", None)
        thread = chat_store.get_thread(thread_id) if chat_store is not None else None
        ws = os.getenv("CRUCIBLE_WORKSPACE_PATH", "")
        if thread is None or thread.workspace_path != ws:
            raise HTTPException(status_code=404, detail="Thread not found")
        harness = getattr(chat_agent, "_memory_harness", None)
        if harness is None:
            return {"enabled": False, "status": "disabled", "last_mseq": 0}
        return harness.curation_status(thread_id)

    @router.get("/memory/inspect")
    async def inspect_recall(thread_id: str) -> dict:
        import glob

        from agentd.chat.controller_factory import is_memory_enabled
        from agentd.runtime.artifacts import chat_turn_artifacts_root

        if not is_memory_enabled():
            return {"entries": []}
        ws = os.getenv("CRUCIBLE_WORKSPACE_PATH", "")
        # turn_id="" is a no-op path join, so this is already …/chat/<thread>/ — the turn_id
        # dirs are the glob's `*` level. (Taking .parent here drops to …/chat/ and the glob
        # then probes one level too shallow, matching nothing.)
        base = chat_turn_artifacts_root(thread_id, "", ws)
        files = sorted(glob.glob(str(base / "*" / "memory-recall-*.json")), key=os.path.getmtime)
        if not files:
            return {"entries": []}
        with open(files[-1]) as f:
            return json.loads(f.read())

    # Guards against two concurrent plan-feedback calls for the same task.
    # Safe without a lock: asyncio is single-threaded; the check+add happens
    # with no await in between, so no other coroutine can interleave.
    _in_flight_feedback: set[str] = set()

    # Guards against concurrent resume calls for the same PARENT task_id.
    _in_flight_resume: set[str] = set()

    # Guards against concurrent scope-decision posts for the same task_id.
    _in_flight_scope: set[str] = set()
    _in_flight_validation: set[str] = set()
    _in_flight_command: set[str] = set()

    @router.get("/workspaces/env-profile")
    async def get_env_profile(workspace: str) -> dict:
        from agentd.env.profile_store import EnvProfileStore
        ws = Path(workspace)
        if not ws.is_dir():
            raise HTTPException(
                status_code=400, detail=f"workspace not a directory: {workspace}"
            )
        profile = EnvProfileStore().read(ws)
        if profile is None:
            raise HTTPException(status_code=404, detail="env profile not built")
        return json.loads(profile.model_dump_json())

    @router.post("/workspaces/env-profile")
    async def build_env_profile(workspace: str, channel_id: str | None = None) -> dict:
        """Force a rebuild of the workspace env profile.

        Uses the orchestrator's ensurer so SSE events (env_profile_building /
        env_profile_built) fire just like a task-triggered build. When
        channel_id is supplied, events route there; otherwise they land on the
        workspace path (no UI subscriber by default).
        """
        from agentd.env.profile_store import EnvProfileStore
        ws = Path(workspace)
        if not ws.is_dir():
            raise HTTPException(
                status_code=400, detail=f"workspace not a directory: {workspace}"
            )
        # Wipe the existing profile so ensure()'s is_stale check doesn't short-circuit.
        store = EnvProfileStore()
        profile_path = store.path_for(ws)
        if profile_path.is_file():
            profile_path.unlink()
        await orchestrator._env_ensurer.ensure(ws, channel_id=channel_id)
        profile = store.read(ws)
        if profile is None:
            raise HTTPException(status_code=500, detail="env profile build failed")
        return json.loads(profile.model_dump_json())

    @router.post("/tasks", response_model=TaskCreateResponse)
    async def create_task(request: TaskCreateRequest) -> TaskCreateResponse:
        import asyncio

        from agentd.project_ownership import OWNER
        if OWNER.active and Path(request.workspace_path).resolve()!=Path(OWNER.root):
            raise HTTPException(409,"Task workspace differs from its owning project.")
        if OWNER.active and not OWNER.trusted and str(request.shell_policy)=="allow_all":
            raise HTTPException(409,"Full access requires project trust.")
        task_id = f"task-{uuid4()}"
        # Per-task override > CRUCIBLE_STEP_REVIEW_AUTO_ACCEPT env > default True.
        _env_step_review_default = os.environ.get(
            "CRUCIBLE_STEP_REVIEW_AUTO_ACCEPT", "true",
        ).strip().lower() not in ("0", "false", "no", "off")
        step_review = (
            request.step_review_auto_accept
            if request.step_review_auto_accept is not None
            else _env_step_review_default
        )
        task = TaskRecord(
            task_id=task_id,
            goal=request.goal,
            workspace_path=request.workspace_path,
            mode=request.mode,
            budget=request.budget,
            step_review_auto_accept=step_review,
            shell_policy=request.shell_policy,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        await store.create(task)
        asyncio.create_task(orchestrator.run_task(task_id))
        return TaskCreateResponse(task_id=task_id)

    @router.post("/tasks/{task_id}/plan/feedback", response_model=TaskView)
    async def provide_plan_feedback(
        task_id: str,
        request: PlanFeedbackRequest,
    ) -> TaskView:
        import asyncio

        # Reject duplicate concurrent calls before any await — safe because there
        # is no await between the check and the add in asyncio's cooperative model.
        if task_id in _in_flight_feedback:
            raise HTTPException(
                status_code=409,
                detail=f"Task {task_id} already has a plan-feedback call in progress",
            )
        _in_flight_feedback.add(task_id)

        try:
            task = await store.get(task_id)
        except KeyError as exc:
            _in_flight_feedback.discard(task_id)
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if task.status != TaskStatus.AWAITING_PLAN_APPROVAL:
            _in_flight_feedback.discard(task_id)
            raise HTTPException(
                status_code=409,
                detail=f"Task {task_id} is not awaiting plan approval (status={task.status})",
            )

        # Mark running before create_task so SSE stream doesn't see the task as idle
        # during the race window between this return and continue_task's own add().
        orchestrator._running_tasks.add(task_id)

        async def _run_and_release() -> None:
            try:
                await orchestrator.continue_task(task_id, feedback=request.feedback)
            finally:
                orchestrator._running_tasks.discard(task_id)
                _in_flight_feedback.discard(task_id)

        asyncio.create_task(_run_and_release())

        return TaskView(
            task_id=task.task_id,
            goal=task.goal,
            status=task.status,
            modified_files=task.modified_files,
            diagnostics=task.diagnostics,
            plan_markdown=task.plan_markdown,
        )

    @router.get("/tasks/{task_id}", response_model=TaskView)
    async def get_task(task_id: str) -> TaskView:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return TaskView(
            task_id=task.task_id,
            goal=task.goal,
            status=task.status,
            modified_files=task.modified_files,
            diagnostics=task.diagnostics,
            plan_markdown=task.plan_markdown,
            resume_of_task_id=task.resume_of_task_id,
        )

    @router.get("/tasks/{task_id}/result", response_model=TaskResult)
    async def get_task_result(task_id: str) -> TaskResult:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return _to_task_result(task)

    @router.get("/tasks/{task_id}/events", response_model=list[TaskEvent])
    async def get_task_events_route(task_id: str) -> list[TaskEvent]:
        try:
            return await store.get_task_events(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/channels/{channel_id}/stream")
    async def stream_channel(channel_id: str) -> StreamingResponse:
        """Permissive SSE: subscribe to any broadcaster channel without
        requiring it to be a task_id. Used by env-profile route callers
        and other admin/dev tooling that need to observe workspace-level
        SSE events (env_profile_*) before any task exists."""

        async def event_generator():
            queue = orchestrator.broadcaster.subscribe(channel_id)
            try:
                while not queue.empty():
                    event = queue.get_nowait()
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("type") == "done":
                        return
                while True:
                    event = await queue.get()
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("type") == "done":
                        return
            finally:
                orchestrator.broadcaster.unsubscribe(channel_id, queue)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @router.get("/tasks/{task_id}/stream-patch")
    async def stream_task_patches(task_id: str) -> StreamingResponse:
        try:
            await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        # Statuses that will never produce more patch events — safe to close immediately.
        # AWAITING_PLAN_APPROVAL is intentionally excluded: right after plan approval the
        # task status is still AWAITING_PLAN_APPROVAL in the DB while continue_task is
        # starting in the background. Closing early here would miss all patch events.
        _DONE_STATUSES = {
            TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.ABORTED,
            TaskStatus.READY_FOR_REVIEW,
        }

        async def event_generator():
            import asyncio

            queue = orchestrator.broadcaster.subscribe(task_id)
            try:
                # Drain replay buffer first so late-connecting clients get history
                while not queue.empty():
                    event = queue.get_nowait()
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("type") == "done":
                        return

                # Only close immediately if the task is definitively done or waiting for
                # user input. Do NOT close just because _running_tasks is empty — there is
                # a race window between the route returning and the background coroutine
                # calling _running_tasks.add(), e.g. right after plan approval.
                if task_id not in orchestrator._running_tasks:
                    task = await store.get(task_id)
                    if task.status in _DONE_STATUSES:
                        yield f"data: {json.dumps({'type': 'done'})}\n\n"
                        return

                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        # Keep-alive ping — prevents Node.js fetch (undici) from
                        # dropping the connection during the silent gap while the
                        # model generates a large plan (no task-channel events for
                        # minutes), which would otherwise lose the
                        # AWAITING_PLAN_APPROVAL/plan event on slow inference.
                        yield ": ping\n\n"
                        continue
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("type") == "done":
                        break
            finally:
                orchestrator.broadcaster.unsubscribe(task_id, queue)

        return StreamingResponse(event_generator(), media_type="text/event-stream")

    @router.get("/tasks/{task_id}/artifacts", response_model=TaskArtifactsResponse)
    async def get_task_artifacts(task_id: str) -> TaskArtifactsResponse:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return TaskArtifactsResponse(
            task_id=task.task_id,
            artifacts_root_path=task.artifacts_root_path,
            entries=_list_task_artifacts(task),
        )

    @router.post("/tasks/{task_id}/cancel", response_model=TaskView)
    async def cancel_task(task_id: str) -> TaskView:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if task.status not in {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.ABORTED}:
            task = transition(task, TaskStatus.ABORTED, "cancelled by user")
            orchestrator._finalize_run_summary(task)
        await workspace_manager.cleanup(task)
        task.shadow_workspace_path = None
        await store.save(task)
        await workspace_manager.prune_checkpoints()

        return TaskView(
            task_id=task.task_id,
            goal=task.goal,
            status=task.status,
            modified_files=task.modified_files,
            diagnostics=task.diagnostics,
        )

    @router.post("/tasks/{task_id}/abort", response_model=TaskView)
    async def abort_task(task_id: str, request: AbortRequest) -> TaskView:
        """Cooperatively stop a RUNNING task. Sets the in-memory control's abort event (and
        the revert flag); the execution coroutine acknowledges it, owns the shadow/status,
        and transitions to ABORTED. Unlike /cancel this never touches the shadow from the
        route, closing the race where the route frees a shadow a live coroutine still uses."""
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        control = orchestrator.get_task_control(task_id)
        if control is None:
            raise HTTPException(status_code=409, detail="Task is not running")
        control.abort_revert = bool(request.revert)
        control.abort.set()
        return _to_task_view(task)

    @router.post("/tasks/{task_id}/review-pref", response_model=TaskView)
    async def set_review_pref(task_id: str, request: ReviewPrefRequest) -> TaskView:
        """Live-mutable "Review each step" preference for a RUNNING task (Tier B). Updates
        the in-memory control; the engine re-reads it before each step's gate decision."""
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        control = orchestrator.get_task_control(task_id)
        if control is None:
            raise HTTPException(status_code=409, detail="Task is not running")
        control.step_review_auto_accept = bool(request.auto_accept)
        # If auto_accept turned ON while a step gate is currently pending, resolve it as
        # accept too (consistent intent). Flipping the other way only affects future steps.
        if request.auto_accept and task.execution_state.pending_step_review is not None:
            orchestrator.resolve_pending_step_review(task_id, accept=True)
        return _to_task_view(task)

    @router.post("/tasks/{task_id}/accept", response_model=TaskResult)
    async def accept_patch(task_id: str) -> TaskResult:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if task.status != TaskStatus.READY_FOR_REVIEW:
            msg = f"Task {task_id} is not in READY_FOR_REVIEW state"
            raise HTTPException(status_code=409, detail=msg)

        task = transition(task, TaskStatus.PROMOTING, "promotion started")
        await store.save(task)

        try:
            await workspace_manager.promote(task)
            await workspace_manager.cleanup(task)
        except Exception as exc:
            task.diagnostics.append(
                Diagnostic(source="promotion", message=str(exc), level="error")
            )
            task = transition(task, TaskStatus.FAILED, "promotion failed")
            await store.save(task)
            raise HTTPException(status_code=500, detail=f"Promotion failed: {exc}") from exc

        task.shadow_workspace_path = None
        task.promoted_at = datetime.now(UTC)
        orchestrator._finalize_run_summary(task)
        task = transition(task, TaskStatus.SUCCEEDED, "promotion completed")
        await store.save(task)
        await workspace_manager.prune_checkpoints()

        # Durable transcript record — the ReviewCard is live-slot only and vanishes
        # once status leaves READY_FOR_REVIEW; this breadcrumb is the permanent
        # record of the final decision (same Class-A model as the gate decisions).
        orchestrator.write_chat_breadcrumb(
            task,
            f"✓ Task finished — {len(task.modified_files)} file(s) applied to the workspace.",
        )

        return _to_task_result(task)

    @router.post("/tasks/{task_id}/reject", response_model=TaskResult)
    async def reject_patch(task_id: str, request: RejectPatchRequest) -> TaskResult:
        try:
            task = await store.get(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if task.status != TaskStatus.READY_FOR_REVIEW:
            msg = f"Task {task_id} is not in READY_FOR_REVIEW state"
            raise HTTPException(status_code=409, detail=msg)

        # Discard all changes = TRUE revert to the pre-execution state (restore modified
        # files, delete task-created ones), THEN drop the shadow. Rollback must run before
        # cleanup nulls/removes the shadow it reads from.
        await orchestrator._rollback_to_pre_execution(task)
        orchestrator._clear_pre_execution_checkpoint(task)
        await workspace_manager.cleanup(task)
        task.shadow_workspace_path = None
        orchestrator._finalize_run_summary(task)
        task = transition(task, TaskStatus.ABORTED, f"changes discarded: {request.reason}")
        await store.save(task)
        await workspace_manager.prune_checkpoints()

        orchestrator.write_chat_breadcrumb(
            task,
            "✗ All changes discarded — workspace rolled back to its pre-task state.",
        )

        return _to_task_result(task)

    @router.post("/tasks/{task_id}/scope-decision", response_model=ScopeDecisionResponse)
    async def post_scope_decision(
        task_id: str, request: ScopeDecisionRequest,
    ) -> ScopeDecisionResponse:
        from agentd.tools.loop import ScopeDecision

        if task_id in _in_flight_scope:
            raise HTTPException(
                status_code=409,
                detail=f"Scope decision already in progress for task {task_id}",
            )
        _in_flight_scope.add(task_id)

        try:
            try:
                task = await store.get(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if task.status != TaskStatus.AWAITING_SCOPE_DECISION:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Task {task_id} is not awaiting scope decision "
                        f"(status={task.status})"
                    ),
                )

            future = orchestrator._pending_scope_decisions.get(task_id)
            if future is None or future.done():
                raise HTTPException(
                    status_code=409, detail="No pending scope decision for this task",
                )

            pending = task.execution_state.pending_scope_request
            if pending is None:
                raise HTTPException(
                    status_code=409, detail="Task has no pending scope request payload",
                )

            if request.decision == "approve":
                approved_files = request.files or list(pending.files)
                extra = set(approved_files) - set(pending.files)
                if extra:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            "Cannot approve files that were not in the original request: "
                            f"{sorted(extra)}"
                        ),
                    )
                decision = ScopeDecision(
                    approve=True,
                    extended_files=approved_files,
                    reason="user approved",
                    remember=request.remember,
                )
            else:
                decision = ScopeDecision(
                    approve=False, extended_files=[], reason="user rejected",
                )
            future.set_result(decision)

            return ScopeDecisionResponse(task_id=task_id, status=TaskStatus.EXECUTING)
        finally:
            _in_flight_scope.discard(task_id)

    @router.post("/tasks/{task_id}/validation-decision", response_model=ValidationDecisionResponse)
    async def post_validation_decision(
        task_id: str, request: ValidationDecisionRequest,
    ) -> ValidationDecisionResponse:
        if task_id in _in_flight_validation:
            raise HTTPException(
                status_code=409,
                detail=f"Validation decision already in progress for task {task_id}",
            )
        _in_flight_validation.add(task_id)
        try:
            try:
                task = await store.get(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if task.status != TaskStatus.AWAITING_VALIDATION_DECISION:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Task {task_id} is not awaiting a validation decision "
                        f"(status={task.status})"
                    ),
                )

            future = orchestrator._pending_validation_decisions.get(task_id)
            if future is None or future.done():
                raise HTTPException(
                    status_code=409, detail="No pending validation decision for this task",
                )

            future.set_result(request.decision == "accept")
            # The orchestrator coroutine drives the resulting transition (VALIDATED→
            # READY_FOR_REVIEW on accept, FAILED on reject); report the gate status here.
            return ValidationDecisionResponse(
                task_id=task_id, status=TaskStatus.AWAITING_VALIDATION_DECISION,
            )
        finally:
            _in_flight_validation.discard(task_id)

    @router.post("/tasks/{task_id}/command-decision", response_model=CommandDecisionResponse)
    async def post_command_decision(
        task_id: str, request: CommandDecision,
    ) -> CommandDecisionResponse:
        if task_id in _in_flight_command:
            raise HTTPException(
                status_code=409,
                detail=f"Command decision already in progress for task {task_id}",
            )
        _in_flight_command.add(task_id)
        try:
            try:
                task = await store.get(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if task.status != TaskStatus.AWAITING_COMMAND_DECISION:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Task {task_id} is not awaiting a command decision "
                        f"(status={task.status})"
                    ),
                )

            future = orchestrator._pending_command_decisions.get(task_id)
            if future is None or future.done():
                raise HTTPException(
                    status_code=409,
                    detail="No pending command decision for this task",
                )

            future.set_result(request)
            # The orchestrator coroutine drives the resulting transition back
            # to EXECUTING; report the post-decision status here.
            return CommandDecisionResponse(task_id=task_id, status=TaskStatus.EXECUTING)
        finally:
            _in_flight_command.discard(task_id)

    _in_flight_step_decision: set[str] = set()

    @router.post("/tasks/{task_id}/step-decision")
    async def post_step_decision(task_id: str, request: StepDecisionRequest) -> dict:
        if task_id in _in_flight_step_decision:
            raise HTTPException(
                status_code=409,
                detail=f"Step decision already in progress for task {task_id}",
            )
        _in_flight_step_decision.add(task_id)
        try:
            try:
                task = await store.get(task_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if task.status != TaskStatus.AWAITING_STEP_REVIEW:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Task {task_id} is not awaiting step review "
                        f"(status={task.status})"
                    ),
                )

            future = orchestrator._pending_step_decisions.get(task_id)
            if future is None or future.done():
                raise HTTPException(
                    status_code=409, detail="No pending step review for this task",
                )

            future.set_result(request.decision)
            return {"ok": True}
        finally:
            _in_flight_step_decision.discard(task_id)

    @router.post("/tasks/{task_id}/resume", response_model=ResumeTaskResponse)
    async def resume_task_route(task_id: str, request: ResumeTaskRequest) -> ResumeTaskResponse:
        import asyncio
        from uuid import uuid4

        # No-await check+add: safe in asyncio's cooperative concurrency model
        if task_id in _in_flight_resume:
            raise HTTPException(
                status_code=409,
                detail=f"Resume already in progress for task {task_id}",
            )
        _in_flight_resume.add(task_id)

        try:
            parent = await store.get(task_id)
        except KeyError as exc:
            _in_flight_resume.discard(task_id)
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if parent.status not in {TaskStatus.FAILED, TaskStatus.ABORTED}:
            _in_flight_resume.discard(task_id)
            raise HTTPException(
                status_code=409,
                detail=f"Cannot resume task in {parent.status} state (must be FAILED or ABORTED)",
            )

        # Stage-specific eligibility — hard 409, no fallback reconstruction
        if request.stage == "feedback":
            if not parent.plan_approval_snapshot:
                _in_flight_resume.discard(task_id)
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "No plan approval snapshot available;"
                        " cannot restore exact feedback state"
                    ),
                )
        if request.stage == "execute":
            if not parent.plan:
                _in_flight_resume.discard(task_id)
                raise HTTPException(status_code=409, detail="No executable plan to resume from")
            if not parent.shadow_workspace_path or not Path(parent.shadow_workspace_path).exists():
                _in_flight_resume.discard(task_id)
                raise HTTPException(
                    status_code=409,
                    detail="Parent shadow workspace no longer exists; cannot resume execute stage",
                )
            # Allow resume even when all steps are done — re-runs full validation
            # on the existing shadow, which is useful when validation previously
            # failed for environmental reasons (quota, pre-existing test failures).

        if request.stage == "validate":
            if not parent.plan:
                _in_flight_resume.discard(task_id)
                raise HTTPException(status_code=409, detail="No plan to revalidate")
            if not parent.shadow_workspace_path or not Path(parent.shadow_workspace_path).exists():
                _in_flight_resume.discard(task_id)
                raise HTTPException(
                    status_code=409,
                    detail="Parent shadow workspace no longer exists; cannot revalidate",
                )
            plan_step_ids = {step.id for step in parent.plan.steps}
            if not plan_step_ids <= set(parent.completed_step_ids):
                _in_flight_resume.discard(task_id)
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Not all plan steps are complete;"
                        " use stage=execute to finish them before revalidating"
                    ),
                )

        # Merge budget: parent values unless overridden
        override = request.budget_override
        merged_budget = TaskBudget(
            max_iterations=(
                override.max_iterations if override and override.max_iterations is not None
                else parent.budget.max_iterations
            ),
            max_tokens=(
                override.max_tokens if override and override.max_tokens is not None
                else parent.budget.max_tokens
            ),
            max_files_touched=(
                override.max_files_touched if override and override.max_files_touched is not None
                else parent.budget.max_files_touched
            ),
            max_runtime_ms=(
                override.max_runtime_ms if override and override.max_runtime_ms is not None
                else parent.budget.max_runtime_ms
            ),
        )

        child_id = f"task-{uuid4()}"
        now = datetime.now(UTC)

        if request.stage == "plan":
            child = TaskRecord(
                task_id=child_id,
                goal=parent.goal,
                workspace_path=parent.workspace_path,
                mode=parent.mode,
                budget=merged_budget,
                step_review_auto_accept=parent.step_review_auto_accept,
                chat_channel_id=parent.chat_channel_id,
                status=TaskStatus.QUEUED,
                resume_of_task_id=parent.task_id,
                created_at=now,
                updated_at=now,
            )
        elif request.stage == "feedback":
            snapshot_state = parent.plan_approval_snapshot.task_state  # type: ignore[union-attr]
            snapshot_task = TaskRecord.model_validate(snapshot_state)
            child = TaskRecord(
                task_id=child_id,
                goal=snapshot_task.goal,
                workspace_path=snapshot_task.workspace_path,
                mode=snapshot_task.mode,
                budget=merged_budget,
                step_review_auto_accept=snapshot_task.step_review_auto_accept,
                chat_channel_id=parent.chat_channel_id,
                status=TaskStatus.AWAITING_PLAN_APPROVAL,
                plan_markdown=snapshot_task.plan_markdown,
                diagnostics=snapshot_task.diagnostics,
                plan_approval_snapshot=snapshot_task.plan_approval_snapshot,
                shadow_workspace_path=None,  # continue_task() calls prepare() fresh
                resume_of_task_id=parent.task_id,
                created_at=now,
                updated_at=now,
            )
        else:  # "execute" / "validate"
            # Current task state IS the correct starting point:
            #   plan/plan_markdown unchanged throughout lifecycle
            #   completed_step_ids: exactly reflects what finished (failed step excluded)
            #   modified_files: restored to pre-failed-step state by checkpoint logic
            #   shadow: restored to pre-failed-step state by _run_step_with_retries
            #   baseline_error_fingerprints: original pre-execution baseline, reused by validate
            child = TaskRecord(
                task_id=child_id,
                goal=parent.goal,
                workspace_path=parent.workspace_path,
                mode=parent.mode,
                budget=merged_budget,
                step_review_auto_accept=parent.step_review_auto_accept,
                chat_channel_id=parent.chat_channel_id,
                status=TaskStatus.PLANNED,
                plan=parent.plan,
                plan_markdown=parent.plan_markdown,
                completed_step_ids=list(parent.completed_step_ids),
                modified_files=list(parent.modified_files),
                baseline_error_fingerprints=list(parent.baseline_error_fingerprints),
                plan_approval_snapshot=parent.plan_approval_snapshot,
                resume_of_task_id=parent.task_id,
                created_at=now,
                updated_at=now,
            )

        await store.create(child)

        # Keep the chat thread attached to the lineage: without this the thread's
        # /live keeps deriving from the FAILED parent, the child writes no
        # breadcrumbs/records, and its gates park invisibly (timeout 0).
        if parent.chat_channel_id and chat_agent is not None:
            from agentd.chat.models import ChatMessage

            thread_id = parent.chat_channel_id[len("chat:"):]
            chat_agent._store.set_active_task(thread_id, child_id)  # type: ignore[attr-defined]
            orchestrator.write_chat_breadcrumb(
                child, f"↻ Resumed as a new run (stage: {request.stage})"
            )
            # Durable task_card anchor for the child — mirrors create_task_from_chat.
            # Without it the resumed run has no transcript row of its own and a later
            # _find_recent_task would re-discover the FAILED parent, not this child.
            chat_agent._store.append_message(  # type: ignore[attr-defined]
                thread_id,
                ChatMessage(
                    role="agent",
                    content=child_id,
                    type="task_card",
                    task_id=child_id,
                    metadata={},
                ),
            )
            orchestrator.broadcaster.broadcast(parent.chat_channel_id, {
                "type": "task_card",
                "payload": {"task_id": child_id},
            })

        async def _run_and_release() -> None:
            try:
                if request.stage == "plan":
                    await orchestrator.run_task(child_id)
                elif request.stage in ("execute", "validate"):
                    shadow = await workspace_manager.clone(
                        parent.task_id,
                        child_id,
                        parent.workspace_path,
                        src_override=(
                            Path(parent.shadow_workspace_path)
                            if parent.shadow_workspace_path else None),
                    )
                    child_record = await store.get(child_id)
                    child_record.shadow_workspace_path = str(shadow.shadow_path)
                    await store.save(child_record)
                    if request.stage == "execute":
                        await orchestrator.resume_task(child_id)
                    else:
                        await orchestrator.revalidate_task(child_id)
                # "feedback": no async work — user calls /plan/feedback on child_id
            finally:
                _in_flight_resume.discard(task_id)

        asyncio.create_task(_run_and_release())

        return ResumeTaskResponse(task_id=child_id, resume_of_task_id=parent.task_id)

    # ── Index routes ───────────────────────────────────────────────────────────
    # Prepares discovery metadata after Rust snapshot writes, independently of
    # local models, and updates the semantic index when enabled.

    @router.get("/index/status")
    async def get_index_status() -> dict:  # type: ignore[type-arg]
        """Return discovery cache readiness and semantic index build state.

        GET /v1/index/status
        Discovery is warm for the current snapshot when discovery.state="ready".
        building=false alone does not establish readiness: a snapshot may be
        missing, uncacheable, or pending a background refresh.
        """
        if retrieval_client is None:
            return {"semantic_enabled": False, "building": False, "last_indexed_snapshot_ms": 0}
        return retrieval_client.index_status()

    @router.post("/index/build", status_code=202)
    async def build_index(request: dict) -> dict:  # type: ignore[type-arg]
        """Warm discovery caches and update the semantic index when enabled.

        POST /v1/index/build
        Body: { "workspace_path": "/abs/path/to/workspace" }

        Returns 202 immediately; building runs in the background.
        Returns 503 if no retrieval client is configured.
        Returns 400 if workspace_path is missing.
        """
        import asyncio as _asyncio

        workspace_path = (
            request.get("workspace_path", "").strip()
            if isinstance(request, dict) else "")
        if not workspace_path:
            raise HTTPException(400, "workspace_path is required")
        from agentd.project_ownership import OWNER
        if OWNER.active and Path(workspace_path).resolve()!=Path(OWNER.root):
            raise HTTPException(409,"Index workspace differs from its owning project.")
        if retrieval_client is None:
            raise HTTPException(503, "Code retrieval is not configured")

        async def _build() -> None:
            loop = _asyncio.get_event_loop()
            await loop.run_in_executor(None, retrieval_client.trigger_index_build, workspace_path)

        _asyncio.create_task(_build())
        return {"status": "building", "workspace_path": workspace_path}

    # --- Inline change routes ---

    @router.post("/chat/inline-changes/{inline_task_id}/promote")
    async def promote_inline_change(inline_task_id: str) -> dict:
        try:
            await orchestrator.promote_inline_change(inline_task_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if chat_agent is not None:
            chat_agent._store.resolve_diff_card(inline_task_id, "applied")  # type: ignore[union-attr]
        return {"status": "promoted", "inline_task_id": inline_task_id}

    @router.delete("/chat/inline-changes/{inline_task_id}")
    async def discard_inline_change(inline_task_id: str) -> dict:
        try:
            await orchestrator.discard_inline_change(inline_task_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        if chat_agent is not None:
            chat_agent._store.resolve_diff_card(inline_task_id, "discarded")  # type: ignore[union-attr]
        return {"status": "discarded", "inline_task_id": inline_task_id}

    # --- Chat routes ---

    if chat_agent is not None:
        from agentd.chat.agent import ChatAgent as _ChatAgent
        def _gate_http_error(exc: Exception) -> HTTPException:
            # 404: the named gate is not pending (benign — a click raced an auto-accept or
            # a stop). 409: gate_id omitted while several gates of that kind are pending.
            status = 404 if isinstance(exc, GateNotFoundError) else 409
            return HTTPException(status_code=status, detail=str(exc))
        _chat_agent: _ChatAgent = chat_agent  # type: ignore[assignment]

        @router.get("/chat/activity")
        async def get_chat_activity(
            workspace: str = Query(min_length=1, max_length=8192),
            request_id: str = Query(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9-]+$"),
        ) -> JSONResponse:
            report = getattr(_chat_agent, "project_activity", None)
            try:
                activity = (report(workspace) if callable(report)
                            else {"supported": False, "reason": "legacy_backend"})
            except (OSError, ValueError):
                activity = {"supported": False, "reason": "unavailable"}
            return JSONResponse(
                {"version": 1, "request_id": request_id,
                 "requested_workspace": workspace, **activity},
                headers={"Cache-Control": "no-store"},
            )

        @router.get("/chat/lifecycle")
        async def get_chat_lifecycle(
            workspace: str = Query(min_length=1, max_length=8192),
            request_id: str = Query(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9-]+$"),
        ) -> JSONResponse:
            report = getattr(_chat_agent, "project_lifecycle", None)
            try:
                activity = (report(workspace) if callable(report)
                            else {"supported": False, "reason": "legacy_backend"})
            except (OSError, ValueError):
                activity = {"supported": False, "reason": "unavailable"}
            return JSONResponse(
                {"version": 1, "request_id": request_id,
                 "requested_workspace": workspace, **activity},
                headers={"Cache-Control": "no-store"},
            )

        @router.get("/chat/threads")
        async def list_chat_threads(workspace: str) -> dict:
            from agentd.chat.live_state import thread_status_chip
            from agentd.chat_history.status import activity_line

            threads = _chat_agent._store.list_threads(workspace)
            # Only the reactive controller tracks a running turn's progress.
            conversation = getattr(_chat_agent, "_conversation", None)
            summaries: list[dict] = []
            for t in threads:
                status: str | None = None
                if t.active_task_id:
                    try:
                        task = await store.get(t.active_task_id)
                        status = str(task.status)
                    except KeyError:
                        status = None  # task pruned — no chip
                last_ts = t.messages[-1].timestamp if t.messages else t.created_at
                summary = t.model_dump(exclude={"messages", "pending_controller_gates", *_THREAD_INTERNAL_FIELDS})
                summary["message_count"] = len(t.messages)
                # Controller turns are process-local; task status alone cannot
                # describe a reactive turn, including one parked at a gate.
                summary["turn_active"] = t.thread_id in getattr(_chat_agent, "_active_turns", {})
                summary["pending_gates"] = len(t.pending_controller_gates)
                summary["gate_kinds"] = sorted({g.kind for g in t.pending_controller_gates})
                # Keep the datetime object — FastAPI's encoder then renders it in
                # the same format as created_at (pydantic UTC "Z"), so clients can
                # compare the two strings.
                summary["updated_at"] = last_ts
                summary["status"] = thread_status_chip(status)
                summary["agents_running"] = _chat_agent._store.count_live_agents(t.thread_id)
                snapshot = (conversation.active_snapshot(t.thread_id)
                            if conversation is not None else None)
                if t.last_turn is not None and t.last_turn.outcome == "running":
                    summary["last_turn"] = None  # no outcome yet; turn_active says the rest
                summary["turn_started_at"] = snapshot.get("started_at") if snapshot else None
                summary["doing"] = activity_line(snapshot)
                summaries.append(summary)
            return {"threads": summaries}

        def _history_agent() -> ChatController:
            """The reactive controller, which knows running turns and compaction summaries.
            The legacy handler cannot describe a chat to another reader."""
            if not hasattr(_chat_agent, "_active_turns"):
                raise HTTPException(status_code=409, detail={"code": "chat_history_unsupported"})
            return _chat_agent  # type: ignore[no-any-return]

        def _own_chat(agent: ChatController, thread_id: str) -> ChatThread:
            thread = agent._store.get_thread(thread_id)
            # Another workspace's chat in the same database is as absent as an unknown id.
            if thread is None or thread.workspace_path != agent._workspace_path:
                raise HTTPException(status_code=404, detail="Thread not found")
            return thread

        @router.get("/chat/history/search")
        async def search_chat_history(
            workspace: str = Query(min_length=1, max_length=8192),
            query: str = Query(max_length=1000),
            limit: int = Query(default=8, ge=1, le=20),
        ) -> dict[str, object]:
            """Messages in this project's chats containing every word of the query. Read by
            the desktop app for the god mode driver; never returns tool output."""
            from agentd.chat_history.reader import search_chats

            agent = _history_agent()
            if workspace != agent._workspace_path:
                return {"hits": []}
            try:
                hits = search_chats(agent._store, workspace, query, exclude_thread_id="",
                                    limit=limit)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {"hits": [
                {"chat_id": hit.thread_id, "title": hit.title, "index": hit.index,
                 "role": hit.role, "snippet": hit.snippet, "timestamp": hit.timestamp}
                for hit in hits]}

        @router.get("/chat/threads/{thread_id}/summary")
        async def get_chat_summary(thread_id: str) -> dict[str, object]:
            """A short account of one chat, assembled from what is stored: no model call."""
            from agentd.chat_history.reader import (
                chat_state,
                finished_outcome,
                state_label,
                summarize_chat,
            )

            agent = _history_agent()
            thread = _own_chat(agent, thread_id)
            state, gate_kinds = chat_state(thread, agent._active_turns.keys())
            return {
                "title": thread.title,
                "state_label": state_label(state, gate_kinds, finished_outcome(thread)),
                "text": summarize_chat(
                    thread, anchor_md=agent._memory_harness.anchor_markdown(thread_id),
                    progress=agent._conversation.active_snapshot(thread_id))}

        @router.get("/chat/threads/{thread_id}/page")
        async def get_chat_page(
            thread_id: str, before: int | None = Query(default=None, ge=0),
            limit: int = Query(default=10, ge=1, le=20),
        ) -> dict[str, object]:
            """One bounded page of a chat's messages, newest first, without tool output."""
            from agentd.chat_history.reader import read_page

            agent = _history_agent()
            thread = _own_chat(agent, thread_id)
            page = read_page(thread, before=before, limit=limit)
            return {
                "title": thread.title,
                "messages": [{"index": m.index, "role": m.role, "text": m.text,
                              "timestamp": m.timestamp} for m in page.messages],
                "next_before": page.next_before,
                "tool_calls_omitted": page.tool_calls_omitted}

        @router.get("/chat/attention")
        async def get_chat_attention(workspace: str) -> list[dict]:
            """Threads needing the user, for the cross-thread notification (spec §6): ids
            and counts only, never gate payloads."""
            chat_store = _chat_agent._store
            out: list[dict] = []
            for t in chat_store.list_threads(workspace):
                full = chat_store.get_thread(t.thread_id)
                gates = len(full.pending_controller_gates) if full is not None else 0
                running = chat_store.count_live_agents(t.thread_id)
                if gates or running:
                    out.append({"thread_id": t.thread_id, "pending_gates": gates,
                                "agents_running": running,
                                "gate_kinds": sorted({g.kind for g in full.pending_controller_gates}) if full else []})
            return out

        @router.post("/chat/threads")
        async def create_chat_thread(request: dict) -> dict:
            workspace = request.get("workspace", "")
            if not isinstance(workspace, str) or not workspace.strip():
                raise HTTPException(422, "A conversation needs a workspace.")
            from agentd.project_ownership import OWNER
            if OWNER.active and (not isinstance(workspace,str) or Path(workspace).resolve()!=Path(OWNER.root)):
                raise HTTPException(409,"Conversation workspace differs from its owning project.")
            title = request.get("title", "New Chat")
            thread = _chat_agent._store.create_thread(workspace, title=title)
            return thread.model_dump(exclude={"messages", *_THREAD_INTERNAL_FIELDS})

        @router.get("/chat/threads/{thread_id}")
        async def get_chat_thread(thread_id: str) -> dict:
            thread = _chat_agent._store.get_thread(thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            # controller_conversation_history is backend-internal seed substrate
            # (large, no UI consumer) — keep it off the wire.
            return thread.model_dump(exclude=_THREAD_INTERNAL_FIELDS)

        @router.get("/chat/threads/{thread_id}/live")
        async def get_thread_live(thread_id: str) -> dict:
            """The thread's current actionable state (status + every pending gate + plan).

            The UI polls this and renders entirely from it, so reloads and resume
            task-id churn self-heal. The resolver is a pure sync function; the task
            store is async, so we pre-fetch the active task and wrap it in a getter.

            NOTE: there is no fallback to the latest chat_channel_id task for legacy
            threads created before active_task_id tracking — the store has no
            list-tasks API. Such a thread resolves to nulls until its next task is
            created, which repoints active_task_id.
            """
            from agentd.chat.live_state import resolve_thread_live

            thread = _chat_agent._store.get_thread(thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found")

            active_id = thread.active_task_id
            task: TaskRecord | None = None
            if active_id:
                try:
                    task = await store.get(active_id)
                except KeyError:
                    task = None  # task was pruned; resolve to nulls

            def _get(_task_id: str) -> TaskRecord:
                if task is None:
                    raise KeyError(_task_id)
                return task

            # Thread-aware overlay: a controller gate (mode/edit) on the thread takes
            # precedence over the task-derived state (the controller has no task).
            live = resolve_thread_live(thread, active_id if task is not None else None, _get)
            # Flag-tolerant durable input signal: a detached controller turn (or a held-
            # open controller gate parked on a future) keeps input disabled across reload.
            # The legacy ChatAgent has no _active_turns → resolves to False (no regression).
            live.turn_active = thread_id in getattr(_chat_agent, "_active_turns", {})
            _turn_kind = getattr(_chat_agent, "turn_kind", None)
            if _turn_kind is not None:
                live.turn_kind = _turn_kind(thread_id)
            _active_turn_id = getattr(_chat_agent, "active_turn_id", None)
            if _active_turn_id is not None:
                live.active_turn_id = _active_turn_id(thread_id)
            # Exec sessions strip (flag-tolerant: legacy ChatAgent / flag-off has no
            # manager → None). live_summaries rows are deliberately stable — see
            # SessionManager.live_summaries' signature-churn invariant.
            _exec_mgr = getattr(_chat_agent, "_exec_sessions", None)
            if _exec_mgr is not None:
                live.sessions = _exec_mgr.live_summaries(thread_id) or None
            # The in-flight turn's sub-agent tree (spec §11.1). Flag-tolerant: the legacy
            # ChatAgent has no live_agents.
            _live_agents = getattr(_chat_agent, "live_agents", None)
            if _live_agents is not None:
                live.agents = _live_agents(thread_id) or None
            _live_teams = getattr(_chat_agent, "live_teams", None)
            if _live_teams is not None:
                live.teams = _live_teams(thread_id) or None
            _count_live = getattr(_chat_agent._store, "count_live_agents", None)
            if _count_live is not None:
                live.agents_running = _count_live(thread_id)
            _driver_step = getattr(_chat_agent, "driver_step", None)
            if _driver_step is not None and live.turn_active:
                live.driver_step = _driver_step(thread_id)
            # A screen task outlives the turn that started it: not gated on turn_active.
            _screen_task = getattr(_chat_agent, "screen_task", None)
            if _screen_task is not None:
                live.screen_task = _screen_task(thread_id)
            _provider_access = getattr(_chat_agent, "provider_access", None)
            if _provider_access is not None:
                live.provider_access = _provider_access(thread_id)
            _approval = approval_report()
            live.approval = (ApprovalState.model_validate(_approval)
                             if _approval.get("supported") else _approval)
            if callable(getattr(_chat_agent, "claim_gate_decision", None)):
                live.gate_claim_version = 1
            live.message_count = len(thread.messages)
            _process_id = getattr(_chat_agent, "context_process_id", None)
            if _process_id is not None:
                live.process_id = _process_id()
            _context_usage = getattr(_chat_agent, "context_usage", None)
            if _context_usage is not None:
                try:
                    from agentd.chat.context_usage import ContextUsage
                    value = _context_usage(thread_id)
                    if value is not None:
                        snapshot = ContextUsage.model_validate(value)
                        if snapshot.process_id == live.process_id:
                            live.context_usage = snapshot
                except Exception:
                    pass  # optional telemetry never drops gates or the handshake
            return live.model_dump()

        @router.post("/chat/threads/{thread_id}/conversation")
        async def post_chat_conversation(
                thread_id: str, request: dict[str, object]) -> dict[str, object]:
            """Talk to the running turn without starting one: a status question is
            answered from a progress snapshot, a correction is queued for the exact turn
            named by `expected_turn_id`. Between turns this is a 409: idle messages go to
            /message. A retried `message_id` returns its original receipt."""
            from agentd.chat.conversation import (
                INTENTS,
                MAX_MESSAGE_ID_CHARS,
                MAX_TEXT_CHARS,
                ConversationError,
                ConversationReceipt,
            )

            fields = {name: request.get(name) for name in (
                "message_id", "text", "intent", "expected_turn_id", "expected_process_id")}
            for name, value in fields.items():
                if not isinstance(value, str) or not value.strip():
                    raise HTTPException(
                        status_code=422, detail=f"{name} must be a nonempty string")
            message_id, text, intent, expected_turn_id, expected_process_id = (
                str(v) for v in fields.values())
            if len(message_id) > MAX_MESSAGE_ID_CHARS:
                raise HTTPException(status_code=422, detail="message_id is too long")
            if len(text) > MAX_TEXT_CHARS:
                raise HTTPException(status_code=422, detail="text is too long")
            if intent not in INTENTS:
                raise HTTPException(
                    status_code=422, detail="intent must be auto, question or steer")
            require_approval(expected_process_id)
            if _chat_agent._store.get_thread(thread_id) is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            driver = _driver_field(request)
            if driver is not None:
                if intent != "steer":
                    raise HTTPException(
                        status_code=422, detail="driver corrections must use intent steer")
                steer = getattr(_chat_agent, "driver_steer", None)
                if steer is None:
                    raise HTTPException(
                        status_code=409, detail={"code": "conversation_unsupported"})
                try:
                    routed: ConversationReceipt = steer(
                        thread_id, message_id, text.strip(), driver[0], driver[1],
                        expected_turn_id)
                except ConversationError as exc:
                    raise HTTPException(
                        status_code=exc.status_code, detail=exc.detail) from exc
                return routed.view()
            converse = getattr(_chat_agent, "converse", None)
            if converse is None:
                raise HTTPException(status_code=409, detail={"code": "conversation_unsupported"})
            try:
                receipt: ConversationReceipt = await converse(
                    thread_id, message_id, text.strip(), intent, expected_turn_id)
            except ConversationError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
            return receipt.view()

        @router.get("/chat/threads/{thread_id}/conversation/{message_id}")
        async def get_chat_conversation(thread_id: str, message_id: str) -> dict[str, object]:
            from agentd.chat.conversation import ConversationReceipt

            read = getattr(_chat_agent, "conversation_receipt", None)
            receipt: ConversationReceipt | None = (
                read(thread_id, message_id) if read is not None else None)
            if receipt is None:
                raise HTTPException(status_code=404, detail="Conversation message not found")
            return receipt.view()

        def _voice_text(request: dict[str, object], name: str, limit: int) -> str:
            value = request.get(name)
            if not isinstance(value, str) or not value.strip():
                raise HTTPException(status_code=422, detail=f"{name} must be a nonempty string")
            if len(value) > limit:
                raise HTTPException(status_code=422, detail=f"{name} is too long")
            return value.strip()

        def _voice_guard(thread_id: str, request: dict[str, object]) -> None:
            expected = request.get("expected_process_id")
            if not isinstance(expected, str) or not expected:
                raise HTTPException(
                    status_code=422, detail="expected_process_id must be a nonempty string")
            require_approval(expected)
            if _chat_agent._store.get_thread(thread_id) is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            if getattr(_chat_agent, "voice_decide", None) is None:
                raise HTTPException(status_code=409, detail={"code": "voice_unsupported"})

        @router.get("/voice/vocabulary")
        async def get_voice_vocabulary() -> dict[str, list[str]]:
            """The open project's own names, to prime speech recognition. Read-only and
            best effort: an unreadable index gives an empty list."""
            vocabulary = getattr(_chat_agent, "voice_vocabulary", None)
            return {"words": await vocabulary() if vocabulary is not None else []}

        @router.post("/chat/threads/{thread_id}/voice/decide")
        async def post_voice_decide(
                thread_id: str, request: dict[str, object]) -> dict[str, object]:
            """The voice agent's decision for an utterance at a pause. Side-effect free:
            nothing happens until /voice/commit, so the client may drop it."""
            from agentd.chat.conversation import MAX_TEXT_CHARS, ConversationError
            from agentd.chat.voice_agent import VoiceAgentUnavailable

            utterance = _voice_text(request, "utterance", MAX_TEXT_CHARS)
            silence_ms, final_call = request.get("silence_ms"), request.get("final_call")
            if type(silence_ms) is not int or silence_ms < 0:
                raise HTTPException(
                    status_code=422, detail="silence_ms must be a nonnegative integer")
            if not isinstance(final_call, bool):
                raise HTTPException(status_code=422, detail="final_call must be a boolean")
            voice_model, card_id = _voice_model(request), _voice_card(request)
            _voice_guard(thread_id, request)
            try:
                return await _chat_agent.voice_decide(  # type: ignore[attr-defined, no-any-return]
                    thread_id, utterance, silence_ms, final_call, voice_model=voice_model,
                    card_id=card_id)
            except VoiceAgentUnavailable as exc:
                raise HTTPException(status_code=503, detail={
                    "code": "voice_agent_unavailable", "message": str(exc)}) from exc
            except ConversationError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        def _voice_model(request: dict[str, object]) -> str:
            """The user's voice model choice for this provider; absent or null = automatic."""
            value = request.get("voice_model")
            if value is None:
                return ""
            if (not isinstance(value, str) or not 0 < len(value) <= 128
                    or not re.fullmatch(r"[A-Za-z0-9._:/-]+", value)):
                raise HTTPException(status_code=422, detail="voice_model is not a model name")
            return value

        def _voice_card(request: dict[str, object]) -> str:
            """The approval card the words were said to; absent or null = none."""
            value = request.get("card_id")
            if value is None:
                return ""
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
                raise HTTPException(status_code=422, detail="card_id is not a card's id")
            return value

        @router.post("/chat/threads/{thread_id}/voice/commit")
        async def post_voice_commit(
                thread_id: str, request: dict[str, object]) -> dict[str, object]:
            """Carry out a decision from /voice/decide, at most once."""
            from agentd.chat.conversation import ConversationError

            decision_id = _voice_text(request, "decision_id", 64)
            _voice_guard(thread_id, request)
            try:
                return _chat_agent.voice_commit(  # type: ignore[attr-defined, no-any-return]
                    thread_id, decision_id)
            except ConversationError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

        @router.post("/chat/threads/{thread_id}/voice/narrate")
        async def post_voice_narrate(
                thread_id: str, request: dict[str, object]) -> dict[str, object]:
            """A few spoken sentences for an answer written for the screen."""
            from agentd.chat.conversation import MAX_TEXT_CHARS, ConversationError
            from agentd.chat.voice_agent import VoiceAgentUnavailable

            heard = _voice_text(request, "heard", MAX_TEXT_CHARS)
            answer = _voice_text(request, "answer", 16000)
            voice_model = _voice_model(request)
            _voice_guard(thread_id, request)
            try:
                say = await _chat_agent.voice_narrate(  # type: ignore[attr-defined]
                    thread_id, heard, answer, voice_model=voice_model)
            except VoiceAgentUnavailable as exc:
                raise HTTPException(status_code=503, detail={
                    "code": "voice_agent_unavailable", "message": str(exc)}) from exc
            except ConversationError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
            return {"say": say}

        @router.get("/chat/threads/{thread_id}/sessions/{session_id}/transcript")
        async def get_session_transcript(thread_id: str, session_id: str) -> dict:
            """Read-only PTY inspect for the expandable session strip. Served
            off the ring buffer's independent tail view — NEVER advances the
            model's read cursor (spec invariant). Not part of /live: fetched
            on expand, re-polled ~2s only while expanded."""
            _exec_mgr = getattr(_chat_agent, "_exec_sessions", None)
            if _exec_mgr is None:
                raise HTTPException(status_code=404, detail="exec sessions disabled")
            transcript = _exec_mgr.transcript(thread_id, session_id)
            if transcript is None:
                raise HTTPException(status_code=404, detail="unknown session")
            return transcript

        @router.get("/chat/threads/{thread_id}/images/{asset_id}")
        async def get_chat_image(thread_id: str, asset_id: str):
            from fastapi.responses import Response

            from agentd.images import ImageAssetStore

            thread = _chat_agent._store.get_thread(thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Image not found")
            refs = [ref for message in thread.messages
                    for ref in message.metadata.get("image_attachments", [])
                    if isinstance(ref, dict)]
            refs.extend(ref for entry in thread.controller_conversation_history or []
                        for ref in entry.get("image_refs", []) if isinstance(ref, dict))
            if not any(ref.get("asset_id") == asset_id for ref in refs):
                raise HTTPException(status_code=404, detail="Image not found")
            try:
                data = ImageAssetStore(Path(thread.workspace_path)).read_preview(asset_id)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=404, detail="Image not found") from exc
            if len(data) > 8 * 1024 * 1024:
                raise HTTPException(status_code=404, detail="Image unavailable")
            return Response(content=data, media_type="image/png",
                            headers={"Cache-Control": "private, no-store",
                                     "X-Content-Type-Options": "nosniff"})

        def _driver_field(request: dict) -> tuple[str, bool] | None:
            """The god mode driver's reading of a routed request, and whether the driver had
            read other conversations first. Absent for every ordinary message."""
            from agentd.chat.driven import READING_MAX_CHARS

            raw = request.get("driver")
            if raw is None:
                return None
            reading = raw.get("reading") if isinstance(raw, dict) else None
            marked = raw.get("marked") if isinstance(raw, dict) else None
            if (not isinstance(reading, str) or not reading.strip()
                    or len(reading) > READING_MAX_CHARS or not isinstance(marked, bool)):
                raise HTTPException(status_code=422, detail="driver is not valid")
            return reading.strip(), marked

        @router.post("/chat/threads/{thread_id}/message")
        async def post_chat_message(thread_id: str, request: dict) -> StreamingResponse:
            require_approval(request.get("expected_process_id"))
            # Client-chosen id keeps the webview's optimistic echo and the persisted
            # message in agreement, so the rewind anchor exists without a reload.
            _message_id = request.get("message_id")
            _message_id = _message_id if isinstance(_message_id, str) and _message_id else None
            import asyncio as _asyncio_chat
            import json as _json
            message = request.get("content") or request.get("message", "")
            _raw_step_review = request.get("step_review")
            step_review = _raw_step_review if isinstance(_raw_step_review, bool) else None
            _raw_forced = request.get("forced_skills")
            forced_skills = (
                [str(s) for s in _raw_forced] if isinstance(_raw_forced, list) else None
            )
            _raw_mentioned = request.get("mentioned_files")
            mentioned_files = (
                [
                    {"path": str(f.get("path", "")), "content": str(f.get("content", ""))}
                    for f in _raw_mentioned
                    if isinstance(f, dict) and f.get("path")
                ]
                if isinstance(_raw_mentioned, list) else None
            ) or None
            from agentd.images import ImageAssetStore, ImageValidationError
            thread = _chat_agent._store.get_thread(thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            try:
                image_attachments = ImageAssetStore(Path(thread.workspace_path)).import_uploads(
                    request.get("image_attachments", [])) or None
            except ImageValidationError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            _raw_plan_mode = request.get("plan_mode")
            plan_mode = _raw_plan_mode if isinstance(_raw_plan_mode, bool) else None
            _raw_voice_request = request.get("voice_request")
            voice_request = (_raw_voice_request.strip()
                             if isinstance(_raw_voice_request, str) else "") or None
            if voice_request is not None and len(voice_request) > 4000:
                raise HTTPException(status_code=422, detail="voice_request is too long")
            driver = _driver_field(request)
            if driver is not None and voice_request is not None:
                raise HTTPException(
                    status_code=422, detail="driver and voice_request cannot be combined")
            if driver is not None and not hasattr(_chat_agent, "_driven"):
                # The legacy handler has no driven state: running the request as a plain
                # message would skip the rule that driven work is never Full access.
                raise HTTPException(status_code=409, detail={"code": "driver_unsupported"})
            channel_id = f"chat:{thread_id}"

            # Flag-tolerant: only the ChatController detaches turns. The legacy
            # ChatAgent (no _active_turns) keeps the request-bound path below.
            _active = getattr(_chat_agent, "_active_turns", None)

            if _active is not None:
                # In-flight guard: a concurrent turn on this thread is a 409 (benign —
                # the FE already blocks it via disabled input; isBenignConflict swallows
                # it). Check+launch have no await between → race-safe in asyncio.
                if thread_id in _active:
                    if request.get("voice_requires_idle") is True or driver is not None:
                        # Speech that began on an idle thread must not be queued into (or
                        # bounced off) a turn that started since: refuse it before notice
                        # queue admission so the client can route it as conversation.
                        _turn_id = getattr(_chat_agent, "active_turn_id", None)
                        raise HTTPException(status_code=409, detail={
                            "code": "turn_active",
                            "active_turn_id": _turn_id(thread_id) if _turn_id else None})
                    _accepts = getattr(_chat_agent, "accepts_queued", None)
                    if _accepts is not None and _accepts(thread_id):
                        # Spec §5.3: a notice turn queues the message instead of refusing it.
                        # Check and enqueue have no await between them.
                        queued_id = _chat_agent.queue_message(  # type: ignore[attr-defined]
                            thread_id, message, message_id=_message_id,
                            step_review=step_review, plan_mode=plan_mode,
                            mentioned_files=mentioned_files, forced_skills=forced_skills,
                            image_attachments=image_attachments)
                        return JSONResponse(status_code=202,  # type: ignore[return-value]
                                            content={"queued": True, "message_id": queued_id})
                    raise HTTPException(
                        status_code=409,
                        detail=f"Thread {thread_id} already has a turn in progress")
                _chat_agent._broadcaster.clear_replay(channel_id)
                _chat_agent.launch_turn(  # type: ignore[attr-defined]
                    thread_id,
                    _chat_agent.handle_message(
                        thread_id, message, channel_id=channel_id,
                        step_review=step_review, forced_skills=forced_skills,
                        mentioned_files=mentioned_files,
                        **({"image_attachments": image_attachments} if image_attachments else {}),
                        # Only the ChatController reaches this branch; ChatAgent has no voice.
                        **({"voice_request": voice_request} if voice_request else {}),  # type: ignore[arg-type]
                        **({"driver_reading": driver[0], "driver_marked": driver[1]}  # type: ignore[arg-type]
                           if driver is not None else {}),
                        plan_mode=plan_mode, message_id=_message_id),
                    channel_id=channel_id,
                )
                queue = _chat_agent._broadcaster.subscribe(channel_id)

                async def detached_stream():
                    # Subscribe-relay only: a client disconnect unsubscribes but does
                    # NOT cancel the detached turn (mirrors /stream-patch). The turn
                    # keeps running, parked on any gate, durable across the reload.
                    try:
                        while True:
                            try:
                                event = await _asyncio_chat.wait_for(
                                    queue.get(), timeout=15.0)
                            except TimeoutError:
                                yield ": ping\n\n"
                                continue
                            yield f"data: {_json.dumps(event)}\n\n"
                            if event.get("type") in ("chat_done", "done"):
                                break
                    finally:
                        _chat_agent._broadcaster.unsubscribe(channel_id, queue)

                return StreamingResponse(
                    detached_stream(), media_type="text/event-stream")

            # --- legacy ChatAgent path (request-bound, cancel-on-disconnect) ---
            # Clear stale replay events from the previous message so a new subscriber
            # doesn't receive old events (including a stale chat_done).
            _chat_agent._broadcaster.clear_replay(channel_id)
            queue = _chat_agent._broadcaster.subscribe(channel_id)

            async def _run_agent() -> None:
                try:
                    await _chat_agent.handle_message(
                        thread_id, message, channel_id=channel_id, step_review=step_review,
                        image_attachments=image_attachments,
                    )
                except Exception:
                    import logging as _logging
                    _logging.getLogger(__name__).exception("ChatAgent.handle_message failed")
                    _chat_agent._broadcaster.broadcast(
                        channel_id, {"type": "chat_done", "payload": {}})

            async def event_stream():
                # Start the agent task INSIDE the generator so it is scheduled
                # after Starlette has begun consuming the stream. This guarantees
                # the first `await queue.get()` suspends before the agent runs,
                # which produces proper per-event streaming instead of a bulk
                # dump when the model responds fast.
                agent_task = _asyncio_chat.create_task(_run_agent())
                try:
                    while True:
                        try:
                            event = await _asyncio_chat.wait_for(
                                queue.get(), timeout=15.0
                            )
                        except TimeoutError:
                            # Keep-alive ping — prevents Node.js fetch from
                            # dropping the connection during slow LLM inference.
                            yield ": ping\n\n"
                            continue
                        yield f"data: {_json.dumps(event)}\n\n"
                        if event.get("type") in ("chat_done", "done"):
                            break
                finally:
                    _chat_agent._broadcaster.unsubscribe(channel_id, queue)
                    agent_task.cancel()

            return StreamingResponse(event_stream(), media_type="text/event-stream")

        @router.post("/chat/threads/{thread_id}/gate-decision")
        async def post_gate_decision(thread_id: str, request: dict):
            from pydantic import ValidationError

            from agentd.chat.gate_claims import GateClaim, GateClaimError

            try:
                claim = GateClaim.model_validate(request)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail="invalid exact gate claim") from exc
            require_approval(claim.process_id)
            handler = getattr(_chat_agent, "claim_gate_decision", None)
            if not callable(handler):
                raise HTTPException(status_code=409, detail="exact_gate_claims_unsupported")
            try:
                receipt = handler(thread_id, claim)
            except GateClaimError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return JSONResponse(content=receipt, headers={"Cache-Control": "no-store"})

        @router.get("/chat/threads/{thread_id}/gate-decision")
        async def get_gate_decision(thread_id: str, request: Request):
            from pydantic import ValidationError

            from agentd.chat.gate_claims import GateReceiptLookup, matches

            try:
                lookup = GateReceiptLookup.model_validate(dict(request.query_params))
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail="invalid receipt identity") from exc
            # Deliberately no current-process approval check: an old-process positive
            # receipt proves original acceptance after restart, never current execution.
            read = getattr(_chat_agent._store, "gate_receipt", None)
            if not callable(read):
                raise HTTPException(status_code=404, detail="exact_gate_claims_unsupported")
            receipt = read(thread_id, lookup.request_id)
            found = receipt is not None and matches(receipt, lookup.identity(thread_id))
            return JSONResponse(content={"version": 1, "nonce": lookup.nonce, "found": found,
                                         "receipt": receipt if found else None},
                                headers={"Cache-Control": "no-store"})

        @router.post("/chat/threads/{thread_id}/mode-decision")
        async def post_mode_decision(thread_id: str, request: dict) -> StreamingResponse:
            require_approval(request.get("expected_process_id"))
            import asyncio as _asyncio_mode
            import json as _json_mode
            mode = request.get("mode", "")
            channel_id = f"chat:{thread_id}"
            # Read the goal from the thread's last user message — don't trust the client.
            thread = _chat_agent._store.get_thread(thread_id)
            goal = ""
            if thread is not None:
                goal = next(
                    (m.content for m in reversed(thread.messages)
                     if m.role == "user" and not is_voice_message(m)), "")

            _active = getattr(_chat_agent, "_active_turns", None)

            if _active is not None:
                if thread_id in _active:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Thread {thread_id} already has a turn in progress")
                _chat_agent._broadcaster.clear_replay(channel_id)
                _chat_agent.launch_turn(  # type: ignore[attr-defined]
                    thread_id,
                    _chat_agent.resolve_mode(  # type: ignore[attr-defined]
                        thread_id, mode, channel_id=channel_id, goal=goal),
                    channel_id=channel_id,
                )
                queue = _chat_agent._broadcaster.subscribe(channel_id)

                async def detached_mode_stream():
                    try:
                        while True:
                            try:
                                event = await _asyncio_mode.wait_for(
                                    queue.get(), timeout=15.0)
                            except TimeoutError:
                                yield ": ping\n\n"
                                continue
                            yield f"data: {_json_mode.dumps(event)}\n\n"
                            if event.get("type") in ("chat_done", "done"):
                                break
                    finally:
                        _chat_agent._broadcaster.unsubscribe(channel_id, queue)

                return StreamingResponse(
                    detached_mode_stream(), media_type="text/event-stream")

            # --- legacy ChatAgent path (request-bound) ---
            _chat_agent._broadcaster.clear_replay(channel_id)
            queue = _chat_agent._broadcaster.subscribe(channel_id)

            async def _run_dispatch() -> None:
                try:
                    await _chat_agent.resolve_mode(  # type: ignore[attr-defined]
                        thread_id, mode, channel_id=channel_id, goal=goal)
                except Exception:
                    import logging as _logging
                    _logging.getLogger(__name__).exception("resolve_mode failed")
                    _chat_agent._broadcaster.broadcast(
                        channel_id, {"type": "chat_done", "payload": {}})

            async def event_stream():
                dispatch_task = _asyncio_mode.create_task(_run_dispatch())
                try:
                    while True:
                        try:
                            event = await _asyncio_mode.wait_for(queue.get(), timeout=15.0)
                        except TimeoutError:
                            yield ": ping\n\n"
                            continue
                        yield f"data: {_json_mode.dumps(event)}\n\n"
                        if event.get("type") in ("chat_done", "done"):
                            break
                finally:
                    _chat_agent._broadcaster.unsubscribe(channel_id, queue)
                    dispatch_task.cancel()

            return StreamingResponse(event_stream(), media_type="text/event-stream")

        @router.post("/chat/threads/{thread_id}/clarify-decision")
        async def post_clarify_decision(thread_id: str, request: dict) -> StreamingResponse:
            require_approval(request.get("expected_process_id"))
            import asyncio as _asyncio_clar
            import json as _json_clar
            answer = request.get("answer", "")
            channel_id = f"chat:{thread_id}"
            # Read the goal from the thread's last user message — don't trust the client.
            thread = _chat_agent._store.get_thread(thread_id)
            goal = ""
            if thread is not None:
                goal = next(
                    (m.content for m in reversed(thread.messages)
                     if m.role == "user" and not is_voice_message(m)), "")

            _active = getattr(_chat_agent, "_active_turns", None)
            if _active is not None:
                if thread_id in _active:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Thread {thread_id} already has a turn in progress")
                _chat_agent._broadcaster.clear_replay(channel_id)
                _chat_agent.launch_turn(  # type: ignore[attr-defined]
                    thread_id,
                    _chat_agent.resolve_clarify(  # type: ignore[attr-defined]
                        thread_id, answer, channel_id=channel_id, goal=goal),
                    channel_id=channel_id,
                )
                queue = _chat_agent._broadcaster.subscribe(channel_id)

                async def detached_clarify_stream():
                    try:
                        while True:
                            try:
                                event = await _asyncio_clar.wait_for(
                                    queue.get(), timeout=15.0)
                            except TimeoutError:
                                yield ": ping\n\n"
                                continue
                            yield f"data: {_json_clar.dumps(event)}\n\n"
                            if event.get("type") in ("chat_done", "done"):
                                break
                    finally:
                        _chat_agent._broadcaster.unsubscribe(channel_id, queue)

                return StreamingResponse(
                    detached_clarify_stream(), media_type="text/event-stream")

            # Legacy ChatAgent path has no clarify gate — degrade to an empty stream.
            _chat_agent._broadcaster.clear_replay(channel_id)

            async def _empty_clarify():
                yield 'data: {"type": "chat_done", "payload": {}}\n\n'

            return StreamingResponse(_empty_clarify(), media_type="text/event-stream")

        @router.post("/chat/threads/{thread_id}/edit-decision")
        async def post_edit_decision(thread_id: str, request: dict) -> dict:
            # Resolves a held-open per-edit gate. The continuation surfaces on the
            # ALREADY-open message SSE stream (the loop resumes), so this is a plain
            # JSON ack — not a new stream. Mirrors /step-decision (future.set_result).
            # gate_id addresses one of several pending gates (spec §4.5); it is routing,
            # not part of the decision, so it is stripped before the dict reaches the loop.
            raw_gate_id = request.pop("gate_id", None)
            gate_id = raw_gate_id if isinstance(raw_gate_id, str) else None
            try:
                ok = await _chat_agent.resolve_edit(  # type: ignore[attr-defined]
                    thread_id, request, gate_id=gate_id)
            except (GateNotFoundError, GateAmbiguousError) as exc:
                raise _gate_http_error(exc) from exc
            return {"ok": ok}

        @router.put("/project/trust")
        async def put_project_trust(request: dict) -> dict:
            from agentd.project_ownership import OWNER
            if not OWNER.active or request.get("process_id")!=OWNER.process_id or type(request.get("trusted")) is not bool:
                raise HTTPException(409,"Project session changed; reopen trust settings.")
            activity=getattr(_chat_agent,"project_activity",lambda _:{"supported":False})(OWNER.root)
            if not activity.get("supported") or any(t.get("turn_active") or t.get("agents_running") or t.get("sessions_running") or t.get("pending_gates") for t in activity.get("threads",[])):
                raise HTTPException(409,"Wait for project work, agents, sessions and decisions to finish before changing trust.")
            if any(t.pending_controller_gates for t in _chat_agent._store.list_threads(OWNER.root)):
                raise HTTPException(409,"Resolve pending decisions before changing trust.")
            setter=getattr(_chat_agent,"set_approval_mode",None)
            state=getattr(_chat_agent,"approval_state",lambda:None)()
            if setter is None or state is None: raise HTTPException(409,"Current controller required for project trust.")
            # Every transition first clamps edits/commands and bumps policy version,
            # fencing requests that captured an earlier Full access policy.
            setter(auto_accept=False,shell_policy=ShellPolicy.ASK,resolve_waiting=False,expected_process_id=state.process_id,expected_version=state.version,force_version=True)
            OWNER.trusted=request["trusted"]
            return OWNER.status(True)

        @router.put("/chat/threads/{thread_id}/title")
        async def put_thread_title(thread_id: str, request: dict) -> dict:
            from agentd.project_ownership import OWNER
            thread=_chat_agent._store.get_thread(thread_id)
            title=request.get("title")
            if thread is None or (OWNER.active and Path(thread.workspace_path).resolve()!=Path(OWNER.root)):
                raise HTTPException(404,"Conversation not in this project.")
            if not isinstance(title,str) or not title.strip() or len(title)>200 or any(ord(c)<32 for c in title):
                raise HTTPException(422,"Use a title of 1–200 printable characters.")
            _chat_agent._store.update_title(thread_id,title.strip())
            return {"thread_id":thread_id,"title":title.strip()}

        @router.put("/chat/approval-mode")
        async def put_approval_mode(request: ApprovalModeRequest) -> dict[str, object]:
            from agentd.project_ownership import OWNER
            if OWNER.active and not OWNER.trusted and request.shell_policy=="allow_all":
                raise HTTPException(409,"Trust this project, then explicitly choose Full access.")
            setter = getattr(_chat_agent, "set_approval_mode", None)
            if setter is None:
                raise HTTPException(status_code=409, detail="chat controller required")
            try:
                result = setter(
                    auto_accept=request.auto_accept,
                    shell_policy=ShellPolicy(request.shell_policy),
                    resolve_waiting=request.resolve_waiting,
                    expected_process_id=request.expected_process_id,
                    expected_version=request.expected_version,
                    sandbox=request.sandbox)
            except ApprovalConflict as exc:
                raise HTTPException(status_code=409, detail=exc.state.model_dump()) from exc
            return result.model_dump()

        @router.put("/chat/review-pref")
        async def put_chat_review_pref(request: ReviewPrefRequest) -> dict:
            """The one "Review each edit" value for the whole backend (spec §5.4). Turning
            auto-accept on accepts the edits waiting under it, in every thread."""
            set_pref = getattr(_chat_agent, "set_review_pref", None)
            if set_pref is None:  # legacy ChatAgent has no review control
                return {"auto_resolved": 0, "background": 0}
            try:
                result = set_pref(auto_accept=bool(request.auto_accept))
            except ApprovalManaged as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"auto_resolved": result.auto_resolved, "background": result.background}

        @router.put("/chat/plan-mode")
        async def put_chat_plan_mode(request: dict) -> dict:
            plan_mode = request.get("plan_mode")
            if not isinstance(plan_mode, bool):
                raise HTTPException(status_code=422, detail="plan_mode must be a boolean")
            set_mode = getattr(_chat_agent, "set_plan_mode", None)
            if set_mode is not None:
                set_mode(plan_mode)
            return {"plan_mode": plan_mode}

        @router.post("/chat/threads/{thread_id}/command-decision")
        async def post_chat_command_decision(
            thread_id: str, request: ChatCommandDecisionRequest,
        ) -> dict:
            # Resolves a held-open run_command gate. The continuation surfaces on the
            # already-open message SSE stream (the loop resumes), so this is a plain
            # JSON ack — mirrors /edit-decision (future.set_result).
            resolve = getattr(_chat_agent, "resolve_command", None)
            if resolve is None:
                return {"ok": False}
            decision = CommandDecision(**request.model_dump(exclude={"gate_id"}))
            try:
                ok = await resolve(thread_id, decision, gate_id=request.gate_id)  # type: ignore[misc]
            except (GateNotFoundError, GateAmbiguousError) as exc:
                raise _gate_http_error(exc) from exc
            return {"ok": ok}

        @router.post("/chat/threads/{thread_id}/mcp-decision")
        async def post_chat_mcp_decision(
            thread_id: str, request: ChatMcpDecisionRequest,
        ) -> dict:
            # Resolves a held-open mcp_tool gate — plain JSON ack, mirrors /command-decision.
            resolve = getattr(_chat_agent, "resolve_mcp", None)
            if resolve is None:
                return {"ok": False}
            decision = McpToolDecision(**request.model_dump(exclude={"gate_id"}))
            try:
                ok = await resolve(thread_id, decision, gate_id=request.gate_id)  # type: ignore[misc]
            except (GateNotFoundError, GateAmbiguousError) as exc:
                raise _gate_http_error(exc) from exc
            return {"ok": ok}

        @router.post("/chat/threads/{thread_id}/stop")
        async def post_stop_turn(thread_id: str) -> dict:
            # Stop a detached controller turn (replaces the old SSE-disconnect cancel).
            # Benign no-op when no turn is active. The legacy ChatAgent has no stop_turn —
            # report ok=false rather than 500.
            stop = getattr(_chat_agent, "stop_turn", None)
            if stop is None:
                return {"ok": False}
            ok = await stop(thread_id)  # type: ignore[misc]
            return {"ok": ok}

        @router.get("/chat/threads/{thread_id}/agents")
        async def list_thread_agents(thread_id: str, turn_id: str | None = None) -> dict:
            if _chat_agent._store.get_thread(thread_id) is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            rows = _chat_agent._store.list_agents(thread_id, turn_id)
            summaries = []
            for record in rows:
                summary = record.summary()
                member = _chat_agent._store.teams.member_for_agent(record.agent_id)
                if member and member.definition_override:
                    summary["name"] = member.definition_override["name"]
                summaries.append(summary)
            return {"agents": summaries}

        @router.get("/chat/threads/{thread_id}/agents/{agent_id}")
        async def get_thread_agent(thread_id: str, agent_id: str) -> dict:
            record = _chat_agent._store.get_agent(agent_id)
            if record is None or record.thread_id != thread_id:
                raise HTTPException(status_code=404, detail="Agent not found")
            # The backfill cursor (spec §5.5): the highest seq on a PERSISTED message, so an
            # event broadcast but not yet persisted is never skipped by the client.
            last_seq = max((int(m.metadata.get("seq", 0)) for m in record.transcript),
                           default=0)
            view = record.model_dump(mode="json")
            member = _chat_agent._store.teams.member_for_agent(agent_id)
            if member and member.definition_override:
                view.update(name=member.definition_override["name"],
                            definition=member.definition_override)
            return {**view, "last_seq": last_seq}

        @router.post("/chat/threads/{thread_id}/agents/stop-all")
        async def post_stop_all_agents(thread_id: str) -> dict:
            stop_all = getattr(_chat_agent, "stop_all_agents", None)
            if stop_all is None:
                return {"stopped": 0}
            return {"stopped": await stop_all(thread_id)}  # type: ignore[misc]

        @router.post("/chat/threads/{thread_id}/agents/{agent_id}/stop")
        async def post_stop_agent(thread_id: str, agent_id: str) -> dict:
            stop = getattr(_chat_agent, "stop_agent", None)
            if stop is None:
                return {"ok": False}
            return {"ok": await stop(thread_id, agent_id)}  # type: ignore[misc]

        # ── Teams (spec v2 §9) ───────────────────────────────────────────────
        # Read routes stay readable with the flag off (rows written while it was on);
        # /live only reports live teams when it is on (ChatController.live_teams).
        @router.get("/chat/threads/{thread_id}/usage")
        async def get_thread_usage(thread_id: str) -> dict[str, object]:
            """Token usage: main, every agent, every team by member (read-only)."""
            if _chat_agent._store.get_thread(thread_id) is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            breakdown = getattr(_chat_agent, "usage_breakdown", None)
            if breakdown is None:
                return {"total": None, "main": None, "agents": {}, "teams": {}}
            result: dict[str, object] = breakdown(thread_id)
            return result

        @router.get("/chat/threads/{thread_id}/teams")
        async def list_thread_teams(thread_id: str) -> dict[str, object]:
            if _chat_agent._store.get_thread(thread_id) is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            summaries = getattr(_chat_agent, "team_summaries", None)
            return {"teams": summaries(thread_id) if summaries is not None else []}

        @router.get("/chat/threads/{thread_id}/teams/{team_id}")
        async def get_thread_team(thread_id: str, team_id: str) -> dict[str, object]:
            detail = getattr(_chat_agent, "team_detail", None)
            found: dict[str, object] | None = (
                detail(thread_id, team_id) if detail is not None else None)
            if found is None:
                raise HTTPException(status_code=404, detail="Team not found")
            return found

        @router.post("/chat/threads/{thread_id}/teams/{team_id}/disband")
        async def post_disband_team(thread_id: str, team_id: str) -> dict[str, object]:
            disband = getattr(_chat_agent, "disband_team", None)
            if disband is None:
                return {"team_id": team_id, "phase": None}
            try:
                result: dict[str, object] = await disband(thread_id, team_id)
            except TeamInputError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return result

        @router.post("/chat/threads/{thread_id}/team-plan-decision")
        async def post_team_plan_decision(
            thread_id: str, request: TeamPlanDecisionRequest,
        ) -> dict[str, object]:
            require_approval(request.expected_process_id)
            # Spec v2 §8.5. Plain JSON: approval starts members in the background.
            decide = getattr(_chat_agent, "decide_team_plan", None)
            if decide is None:
                raise HTTPException(status_code=404, detail="Teams are not available")
            try:
                result: dict[str, object] = decide(
                    thread_id, request.gate_id, request.decision, request.feedback)
            except GateNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except TeamPlanConflict as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except TeamPlanInvalid as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return result

        # ── Chat rewind ──────────────────────────────────────────────────────
        # There is no is_terminal_status helper in domain/state_machine.py; the
        # terminal set is spelled out here rather than invented elsewhere.
        _REWIND_TERMINAL = {
            TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.ABORTED,
        }

        def _require_rewind(thread_id: str):
            """The rewind store and the thread, or a 404 when either is missing."""
            rewind = getattr(_chat_agent, "_rewind", None)
            if rewind is None:
                raise HTTPException(status_code=404, detail="rewind unavailable")
            thread = _chat_agent._store.get_thread(thread_id)
            if thread is None:
                raise HTTPException(status_code=404, detail="Thread not found")
            return rewind, thread

        def _blocking_task_id(thread, anchor_message_id: str) -> str | None:
            """A task referenced by the rewound span, if any.

            Exec sessions are deliberately NOT blocking — they are background shells,
            left running and merely named in the confirm dialog. A task is different:
            it holds its own shadow and promotes into the real workspace when it
            finishes, so one still running after a rewind would re-write the very
            files the rewind just reverted.
            """
            index = next((i for i, m in enumerate(thread.messages)
                          if m.id == anchor_message_id), None)
            if index is None:
                return None
            return next((m.task_id for m in thread.messages[index:] if m.task_id), None)

        async def _live_task_in_span(thread, message_id: str) -> str | None:
            blocking = _blocking_task_id(thread, message_id)
            if not blocking:
                return None
            try:
                task = await store.get(blocking)
            except KeyError:
                return None  # pruned task cannot still be writing
            return blocking if task.status not in _REWIND_TERMINAL else None

        @router.get("/chat/threads/{thread_id}/rewind-preview")
        async def get_rewind_preview(thread_id: str, message_id: str) -> dict:
            rewind, thread = _require_rewind(thread_id)
            message_id = resolve_rewind_anchor(_chat_agent._store, thread_id, message_id)
            preview = rewind.preview(thread_id, message_id)
            if preview is None:
                raise HTTPException(status_code=404, detail="No rewind point for that message")
            preview.blocked_by_task = await _live_task_in_span(thread, message_id)
            preview.blocked_by_agents = _chat_agent._store.live_agent_labels(thread_id)
            _team_names = getattr(_chat_agent, "live_team_names", None)
            if _team_names is not None:
                preview.blocked_by_agents = [*preview.blocked_by_agents,
                                             *(f"team {n}" for n in _team_names(thread_id))]
            sessions = []
            _exec_mgr = getattr(_chat_agent, "_exec_sessions", None)
            if _exec_mgr is not None:
                sessions = [{"id": s.get("id"), "command": s.get("command", "")}
                            for s in (_exec_mgr.live_summaries(thread_id) or [])]
            return {**preview.model_dump(), "sessions": sessions}

        from agentd.api.file_restore_routes import install_file_restore_routes
        install_file_restore_routes(router, _chat_agent)

        # Review baselines (desktop Changes, "since a checkpoint"). Read-only: metadata,
        # the rewind fold, and bounded bytes of a path that fold names.
        _BASELINE_MAX_BYTES = 1024 * 1024

        @router.get("/chat/threads/{thread_id}/checkpoints")
        async def get_checkpoints(thread_id: str) -> dict[str, object]:
            rewind: RewindStore = _require_rewind(thread_id)[0]
            return {"checkpoints": [
                {"seq": cp.seq, "anchor_message_id": cp.anchor_message_id,
                 "turn_id": cp.turn_id, "created_at": cp.created_at.isoformat(),
                 "files": [f.model_dump() for f in cp.files]}
                for cp in rewind.checkpoints(thread_id)]}

        @router.get("/chat/threads/{thread_id}/checkpoints/{seq}/baseline")
        async def get_checkpoint_baseline(thread_id: str, seq: int) -> dict[str, object]:
            rewind: RewindStore = _require_rewind(thread_id)[0]
            entries = rewind.baseline(thread_id, seq)
            if entries is None:
                raise HTTPException(status_code=404, detail="No checkpoint with that number")
            return {"seq": seq, "files": [e.model_dump() for e in entries]}

        @router.get("/chat/threads/{thread_id}/checkpoints/{seq}/baseline/file")
        async def get_checkpoint_baseline_file(
                thread_id: str, seq: int, path: str) -> dict[str, object]:
            rewind: RewindStore = _require_rewind(thread_id)[0]
            found = rewind.baseline_file(thread_id, seq, path, max_bytes=_BASELINE_MAX_BYTES)
            if found is None:
                raise HTTPException(status_code=404,
                                    detail="That file is not in this checkpoint's baseline")
            body: dict[str, object] = found.model_dump()
            if found.content is not None:
                body["content_base64"] = base64.b64encode(found.content).decode("ascii")
            return body

        @router.post("/chat/threads/{thread_id}/rewind")
        async def post_rewind(thread_id: str, request: dict) -> dict:
            rewind, thread = _require_rewind(thread_id)
            message_id = resolve_rewind_anchor(
                _chat_agent._store, thread_id, str(request.get("message_id") or ""))
            if thread_id in getattr(_chat_agent, "_active_turns", {}):
                raise HTTPException(
                    status_code=409,
                    detail="A turn is in flight for this thread — stop it before rewinding.")
            running = _chat_agent._store.live_agent_labels(thread_id)
            if running:
                raise HTTPException(
                    status_code=409,
                    detail=(f"Agents {', '.join(running)} are still running — stop them "
                            "before rewinding."))
            _team_names = getattr(_chat_agent, "live_team_names", None)
            live_teams = _team_names(thread_id) if _team_names is not None else []
            if live_teams:
                raise HTTPException(
                    status_code=409,
                    detail=(f"Team {', '.join(live_teams)} has not ended — disband it before "
                            "rewinding."))
            live_task = await _live_task_in_span(thread, message_id)
            if live_task:
                raise HTTPException(
                    status_code=409,
                    detail=(f"This span started task {live_task}, which is still running. "
                            "Cancel or abort it before rewinding."))

            # Read the anchor snapshot BEFORE restoring: restore() deletes the checkpoint
            # row, so reading it afterwards always yields None and would silently clear
            # the anchor instead of putting the right one back.
            checkpoint = _chat_agent._store.get_checkpoint_by_anchor(thread_id, message_id)
            anchor_md = checkpoint.memory_anchor_md if checkpoint else None
            # The rewound turns, read BEFORE restore() deletes their checkpoints.
            rewound_turns = (
                [cp.turn_id for cp in _chat_agent._store.list_checkpoints(thread_id)
                 if cp.seq >= checkpoint.seq] if checkpoint is not None else [])

            outcome = rewind.restore(thread_id, message_id)
            if outcome is None:
                raise HTTPException(status_code=404, detail="No rewind point for that message")
            forget_caches = getattr(_chat_agent, "forget_turn_caches", None)
            if forget_caches is not None:
                forget_caches(thread_id)

            # Memory is best-effort: it must never fail a rewind that already moved files.
            retired = 0
            harness = getattr(_chat_agent, "_memory_harness", None)
            if harness is not None and outcome.target_created_at is not None:
                try:
                    retired = harness.retire_since(
                        thread_id, outcome.target_created_at.isoformat())
                    rewind_evidence = getattr(harness, "rewind_evidence", None)
                    if callable(rewind_evidence):
                        retired += rewind_evidence(
                            thread_id, outcome.target_created_at.isoformat(),
                            outcome.target_memory_mseq,
                        )
                    harness.restore_anchor(thread_id, anchor_md)
                except Exception:
                    import logging as _logging
                    _logging.getLogger(__name__).warning(
                        "[rewind] memory cleanup failed", exc_info=True)
            removed_agents = 0
            forget = getattr(_chat_agent, "forget_rewound_agents", None)
            if forget is not None:
                try:
                    removed_agents = forget(
                        thread_id, rewound_turns, outcome.target_seq,
                        restored_files=outcome.restored_files + outcome.deleted_files)
                except Exception:
                    import logging as _logging
                    _logging.getLogger(__name__).warning(
                        "[rewind] sub-agent cleanup failed", exc_info=True)
            return {**outcome.model_dump(mode="json"), "retired_memories": retired,
                    "removed_agents": removed_agents}

    return router
