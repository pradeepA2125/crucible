"""Flag-select the chat handler: the new ChatController vs the legacy ChatAgent.

`CRUCIBLE_CHAT_CONTROLLER` is a TEMPORARY migration flag (not a long-term setting):
ship the controller behind it, default off until smoke-verified, flip to on, then
delete the legacy explore→classify→route pipeline at the `=0` retirement (Phase K).
Both handlers expose the same surface: handle_message(thread_id, message, channel_id,
step_review=None) plus `_store`/`_broadcaster` attrs the route reads.
"""
from __future__ import annotations

import logging
import os
from typing import Any

_FLAG_ENV = "CRUCIBLE_CHAT_CONTROLLER"
_TASK_SUBSYSTEM_ENV = "CRUCIBLE_TASK_SUBSYSTEM"
_TRUTHY = {"1", "true", "yes", "on"}


def is_controller_enabled() -> bool:
    return os.getenv(_FLAG_ENV, "0").strip().lower() in _TRUTHY


def is_task_subsystem_enabled() -> bool:
    """Whether the task-based path (create_task/resume + task UI) is active. Default OFF:
    the controller handles small + large changes inline via the todo ledger. Opt in with
    CRUCIBLE_TASK_SUBSYSTEM=1 (only coherent with CRUCIBLE_CHAT_CONTROLLER=1)."""
    return os.getenv(_TASK_SUBSYSTEM_ENV, "0").strip().lower() in _TRUTHY


def tasks_reachable() -> bool:
    """Whether anything can start a task: the legacy chat path always routes large changes
    to tasks; the controller only with the task subsystem on. Task-only machinery (the task
    loop's memory harness and its models) is built only when this holds."""
    return not is_controller_enabled() or is_task_subsystem_enabled()


def is_memory_enabled() -> bool:
    """Whether the memory harness (compaction + recall/remember) is active. Default ON;
    kill-switch via CRUCIBLE_MEMORY_ENABLED=0/false/no/off. Gates the controller's memory
    tools + prompt."""
    from agentd.memory.config import MemoryConfig
    return MemoryConfig.from_env(os.environ).enabled


def is_project_instructions_enabled() -> bool:
    """Whether a workspace AGENTS.md is injected into the controller system
    prompt. Default ON — reading the project's AGENTS.md is table-stakes parity.
    Kill-switch only: CRUCIBLE_PROJECT_INSTRUCTIONS=0 (or false/no/off)."""
    return os.getenv("CRUCIBLE_PROJECT_INSTRUCTIONS", "1").strip().lower() in _TRUTHY


def is_skills_enabled() -> bool:
    """Whether agentskills.io SKILL.md skills are discovered + offered to the
    controller (catalog + read_skill + /skill forced-load). Default OFF — new
    capability, ship dark. Opt in with CRUCIBLE_SKILLS_ENABLED=1."""
    return os.getenv("CRUCIBLE_SKILLS_ENABLED", "0").strip().lower() in _TRUTHY


def is_subagents_enabled() -> bool:
    """Whether the controller can dispatch sub-agents and guards shared-workspace writes
    (spec §12). Default ON since Phase 5 (after the live smoke). Kill-switch:
    CRUCIBLE_SUBAGENTS_ENABLED=0 (or false/no/off). Controller-only — inert when
    CRUCIBLE_CHAT_CONTROLLER is off."""
    return os.getenv("CRUCIBLE_SUBAGENTS_ENABLED", "1").strip().lower() in _TRUTHY


def is_chat_history_tools_enabled() -> bool:
    """Whether the main chat agent can list, search and read the other chats in its project
    (god mode spec, "The chat tools"). Default ON. Kill-switch:
    CRUCIBLE_CHAT_HISTORY_TOOLS=0 (or false/no/off). Controller-only."""
    return os.getenv("CRUCIBLE_CHAT_HISTORY_TOOLS", "1").strip().lower() in _TRUTHY


def is_driver_mode() -> bool:
    """This backend is the god mode driver: it belongs to no project and its agent can only
    read and drive chats through the desktop app (god mode plan 3). Default OFF; the desktop
    app sets CRUCIBLE_DRIVER_MODE=1 on the one backend it starts for this."""
    return os.getenv("CRUCIBLE_DRIVER_MODE", "").strip().lower() in _TRUTHY


def require_driver_prerequisites() -> None:
    """The driver marks what it sends as untrusted once it has read chat content, and that
    mark only acts while the injection defence is on. Without it the rule would be silently
    void, so the driver refuses to start."""
    from agentd.trust.config import is_injection_defense_enabled

    if not is_injection_defense_enabled():
        raise RuntimeError(
            "CRUCIBLE_DRIVER_MODE needs the injection defence: unset "
            "CRUCIBLE_INJECTION_DEFENSE (it is on by default) or turn driver mode off.")


def is_teams_enabled() -> bool:
    """Agent teams (spec v2 §7–§9). Default ON since Phase 6 (after the live smoke).
    Kill-switch: CRUCIBLE_TEAMS_ENABLED=0 (or false/no/off). Requires sub-agents: inert
    without them."""
    return os.getenv("CRUCIBLE_TEAMS_ENABLED", "1").strip().lower() in _TRUTHY


def is_mcp_enabled() -> bool:
    """Whether external MCP servers from .crucible/mcp.json are connected and
    offered to the controller. Default OFF — external tool execution, ship dark.
    Opt in with CRUCIBLE_MCP_ENABLED=1."""
    return os.getenv("CRUCIBLE_MCP_ENABLED", "0").strip().lower() in _TRUTHY


def is_capability_loading_enabled() -> bool:
    """Whether the main agent's MCP tool schemas are deferred behind load_capabilities
    (on-demand capability loading). Default ON since the 2026-10-20 rollout checks
    (docs/on-demand-capability-loading-pilot.md). Kill-switch:
    CRUCIBLE_CAPABILITY_LOADING_ENABLED=0 (or false/no/off). Inert without MCP."""
    return os.getenv("CRUCIBLE_CAPABILITY_LOADING_ENABLED", "1").strip().lower() in _TRUTHY


def capability_load_mode() -> str:
    """How the main agent is taught to load deferred MCP tools: "tools" (default: the
    listed tools it needs, by exact name, and a whole server when it is unsure) or
    "namespace" (a whole server per load). Anything else means the default."""
    mode = os.getenv("CRUCIBLE_CAPABILITY_LOAD_MODE", "tools").strip().lower()
    return mode if mode in {"namespace", "tools"} else "tools"


def warn_if_incoherent_flags(logger: logging.Logger) -> None:
    """Task-subsystem OFF only works when the controller is ON (the legacy ChatAgent's
    large_change branch has nowhere to go without create_task). Warn — do not fail."""
    if not is_task_subsystem_enabled() and not is_controller_enabled():
        logger.warning(
            "incoherent flags: CRUCIBLE_TASK_SUBSYSTEM is off but CRUCIBLE_CHAT_CONTROLLER "
            "is also off — large changes have no path. Set CRUCIBLE_CHAT_CONTROLLER=1."
        )
    # Sub-agents are controller-only. Warn only when explicitly turned on (spec §12) —
    # the default is not a user decision.
    explicit = os.getenv("CRUCIBLE_SUBAGENTS_ENABLED", "").strip().lower() in _TRUTHY
    if explicit and not is_controller_enabled():
        logger.warning(
            "incoherent flags: CRUCIBLE_SUBAGENTS_ENABLED is on but CRUCIBLE_CHAT_CONTROLLER "
            "is off — sub-agents are controller-only. Set CRUCIBLE_CHAT_CONTROLLER=1.")
    explicit_teams = os.getenv("CRUCIBLE_TEAMS_ENABLED", "").strip().lower() in _TRUTHY
    if explicit_teams and not is_subagents_enabled():
        logger.warning(
            "incoherent flags: CRUCIBLE_TEAMS_ENABLED is on but sub-agents are off — "
            "teams need CRUCIBLE_SUBAGENTS_ENABLED.")
    # Default ON while MCP defaults OFF: warn only when explicitly turned on.
    explicit_loading = os.getenv(
        "CRUCIBLE_CAPABILITY_LOADING_ENABLED", "").strip().lower() in _TRUTHY
    if explicit_loading and not is_mcp_enabled():
        logger.warning(
            "incoherent flags: CRUCIBLE_CAPABILITY_LOADING_ENABLED is on but "
            "CRUCIBLE_MCP_ENABLED is off — there are no MCP tools to load on demand.")


def select_chat_handler(
    *,
    workspace_path: str,
    transport: Any,
    model: str,
    thread_store: Any,
    orchestrator: Any | None,
    broadcaster: Any,
    retrieval_client: Any | None = None,
    shell_policy: Any = None,
    command_decision_timeout_sec: float = 0.0,
    local_models: Any = None,
) -> Any:
    """Return the flag-selected chat handler. The controller wraps transport+model
    in a ReasoningEngineImpl (it drives the loop through the engine seam, scriptable);
    the legacy agent takes the raw transport+model directly. shell_policy /
    command_decision_timeout_sec gate run_command in controller EDIT turns (same env
    knobs as the task path); ignored by the legacy ChatAgent (no run_command path)."""
    if is_driver_mode():
        # Driver mode implies the controller and uses none of the project collaborators
        # below (instructions, skills, MCP, sessions, rewind, sandbox).
        require_driver_prerequisites()
        import os

        from agentd.chat.controller import ChatController
        from agentd.domain.models import ShellPolicy
        from agentd.driver.prompts import DRIVER_VOICE_RULES
        from agentd.driver.requests import HostRequests
        from agentd.memory.config import MemoryConfig
        from agentd.memory.harness import build_memory_harness
        from agentd.reasoning.engine import DefaultReasoningEngine

        return ChatController(
            workspace_path=workspace_path,
            reasoning_engine=DefaultReasoningEngine(
                model=model, transport=transport, driver_mode=True),
            thread_store=thread_store,
            orchestrator=None,
            broadcaster=broadcaster,
            shell_policy=ShellPolicy.ASK,
            # No workspace scope: compaction only. The driver's conversation is full of
            # other chats' content, and none of it may be stored or recalled as memory.
            memory_harness=build_memory_harness(
                MemoryConfig.from_env(os.environ), transport, model, workspace_path=None,
                local_models=local_models),
            driver_requests=HostRequests(),
            screen_requests=HostRequests(),
            voice_decide_rules=DRIVER_VOICE_RULES,
        )
    if is_controller_enabled():
        import os

        from agentd.chat.controller import ChatController
        from agentd.domain.models import ShellPolicy
        from agentd.instructions.loader import ProjectInstructionsLoader
        from agentd.memory.config import MemoryConfig
        from agentd.memory.harness import build_memory_harness
        from agentd.reasoning.engine import DefaultReasoningEngine

        # Within-run compaction + cross-session memory for controller turns (no-op unless
        # CRUCIBLE_MEMORY_ENABLED). workspace_path enables consolidation (workspace scope).
        memory_harness = build_memory_harness(
            MemoryConfig.from_env(os.environ), transport, model, workspace_path=workspace_path,
            local_models=local_models,
        )
        # Auto-inject the workspace AGENTS.md into the controller system prompt (default on;
        # mtime-cached so an edit self-updates without a restart). Frozen workspace_path.
        project_instructions_loader = (
            ProjectInstructionsLoader(workspace_path)
            if is_project_instructions_enabled()
            else None
        )
        # Discover agentskills.io SKILL.md skills for the controller catalog (default off;
        # mtime-cached so a skill add self-updates without a restart). Frozen workspace_path.
        from agentd.skills.loader import SkillCatalogLoader

        skill_catalog_loader = (
            SkillCatalogLoader(workspace_path) if is_skills_enabled() else None
        )
        # MCP servers (default off): the manager is CONSTRUCTED here (frozen
        # workspace_path, mirrors the other loaders) but CONNECTS in main.py's
        # startup event handler — this factory runs at module import with no
        # event loop, and the SDK's transports need one (spec §3.2/§3.6).
        mcp_manager = None
        if is_mcp_enabled():
            from agentd.mcp.client import McpConnectionManager
            from agentd.mcp.config import McpConfigLoader
            from agentd.mcp.secrets import McpSecrets

            mcp_manager = McpConnectionManager(
                McpConfigLoader(workspace_path), secrets=McpSecrets.from_environment()
            )
        # PTY exec sessions (default off): one process-scoped SessionManager over
        # the frozen workspace_path; main.py registers startup reap + shutdown
        # kill-all (the MCP-manager pattern).
        exec_manager = None
        from agentd.exec_sessions.config import is_exec_sessions_enabled

        if is_exec_sessions_enabled():
            from pathlib import Path

            from agentd.exec_sessions.manager import SessionManager

            exec_manager = SessionManager(Path(workspace_path))
        # Rewind checkpoints ride the frozen workspace_path, same as every other
        # workspace-scoped collaborator here.
        from pathlib import Path as _Path

        from agentd.chat.rewind import RewindStore
        from agentd.sandbox.runtime import SandboxRuntime

        rewind_store = RewindStore(thread_store, _Path(workspace_path))
        return ChatController(
            workspace_path=workspace_path,
            reasoning_engine=DefaultReasoningEngine(
                model=model,
                transport=transport,
                project_instructions_loader=project_instructions_loader,
                skill_catalog_loader=skill_catalog_loader,
            ),
            thread_store=thread_store,
            orchestrator=orchestrator,
            broadcaster=broadcaster,
            retrieval_client=retrieval_client,
            shell_policy=shell_policy or ShellPolicy.ASK,
            command_decision_timeout_sec=command_decision_timeout_sec,
            memory_harness=memory_harness,
            mcp_manager=mcp_manager,
            exec_session_manager=exec_manager,
            rewind_store=rewind_store,
            sandbox_runtime=SandboxRuntime(_Path(workspace_path)),
        )

    from agentd.chat.agent import ChatAgent

    return ChatAgent(
        workspace_path=workspace_path,
        transport=transport,
        model=model,
        thread_store=thread_store,
        orchestrator=orchestrator,
        broadcaster=broadcaster,
        retrieval_client=retrieval_client,
    )
