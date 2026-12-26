"""ChatController — dynamic agentic chat handler (flag-selected vs ChatAgent).

Mirrors ChatAgent's public surface (handle_message + _store/_broadcaster attrs
the route reads) but runs ONE ControllerLoop per turn instead of the
explore→classify→route pipeline. F1 implements QA + clarify; propose_mode gate
(F2) and the per-edit review gate (F3) build on this.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast
from uuid import uuid4

from agentd.approvals.auto_gate import AutoGate, is_control_key
from agentd.approvals.judge import (
    AutoJudge,
    TransportSource,
    auto_judge_timeout_sec,
    auto_judge_turn_uncached_tokens,
)
from agentd.approvals.judge_context import JudgeContext, build_judge_context
from agentd.approvals.types import JudgeRequest, PendingActionKind
from agentd.chat.approval import (
    ApprovalConflict,
    ApprovalManaged,
    ApprovalModeResult,
    ApprovalState,
)
from agentd.chat.controller_factory import (
    is_capability_loading_enabled,
    is_chat_history_tools_enabled,
    is_project_instructions_enabled,
    is_skills_enabled,
    is_subagents_enabled,
    is_task_subsystem_enabled,
    is_teams_enabled,
)
from agentd.chat.controller_loop import (
    LONE_REPORT_STATUSES,
    TEAM_REPORT_STATUSES,
    ControllerLoop,
    ControllerLoopExhausted,
    ControllerOutcome,
)
from agentd.chat.controller_phase import ControllerPhaseSM
from agentd.chat.conversation import (
    ConversationError,
    ConversationReceipt,
    ConversationService,
    progress_snapshot,
)
from agentd.chat.driven import (
    DrivenThreads,
    carries_driver_note,
    driver_request_block,
    title_from_reading,
)
from agentd.chat.edit_session import TurnEditSession
from agentd.chat.gate_claims import GateClaim
from agentd.chat.models import (
    AgentRecord,
    ChatMessage,
    ChatThread,
    GateAgent,
    GateAmbiguousError,
    GateNotFoundError,
    GateTeam,
    LastTurn,
    NoticeRecord,
    PendingGate,
    TurnOutcome,
    is_chat_news,
    is_screen_message,
    is_voice_message,
)
from agentd.chat.protected_paths import (
    AgentProtection,
    MainProtection,
    TeamProtection,
    command_mentions_protected,
    is_protected,
)
from agentd.chat.rewind import RewindStore
from agentd.chat.todo_ledger import TodoLedger
from agentd.chat.todo_source import TodoToolSource
from agentd.chat.turn_control import ChatTurnControl
from agentd.chat.voice_agent import (
    VoiceAgent,
    VoiceAgentUnavailable,
    VoiceContext,
    voice_history,
)
from agentd.domain.models import (
    ApprovalOutcome,
    CommandDecision,
    DeniedBy,
    Escalation,
    McpToolDecision,
    ShellPolicy,
)
from agentd.driver.chat_news import (
    NEWS_SYSTEM,
    ChatNewsBody,
    ChatStatus,
    chats_for_voice,
    news_message,
)
from agentd.driver.earlier_words import earlier_user_words
from agentd.driver.prompts import SCREEN_ENDED_LINE, screen_running_line
from agentd.driver.requests import HostRequests
from agentd.driver.shared_memory import (
    carries_memory_note,
    conversation_for_voice,
    earlier_findings,
    holds_others_text,
    since_last_request,
)
from agentd.driver.tool_source import CONTENT_READS, SCREEN_STARTED, DriverToolSource
from agentd.driver.voice_screen import screen_for_voice
from agentd.instructions.loader import ProjectInstructionsLoader
from agentd.memory.harness import NO_OP_HARNESS, MemoryHarness
from agentd.memory.models import ObservedPrompt
from agentd.performance import mark, profile_async, profile_workspace_turn, span
from agentd.prompting.tagged import RenderContext
from agentd.providers.availability import ProviderUnavailable
from agentd.providers.contracts import ModelJsonTransport
from agentd.providers.plan_access import (
    ProviderAccessStopped,
    access_payload,
    describe_access_stop,
    find_access_stop,
)
from agentd.providers.rate_limit import CALL_PRIORITY
from agentd.providers.usage import METER, USAGE_OWNER, Usage
from agentd.runtime.artifacts import chat_turn_artifacts_root
from agentd.sandbox.runtime import SandboxRuntime
from agentd.screen.action_log import ActionLog
from agentd.screen.driving import DrivingGate
from agentd.screen.operator import ScreenOperator
from agentd.screen.run import ActionRecord
from agentd.screen.tasks import ScreenTasks
from agentd.skills.loader import UNTRUSTED_SKILLS_TEXT, SkillCatalogLoader
from agentd.skills.tool_source import SkillToolSource, cap_skill_body
from agentd.subagents.agent_files import AgentCatalogLoader
from agentd.subagents.config import (
    NOTICE_BATCH_SEC,
    DispatchCapExceeded,
    subagent_max_concurrent,
    subagent_max_depth,
    subagent_max_iters,
    subagent_max_live_per_thread,
    subagent_max_wake_turns,
)
from agentd.subagents.constraints import resolve_constraints
from agentd.subagents.context import AgentContext, new_agent_id
from agentd.subagents.definitions import (
    BUILTIN_AGENTS,
    AgentDefinition,
    definition_from_json,
    definition_to_json,
)
from agentd.subagents.events import SequencedBroadcaster
from agentd.subagents.framing import MENTION_KIND, frame
from agentd.subagents.inbox import InboxItem
from agentd.subagents.notices import (
    build_fold,
    notice_author,
    notice_body,
    notice_fold_max_tokens,
    notice_turn_input,
)
from agentd.subagents.permissions import (
    child_allowed_types,
    child_tool_names,
)
from agentd.subagents.runtime import (
    IDLE_STATUSES,
    LIVE_STATUSES,
    AgentBusyError,
    AgentHandle,
    AgentNotFoundError,
    AgentNotYoursError,
    AgentSupervisor,
    ChildResult,
    DispatchRequest,
    active_seconds,
    agent_channel,
)
from agentd.subagents.tool_source import (
    AgentResultEntry,
    QueuedAgent,
    SubAgentOps,
    SubAgentToolSource,
)
from agentd.subagents.transcript import AgentTranscript
from agentd.subagents.vcs_guard import vcs_refusal
from agentd.subagents.write_log import MAIN_AGENT_ID, WorkspaceWriteLog, WriteGuard
from agentd.teams.config import (
    team_budget_per_member,
    team_max_budget,
    team_max_live_per_thread,
    team_max_wakes,
    team_round_timeout_s,
)
from agentd.teams.controller_ops import TeamWorkflowOps
from agentd.teams.coordinator import Delivery, TeamCoordinator
from agentd.teams.implementation import ImplementationReport, chain_checks
from agentd.teams.models import (
    LIVE_TEAM_PHASES,
    TeamActivity,
    TeamMember,
    TeamPost,
    TeamRecord,
    new_team_id,
)
from agentd.teams.report_fields import ReportFields
from agentd.teams.scope import team_edit_refusal
from agentd.teams.service import ActivationCounters, AgentInfo, TeamService
from agentd.teams.tools import (
    MEMBER_TOOL_NAMES,
    CreateTeamRequest,
    MainTeamOps,
    MainTeamToolSource,
    TeamToolSource,
)
from agentd.teams.trace import CoordinatorTrace
from agentd.teams.validation import (
    TEXT_MAX,
    TeamInputError,
    TeamPlanConflict,
    TeamPlanInvalid,
    check_assignments,
    parse_assignments,
)
from agentd.telemetry.context import TurnKind
from agentd.telemetry.spans import agent_span, turn_span
from agentd.tools.command_rules import CommandRuleStore, rule_from_decision
from agentd.tools.sources import AggregatingToolRegistry, BuiltinToolSource
from agentd.trust.invisible import invisible_note, scan_invisible
from agentd.trust.project_trust import project_trust_for
from agentd.trust.tool_output import mention_block
from agentd.trust.turn_taint import TurnTaint
from agentd.workspace.promote import promote_files

if TYPE_CHECKING:
    from agentd.chat.storage import ChatThreadStore
    from agentd.domain.models import DiffEntry
    from agentd.eval.trajectory.online import OnlineEvaluator
    from agentd.orchestrator.broadcaster import EventBroadcaster
    from agentd.orchestrator.engine import AgentOrchestrator
    from agentd.reasoning.contracts import ReasoningEngine
    from agentd.retrieval.artifact_client import RetrievalArtifactClient

logger = logging.getLogger(__name__)

# Requests whose turn ids are remembered for episode settling.
_REQUEST_TURNS_LIMIT = 512


@dataclass(frozen=True)
class _TurnInfo:
    """What a turn's trace file records about the turn itself (observability spec §6.3)."""
    started_at: str
    turn_kind: TurnKind
    request_id: str | None
    trace_id: str | None
    span_id: str | None

# Seconds to hold a per-edit review gate open before auto-rejecting (0 = forever).
# Mirrors CRUCIBLE_COMMAND_DECISION_TIMEOUT_SEC; guards against a dropped SSE client
# leaving the turn hung on a future that never resolves.
_EDIT_DECISION_TIMEOUT_ENV = "CRUCIBLE_CHAT_EDIT_DECISION_TIMEOUT_SEC"

TEAM_DELTA = "\x00team-delta\x00"   # replaced by the member's rendered delta in _activate


def team_channel(thread_id: str, team_id: str) -> str:
    return f"chat:{thread_id}:team:{team_id}"


def wake_cause(post: TeamPost, label: str) -> str:
    """Why `label` is concerned by `post` (spec 2026-10-05 §4.2)."""
    if post.recipient == label:
        return "message"
    if post.author == "main":
        return "main_post"
    if "team" in post.mentions:
        return "team_mention"
    return "mention"


def _last_view(event: TeamActivity | None) -> dict[str, object] | None:
    """A member's latest event, slim — only what the card's state phrase needs."""
    if event is None:
        return None
    return {"kind": event.kind, "at": event.at.isoformat(), "cause_seq": event.cause_seq,
            "by": event.payload.get("by"), "status": event.payload.get("status"),
            "activation": event.activation,
            "waiting_on": event.payload.get("waiting_on") or []}


def _usage_view(usage: Usage) -> dict[str, int]:
    return {"requests": usage.requests, "input": usage.prompt_tokens,
            "output": usage.completion_tokens, "cached": usage.cached_tokens}


def _usage_sum(parts: list[Usage]) -> Usage:
    total = Usage()
    for part in parts:
        total.requests += part.requests
        total.prompt_tokens += part.prompt_tokens
        total.completion_tokens += part.completion_tokens
        total.cached_tokens += part.cached_tokens
        total.wait_ms += part.wait_ms
    return total


def _team_counts(posts: list[TeamPost], labels: list[str]) -> dict[str, object]:
    proposals = []
    for p in posts:
        if p.kind != "proposal" or p.closed is not None:
            continue
        latest: dict[str, str] = {}
        for s in posts:
            if s.ref_id == p.proposal_id and s.kind in ("agree", "object"):
                latest[s.author] = s.kind
        agree = sum(1 for v in latest.values() if v == "agree")
        objected = sum(1 for v in latest.values() if v == "object")
        pending = sum(1 for label in labels if label not in latest and label != p.author)
        proposals.append({"id": p.proposal_id, "agree": agree, "object": objected,
                          "pending": pending})
    return {"posts": len(posts), "proposals": proposals}


def _round_progress(team: TeamRecord, activity: list[TeamActivity]) -> dict[str, object] | None:
    """The card's progress bar (spec 2026-10-05 §9): whom the round started and who has its
    final report in. Changes only at activation boundaries, so it is safe in /live."""
    if team.phase != "DELIBERATING":
        return None
    starts = [e for e in activity
              if e.kind == "round_started" and e.payload.get("round") == team.round]
    if not starts:
        return None
    start = starts[-1]
    labels = [str(m.get("label")) for m in start.payload.get("members", [])
              if isinstance(m, dict)]
    last: dict[str, str] = {}
    for e in activity:
        if e.aseq > start.aseq and e.kind in ("wrapped_up", "requeued") and e.label in labels:
            last[e.label] = e.kind
    return {"round": team.round, "members": labels,
            "reported": [lb for lb in labels if last.get(lb) == "wrapped_up"]}


def _activation_stats(record: AgentRecord, posts: list[TeamPost]) -> dict[str, object]:
    """This activation's counts for its wrap-up row: tool calls since the last divider,
    and the member's posts / messages / stances since the activation started."""
    started = record.activation_started_at
    tools = 0
    for message in reversed(record.transcript):
        if message.metadata.get("divider"):
            break
        events = message.metadata.get("tool_events")
        if isinstance(events, list):
            tools += len(events)
    mine = [p for p in posts if p.author == record.label
            and (started is None or p.created_at >= started)]
    duration_ms = (int((datetime.now(UTC) - started).total_seconds() * 1000)
                   if started is not None else 0)
    return {
        "duration_ms": duration_ms, "tools": tools,
        "posts": sum(1 for p in mine if p.kind in ("post", "proposal") and p.recipient is None),
        "messages": sum(1 for p in mine if p.recipient is not None),
        "stances": sum(1 for p in mine if p.kind in ("agree", "object")),
    }


def _explore_context_from_history(
    history: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Derive the planner's pre_explored_context from the controller's turn history.

    Walks the verbatim conversation and emits one entry per *tool call* — pairing
    each ``tool_call`` assistant turn with its following ``tool_result`` turn. Edits,
    terminals (answer/clarify/propose_mode/submit_changes), correction/dedup ``{}``
    turns and retrieval-refresh notes have no ``type=="tool_call"`` assistant and are
    naturally excluded. The result is the tool_result's full content — uncapped, since
    the history holds the verbatim output (unlike the 4000-capped tool_events pills).
    ``is_error`` is not carried in the history shape, so it defaults to False; the
    error text, when any, is already in the result content.
    """
    out: list[dict[str, object]] = []
    for index, entry in enumerate(history):
        if entry.get("role") != "assistant":
            continue
        raw = entry.get("content")
        if not isinstance(raw, str):
            continue
        try:
            action = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if not isinstance(action, dict):
            continue
        if action.get("type") == "tool_calls":
            batch_id = action.get("batch_id")
            results = {str(r.get("id")): r for r in history
                       if r.get("role") == "tool_result" and r.get("batch_id") == batch_id}
            for node in action.get("calls", []):
                result = results.get(str(node.get("id")))
                if (
                    result is not None
                    and result.get("status") == "success"
                    and not result.get("is_error")
                ):
                    out.append({"tool": node.get("tool", ""), "args": node.get("args", {}),
                                "result": result.get("content", ""), "is_error": False})
            continue
        if action.get("type") != "tool_call":
            continue
        nxt = history[index + 1] if index + 1 < len(history) else None
        result = ""
        if isinstance(nxt, dict) and nxt.get("role") == "tool_result":
            result = str(nxt.get("content", ""))
        out.append({
            "tool": action.get("tool", ""),
            "args": action.get("args", {}),
            "result": result,
            "is_error": False,
        })
    return out


@dataclass(frozen=True)
class ReviewPrefResult:
    auto_resolved: int   # pending edit gates accepted by turning auto-accept on
    background: int      # of those, gates raised by sub-agents (spec §5.4)


@dataclass
class TurnDispatches:
    """What the main agent dispatched and waited on in the current turn (spec §4.1)."""
    dispatched: dict[str, str] = field(default_factory=dict)   # agent id -> on_finish
    waited: set[str] = field(default_factory=set)
    redirected: bool = False


_WAKE_CAP_TEXT = "🔔 Agents keep finishing — I'll tell you about them at your next message."

_MENTION_HEADER = f'kind="{MENTION_KIND}"'


def carries_mentions(text: str) -> bool:
    """The text holds @-mentioned file contents: the user chose the file, not what it says."""
    return "<<<agent-content " in text and _MENTION_HEADER in text


def history_carries_untrusted(history: list[dict[str, object]] | None) -> bool:
    """Earlier turns' tool output is replayed into this turn's context, so it can still
    steer what the model does now: framed content anywhere in the history counts."""
    return any(entry.get("role") == "tool_result"
               and "<<<agent-content " in str(entry.get("content") or "")
               for entry in history or [])


def turn_starts_tainted(plan_context: dict[str, object]) -> bool:
    """A turn woken by notices has no user message, and untrusted AGENTS.md notes and
    @-mentioned files are repository text from the first step: none may back a "the user
    said" memory, or let Auto send anything off the machine without asking (Phase 3a)."""
    return bool(plan_context.get("notice_turn")
                or plan_context.get("untrusted_project_notes")
                or carries_mentions(str(plan_context.get("goal") or ""))
                or carries_memory_note(str(plan_context.get("goal") or ""))
                or carries_driver_note(str(plan_context.get("goal") or "")))


def referenced_files_block(mentioned_files: list[dict[str, str]] | None) -> str:
    """The goal's "Referenced files" section, each file framed as data (Phase 1)."""
    blocks = "\n\n".join(
        mention_block(f["path"], f.get("content", ""))
        for f in mentioned_files or [] if f.get("path"))
    return f"\n\n---\nReferenced files:\n{blocks}" if blocks else ""


def _with_mentioned_files(message: str, mentioned_files: list[dict[str, str]] | None) -> str:
    """@-mentions are turn-scoped: the model sees the referenced file content only for the
    turn the message starts (it feeds that turn's goal). The persisted message keeps the
    short original text, tagged with the paths only."""
    return message + referenced_files_block(mentioned_files)


_VOICE_DECISION_TTL_SEC = 120.0
_VOICE_DECISION_LIMIT = 64
@dataclass
class _VoiceDecisionEntry:
    thread_id: str
    utterance: str
    turn_id: str | None
    action: str
    say: str
    request: str
    created_at: float
    basis: str = ""
def voice_request_block(request: str, basis: str) -> str:
    """The goal's note for a spoken request: the voice agent's self-contained reading
    (advisory, after the user's own words) and only the exchange it rests on. Small talk
    from the voice conversation never reaches the coding agent."""
    block = ("\n\n---\nSpoken request. The user's words above take precedence over this "
             f"reading.\nVoice assistant's reading: {request}")
    if basis:
        block += f"\nIt rests on this spoken exchange:\n{basis}"
    return block


# How often a turn may be held open for agent reports that are still arriving (spec §5.2).
_MAX_ARRIVAL_REDIRECTS = 5
# After this many approved Auto asks in a row, the next card offers Accept edits.
_AUTO_ASK_STREAK_OFFER = 3


def _decision_breadcrumb(command: str, escalation: Escalation | None, approved: bool) -> str:
    if escalation is None:
        return f"✓ Command approved: {command}" if approved else f"✗ Command rejected: {command}"
    if escalation.kind == "allow_hosts":
        hosts = ", ".join(escalation.hosts)
        return (f"✓ Network access allowed: {hosts}" if approved
                else f"✗ Network access refused: {hosts}")
    return (f"✓ Allowed outside the sandbox: {command}" if approved
            else f"✗ Not allowed outside the sandbox: {command}")


def _tool_kind(native_web: bool, native_fetch: bool) -> PendingActionKind:
    return "web_fetch" if native_fetch else "web_search" if native_web else "mcp"


def _divider_text(activation_input: str) -> str:
    """`↩ Message from main: "<first line>"` (spec §3.2 item 4): the source line, then the
    first line of what was said, so the transcript shows why the agent ran again."""
    lines = [line.strip() for line in activation_input.splitlines() if line.strip()]
    if not lines:
        return "↩ resumed"
    # The failed-run note puts the old report first, and a report can contain lines that
    # end in ':' — so the "Message from …:" line wins when there is one.
    source = next((line for line in lines if line.startswith("Message from")),
                  next((line for line in lines if line.endswith(":")), lines[0]))
    after = lines[lines.index(source) + 1:] if source in lines else []
    return f'↩ {source} "{after[0]}"' if after else f"↩ {source}"


class ChatController:
    def __init__(
        self,
        *,
        workspace_path: str,
        reasoning_engine: ReasoningEngine,
        thread_store: ChatThreadStore,
        orchestrator: AgentOrchestrator | None,
        broadcaster: EventBroadcaster,
        retrieval_client: RetrievalArtifactClient | None = None,
        shell_policy: ShellPolicy = ShellPolicy.ASK,
        command_decision_timeout_sec: float = 0.0,
        memory_harness: MemoryHarness = NO_OP_HARNESS,
        mcp_manager: object | None = None,
        exec_session_manager: object | None = None,
        rewind_store: RewindStore | None = None,
        vision_capable: bool = False,
        sandbox_runtime: SandboxRuntime | None = None,
        driver_requests: HostRequests | None = None,
        screen_requests: HostRequests | None = None,
        voice_decide_rules: str = "",
    ) -> None:
        self._workspace_path = workspace_path
        self._voice_decide_rules = voice_decide_rules
        # Set only on the god mode driver backend: this controller's agent reads and
        # drives chats through the desktop app and has no other tool (see agentd/driver).
        self.driver_requests = driver_requests
        # Driver mode only: a second lane to the app for screen operations.
        self.screen_requests = screen_requests
        self.screen_tasks = (
            ScreenTasks(partial(self._screen_operator, screen_requests), thread_store,
                        screen_requests, ActionLog(workspace_path))
            if screen_requests is not None else None)
        # Driver mode: by thread, the last turn's answer that was a question. In memory only: it is
        # spoken right after the turn.
        self._driver_question: dict[str, str] = {}
        self._instructions_loader = ProjectInstructionsLoader(workspace_path)
        # The command sandbox (None in tests and legacy factories: commands run as before).
        self._sandbox = sandbox_runtime
        self._reasoning = reasoning_engine
        self._vision_capable = vision_capable
        self._store = thread_store
        self._orchestrator = orchestrator
        self._broadcaster = broadcaster
        from agentd.chat.context_usage import ContextUsageTracker
        self._context_usage = ContextUsageTracker(
            lambda thread, payload: broadcaster.broadcast(
                f"chat:{thread}", {"type": "context_usage", "payload": payload}))
        self._retrieval = retrieval_client
        self._memory_harness = memory_harness
        # Rewind checkpoints. None when no store is wired (tests, legacy factories) —
        # every call site guards on it, so rewind is purely additive.
        self._rewind = rewind_store
        # Task subsystem flag (default OFF): gates create_task/resume mode handoff and the
        # task-mode prompt injection. Process-fixed — resolved once, like the controller flag.
        self._task_subsystem_enabled = is_task_subsystem_enabled()
        # run_command gating for ACTIVE turns (PLAN bars it entirely — see
        # controller_loop._decide_state_change_correction). Mirrors the task path's
        # CRUCIBLE_SHELL_POLICY / CRUCIBLE_COMMAND_DECISION_TIMEOUT_SEC.
        self._shell_policy = shell_policy
        self._driven = DrivenThreads(self._newest_user_message_is_driven)
        # Turns that ran while their chat was driven. Sub-agents and team members carry
        # the id of the turn that created them, so their later activations are
        # recognised as the driver's work after the user takes the chat back.
        self._driven_turns: set[str] = set()
        # Auto mode's decision order. The judge is attached once the reasoning engine's
        # transport is known; until then it stays None, which makes Auto ask instead.
        self._auto_gate = AutoGate(Path(workspace_path), Path.home(), judge=None)
        self._auto_judge: AutoJudge | None = None
        self._judge_rewinds: dict[str, int] = {}
        # Consecutive Auto asks the user approved, per thread (the switch offer).
        self._auto_ask_streak: dict[str, int] = {}
        if getattr(reasoning_engine, "_transport", None) is not None:
            # Re-read per judgment: a provider hot-swap mutates the engine in place.
            self._attach_judge(lambda: (self._reasoning._transport,
                                        str(getattr(self._reasoning, "_model", ""))))
        self._command_decision_timeout_sec = max(0.0, command_decision_timeout_sec)
        # Per-thread controller conversation history — the cache prefix replayed as
        # seed_history on the next turn (clarify/discuss resume, spec §12).
        # TODO(controller): unbounded per-thread growth; eviction/compaction is owned
        # by the future agent-memory module (spec §6 defers it). Fine for v1.
        self._histories: dict[str, list[dict[str, object]]] = {}
        # Per-thread carried prompt-size observation — closes the same turn-boundary
        # gap _histories closes for conversation state. Without this, a
        # fresh ControllerLoop resets its observation to None every run(), so every
        # turn's first compaction decision fell back to the character estimate on the
        # largest history the thread had ever accumulated, and the exact provider
        # count could only ever matter inside a single long turn (final whole-branch
        # review, finding 1). Threaded through ControllerLoop.run()'s observed_prompt
        # param and read back via loop.partial_observed_prompt(); None until the first
        # usage-reporting call, and cleared whenever a compaction rewrites history
        # (ControllerLoop invalidates it internally — see its _iterate).
        self._observed_prompts: dict[str, ObservedPrompt | None] = {}
        # Held-open decision futures, keyed by gate_id (spec §4.5 — a thread can hold several
        # gates at once). resolve_edit/resolve_command/resolve_mcp fire them; each raise
        # site pops its own entry and removes its own gate in its finally.
        self._pending_edit: dict[str, asyncio.Future[dict[str, object]]] = {}
        self._pending_command: dict[str, asyncio.Future[CommandDecision]] = {}
        # MCP: process-scoped connection manager (None unless CRUCIBLE_MCP_ENABLED —
        # constructed in select_chat_handler, connected in main.py's startup hook).
        self._mcp_manager = mcp_manager
        # PTY exec sessions: process-scoped SessionManager (None unless
        # CRUCIBLE_EXEC_SESSIONS_ENABLED — built in select_chat_handler; main.py
        # registers its startup reap + shutdown kill-all). Sessions are
        # thread-scoped and survive across turns.
        self._exec_sessions = exec_session_manager
        # One write log per thread for the process lifetime (spec §7.1) — only when
        # sub-agents are enabled; the parent's read watermarks persist across turns.
        self._write_logs: dict[str, WorkspaceWriteLog] = {}
        # The sub-agent runtime (spec §6.2): process-wide, built once when enabled.
        self._subagents: AgentSupervisor | None = (
            AgentSupervisor(
                subagent_max_concurrent(), on_status=self._on_agent_status,
                children_of=self._store.child_agent_ids, on_leftover=self._on_leftover)
            if is_subagents_enabled() else None)
        # Agent definitions (spec §9): files in front of the built-ins, re-read per dispatch
        # source so a new file takes effect next turn with no restart.
        self._agent_catalog_loader: AgentCatalogLoader | None = (
            AgentCatalogLoader(workspace_path) if is_subagents_enabled() else None)
        # Agent teams (spec v2 §7): the board service; None when sub-agents are off.
        self._teams: TeamService | None = (
            TeamService(thread_store.teams, Path(workspace_path), self._agent_info,
                        on_post=self._team_posted, on_activity=self._team_activity,
                        can_edit=self._member_can_edit)
            if is_subagents_enabled() else None)
        # One coordinator per live team (spec v2 §8.1). Teams never survive a restart, so
        # nothing is rebuilt at startup: the reap fails them.
        self._coordinators: dict[str, TeamCoordinator] = {}
        # A member's accepted awaiting_peer wait, from its activation to its report route.
        self._member_waits: dict[str, list[str]] = {}
        # The turn whose dispatch tree /live reports (spec §11.1) — registered for exactly
        # loop.run's lifetime, like _active_loops.
        self._live_turns: dict[str, str] = {}
        # thread_id → why its last turn stopped on provider access (see provider_access).
        self._provider_access: dict[str, dict[str, object]] = {}
        # (thread_id, waiter) -> the agents that waiter's wait_agents is blocked on. A
        # finished agent's report goes to the wait or to the dispatcher's inbox, never both
        # (spec §4.2). The thread is in the key: every thread's main agent is "main".
        self._waiting: dict[tuple[str, str], set[str]] = {}
        # The running main turn's dispatches, for the unwaited-dispatch redirect (§4.1).
        self._turn_dispatches: dict[str, TurnDispatches] = {}
        # The running main turn's inbox, per thread (spec §5.2 path 2): reports that
        # arrived mid-turn, appended one per iteration top.
        self._main_inbox: dict[str, list[InboxItem]] = {}
        # The main agent's current turn per thread: whether it has read untrusted content.
        self._main_taints: dict[str, TurnTaint] = {}
        # Per running main turn: how often it was held open for arriving reports.
        self._announced: dict[str, int] = {}
        # Notice turns (spec §5.3), per thread: which kind of main turn is running, the
        # batching timer, consecutive wake turns, Stop's suppression, the cap breadcrumb.
        self._turn_kinds: dict[str, str] = {}
        self._wake_timers: dict[str, asyncio.TimerHandle] = {}
        self._wake_turns: dict[str, int] = {}
        self._wakes_suppressed: set[str] = set()
        self._wake_cap_noted: set[str] = set()
        # Queued messages during a notice turn (Task 2B.5).
        self._accepting_queued: set[str] = set()
        self._notice_markers: dict[str, str] = {}
        self._queued: dict[str, dict[str, object]] = {}
        # The user's Plan Mode, as last sent; notice turns start in it (spec §5.4).
        self._plan_mode = False
        # gate_id → future for an in-flight mcp_tool gate; same lifecycle as
        # _pending_command.
        self._pending_mcp: dict[str, asyncio.Future[McpToolDecision]] = {}
        # Per-thread "Review each edit" toggle from the message that opened the mode
        # gate — read back in resolve_mode so the edit re-entry honors it (the
        # /mode-decision POST carries no step_review; smoke-found gap #4).
        self._step_review_by_thread: dict[str, bool | None] = {}
        # In-memory registry of the one detached turn per thread (mirrors the
        # orchestrator's _running_tasks). Earns its keep three ways: the in-flight
        # 409 guard (routes), the durable `turn_active` input signal (/live), and the
        # task handle stop_turn cancels. A backend restart clears it — the orphaned
        # turn is dead anyway (the transcript + pending_controller_gates survive in sqlite).
        self._active_turns: dict[str, asyncio.Task] = {}
        self._online_evaluator: OnlineEvaluator | None = None
        # The turns each request ran, so its episode is judged on its own agents and teams.
        self._request_turns: OrderedDict[str, set[str]] = OrderedDict()
        # The ControllerLoop currently running for a thread, so the mid-turn durable
        # writers (_write_breadcrumb, _edit_record_cb) can tell it a message just landed
        # in the transcript — see _mark_pills_boundary. Registered/released around
        # loop.run() in _run_loop; absent between turns, which makes the mark a no-op for
        # every out-of-turn breadcrumb (a restart-orphan crumb, ✗ Stopped, and the
        # mode/clarify decision crumbs, which precede a brand-new loop).
        self._active_loops: dict[str, ControllerLoop] = {}
        # Live preferences for the one in-flight turn per thread (chat-side sibling of
        # the orchestrator's _task_controls). Registered/released alongside
        # _active_loops; absent between turns, which is exactly how set_review_pref
        # tells "no turn running" (→ 409) from a live one.
        # The one "Review each edit" value for every thread, turn and background agent
        # (spec §5.4): the extension's checkbox is global, so the backend's is too.
        self._review_control = ChatTurnControl(auto_accept_edits=True)
        self._approval_owned = False
        self._approval_version = 0
        # gate id -> (thread, gate) for every pending edit gate, so a flip to auto-accept
        # can resolve them across threads.
        self._pending_edit_gates: dict[str, tuple[str, PendingGate]] = {}
        # Talking to a running turn (status questions, corrections): receipts plus the
        # turn a correction may steer, registered for exactly loop.run's lifetime.
        self._conversation = ConversationService(
            transport_source=self._conversation_transport,
            gates_pending=self._main_gate_kinds)
        # The voice front-man: decides at a pause, commits separately (spec §1).
        self._voice = VoiceAgent(self._conversation_transport,
                                 decide_rules=self._voice_decide_rules)
        self._voice_pending: OrderedDict[str, _VoiceDecisionEntry] = OrderedDict()
        # thread -> (reading, basis) of the last committed spoken task, until its message.
        self._voice_basis: dict[str, tuple[str, str]] = {}
        # God mode only: how the chats it sent work to stand, as the app last reported it.
        self._chats: list[ChatStatus] = []
        # thread -> hosts the user let a command reach there. Auto doesn't ask for them again in
        # that chat; "remember" keeps them for the workspace instead. Gone with the process.
        self._chat_hosts: dict[str, set[str]] = {}
        self._clock: Callable[[], float] = time.monotonic

    def _conversation_transport(self) -> tuple[object, str] | None:
        # Re-read per request: a provider hot-swap mutates the engine in place.
        transport = getattr(self._reasoning, "_transport", None)
        if transport is None:
            return None
        return transport, str(getattr(self._reasoning, "_model", "") or "")

    def _main_gate_kinds(self, thread_id: str) -> list[str]:
        thread = self._store.get_thread(thread_id)
        if thread is None:
            return []
        return [g.kind for g in thread.pending_controller_gates if g.is_main()]

    def active_turn_id(self, thread_id: str) -> str | None:
        """The turn a conversation message can address right now; None between turns."""
        return self._conversation.active_turn_id(thread_id)

    async def converse(self, thread_id: str, message_id: str, text: str, intent: str,
                       expected_turn_id: str) -> ConversationReceipt:
        # Read before the call: a client's retry is not the user speaking again.
        is_retry = self._conversation.received(thread_id, message_id)
        receipt = await self._conversation.converse(
            thread_id, message_id, text, intent, expected_turn_id)
        if not is_retry and receipt.kind == "steer" and receipt.status != "expired":
            self._reopen_screen()
        return receipt

    def driver_steer(self, thread_id: str, message_id: str, utterance: str, reading: str,
                     marked: bool, expected_turn_id: str) -> ConversationReceipt:
        """A correction the god mode driver routes to this chat's running turn: the user's
        words, with the driver's reading as advice (see chat/driven.py). Sync: the turn
        check and the enqueue have no await between them, as in voice_commit."""
        text = utterance + driver_request_block(reading, marked=marked)
        earlier = self._conversation.receipt(thread_id, message_id)
        if earlier is not None:
            # A retry of the same message returns its receipt; it is not delivered twice.
            if earlier.text != text:
                raise ConversationError(409, {
                    "code": "message_id_conflict",
                    "message": "This message_id was already used for a different message."})
            return earlier
        receipt = self._conversation.enqueue_correction(
            thread_id, message_id, text, expected_turn_id)
        self._driven.mark(thread_id)
        taint = self._main_taints.get(thread_id)
        if marked and taint is not None:
            # The reading may carry text from other conversations: for the rest of this
            # turn Auto asks before anything leaves the machine.
            taint.mark()
        return receipt

    def conversation_receipt(self, thread_id: str, message_id: str
                             ) -> ConversationReceipt | None:
        return self._conversation.receipt(thread_id, message_id)

    # --- voice front-man -------------------------------------------------------------
    def _prune_voice_decisions(self) -> None:
        cutoff = self._clock() - _VOICE_DECISION_TTL_SEC
        for key in [k for k, e in self._voice_pending.items() if e.created_at < cutoff]:
            del self._voice_pending[key]
        while len(self._voice_pending) > _VOICE_DECISION_LIMIT:
            self._voice_pending.popitem(last=False)

    async def voice_decide(self, thread_id: str, utterance: str, silence_ms: int,
                           final_call: bool, voice_model: str = "") -> dict[str, object]:
        """Side-effect free: the decision is only held until `voice_commit`."""
        thread = self._store.get_thread(thread_id)
        if thread is None:
            raise ConversationError(404, "Thread not found")
        turn_id = self._conversation.active_turn_id(thread_id)
        ctx = VoiceContext(
            utterance=utterance, silence_ms=silence_ms, final_call=final_call,
            history=(conversation_for_voice(thread.messages) if self.driver_requests is not None
                     else voice_history(thread.messages)),
            progress=self._conversation.active_snapshot(thread_id),
            project=Path(self._workspace_path).name, model_override=voice_model,
            screen=self._screen_for_voice(thread_id),
            chats=chats_for_voice(self._chats, datetime.now(UTC)))
        decision = await self._voice.decide(thread_id, ctx)
        decision_id = uuid4().hex
        self._voice_pending[decision_id] = _VoiceDecisionEntry(
            thread_id=thread_id, utterance=utterance, turn_id=turn_id,
            action=decision.action, say=decision.say, request=decision.request,
            created_at=self._clock(), basis=decision.basis)
        self._prune_voice_decisions()
        return {"decision_id": decision_id, "turn": decision.turn, "action": decision.action,
                "say": decision.say, "request": decision.request, "turn_id": turn_id}

    def voice_commit(self, thread_id: str, decision_id: str) -> dict[str, object]:
        """Carry out a held decision. Sync: the turn checks and the enqueue have no await
        between them."""
        self._prune_voice_decisions()
        entry = self._voice_pending.get(decision_id)
        if entry is None or entry.thread_id != thread_id:
            raise ConversationError(404, {"code": "decision_unknown"})
        del self._voice_pending[decision_id]
        logger.info("[voice] commit decision=%s action=%s turn_running=%s", decision_id,
                    entry.action, thread_id in self._active_turns)
        if entry.action == "listen":
            return {"action": "listen"}
        if entry.action == "steer":
            receipt = self._conversation.enqueue_correction(
                thread_id, decision_id,
                f"{entry.utterance}\n\n(Voice assistant's reading, advisory: {entry.request})"
                + (f"\nIt rests on this spoken exchange:\n{entry.basis}" if entry.basis else ""),
                entry.turn_id or "")
            self._reopen_screen()
            self._save_voice_exchange(thread_id, decision_id, entry.utterance, entry.say)
            return {"action": "steer", "receipt": receipt.view()}
        if entry.action == "start_task":
            if thread_id in self._active_turns:
                raise ConversationError(409, {
                    "code": "turn_active",
                    "active_turn_id": self._conversation.active_turn_id(thread_id)})
            # handle_message saves the spoken request as the turn's own user message. The
            # client carries only the reading back to /message; the basis stays here,
            # server-derived, and joins the goal when that reading arrives.
            self._voice_basis[thread_id] = (entry.request, entry.basis)
            return {"action": "start_task", "message": entry.utterance,
                    "voice_request": entry.request}
        self._save_voice_exchange(thread_id, decision_id, entry.utterance, entry.say)
        return {"action": entry.action}

    def _save_voice_exchange(self, thread_id: str, decision_id: str, heard: str, said: str) -> None:
        """What was heard and what was said, visible in the chat and kept across restarts.
        Marked as voice so no context reader treats it as a request or as permission."""
        marker = {"voice": "exchange", "voice_decision": decision_id}
        self._save_voice_message(thread_id, ChatMessage(role="user", content=heard,
                                                        metadata=dict(marker)))
        if said:
            self._save_voice_message(thread_id, ChatMessage(role="agent", content=said,
                                                            metadata=dict(marker)))

    def _save_voice_message(self, thread_id: str, message: ChatMessage) -> None:
        """Persist, then push on the thread's chat channel so a turn streaming there shows
        it now. The id lets every client add it once (a later reload carries it too)."""
        message = message.model_copy(update={"id": message.id or uuid4().hex})
        self._store.append_message(thread_id, message)
        self._broadcaster.broadcast(f"chat:{thread_id}", {
            "type": "chat_voice_message", "payload": {"message": message.model_dump(mode="json")}})

    async def voice_narrate(self, thread_id: str, heard: str, answer: str,
                            voice_model: str = "") -> str:
        if self._store.get_thread(thread_id) is None:
            raise ConversationError(404, "Thread not found")
        if answer and answer == self._driver_question.get(thread_id):
            # Said as it was asked: reworded, it could lose what makes it a question, and a yes
            # to it could then approve a card. It is in the conversation already.
            return answer
        spoken = await self._voice.narrate(thread_id, heard, answer, model_override=voice_model)
        # Saved as a spoken summary attached to the written answer it narrates: it often
        # ends with its own question, which a following "do it" must be able to resolve.
        thread = self._store.get_thread(thread_id)
        answer_id = next((m.id for m in reversed(thread.messages if thread else [])
                          if m.role == "agent" and m.type == "text" and m.content.strip()
                          and not m.metadata.get("breadcrumb") and not is_voice_message(m)
                          and not is_screen_message(m) and not is_chat_news(m)), None)
        self._save_voice_message(thread_id, ChatMessage(
            role="agent", content=spoken, metadata={"voice": "narration", "answer_id": answer_id}))
        return spoken

    def note_chats(self, chats: list[ChatStatus]) -> None:
        self._chats = chats

    async def tell_news(self, thread_id: str, news: ChatNewsBody) -> str:
        """What to say, unasked, about the chats god mode works through. It joins the
        conversation, so a question about it later is answered from there."""
        told = ""
        if news.results:
            try:
                told = await self._voice.tell(thread_id, NEWS_SYSTEM, {
                    "chats": [each.model_dump() for each in news.results]})
            except VoiceAgentUnavailable as exc:
                logger.warning("[driver] a finished chat is told without its result: %s", exc)
        if told:
            self._store.append_message(thread_id, news_message(told, holds_answer=True))
        plain = " ".join(part for part in ("" if told else news.plain, news.others) if part)
        if plain:
            self._store.append_message(thread_id, news_message(plain, holds_answer=False))
        return " ".join(part for part in (told, plain) if part)

    async def voice_vocabulary(self) -> list[str]:
        """Project words for Whisper; the snapshot parse runs off the event loop."""
        from agentd.chat.voice_vocabulary import project_vocabulary, snapshot_path_for

        workspace = Path(self._workspace_path)
        return await asyncio.to_thread(
            project_vocabulary, snapshot_path_for(workspace), workspace.name)

    def project_activity(self, requested_workspace: str) -> dict[str, object]:
        from agentd.chat.activity import activity_snapshot
        from agentd.exec_sessions.manager import SessionManager

        sessions = self._exec_sessions
        if sessions is not None and not isinstance(sessions, SessionManager):
            return {"supported": False, "reason": "unknown_session_manager"}
        legacy = getattr(self._orchestrator, "_running_tasks", None)
        return activity_snapshot(
            self._store, self._workspace_path, requested_workspace, self.context_process_id(),
            self._active_turns.keys(), sessions,
            task_mode=self._task_subsystem_enabled,
            legacy_work=(self._orchestrator is not None and (legacy is None or bool(legacy))),
        )

    def project_lifecycle(self, requested_workspace: str) -> dict[str, object]:
        from agentd.chat.lifecycle import lifecycle_snapshot
        from agentd.exec_sessions.manager import SessionManager
        sessions = self._exec_sessions
        if sessions is not None and not isinstance(sessions, SessionManager):
            return {"supported": False, "reason": "unknown_session_manager"}
        legacy = getattr(self._orchestrator, "_running_tasks", None)
        return lifecycle_snapshot(
            self._store, self._workspace_path, requested_workspace, self.context_process_id(),
            self._active_turns.keys(), sessions, task_mode=self._task_subsystem_enabled,
            legacy_work=(self._orchestrator is not None and (legacy is None or bool(legacy))),
        )

    def launch_turn(
        self, thread_id: str, coro, *, channel_id: str | None = None,
    ) -> asyncio.Task:
        """Detach a turn: create the task, register it, return the handle.

        create_task + the dict assignment have no `await` between them, so the
        in-flight guard (routes: `thread_id in _active_turns`) is race-safe in
        asyncio — same posture as the task routes' `_in_flight_*` guards."""
        task = asyncio.create_task(self._run_turn(thread_id, coro, channel_id))
        self._active_turns[thread_id] = task
        return task

    async def _run_turn(
        self, thread_id: str, coro, channel_id: str | None = None,
    ) -> None:
        """Run a turn coroutine and unconditionally clear its registry entry.

        The `finally` fires on normal completion, on error, AND on cancellation
        (stop_turn) — the single owner releasing its own slot so the thread never
        stays falsely `turn_active`. An unexpected exception is swallowed + logged
        and a failsafe chat_done is broadcast so the detached relay never hangs
        (a crashed turn that emitted no chat_done)."""
        try:
            await coro
        except asyncio.CancelledError:
            raise  # stop_turn / shutdown — re-raise so the task is marked cancelled
        except Exception:
            logger.exception("[controller] turn failed (thread=%s)", thread_id)
            # The loop records its own endings; this is a turn that died outside it.
            self._record_last_turn(thread_id, "failed", datetime.now(UTC))
            if channel_id is not None:
                self._broadcaster.broadcast(
                    channel_id, {"type": "chat_done", "payload": {}})
        finally:
            self._active_turns.pop(thread_id, None)
            self._end_turn(thread_id)

    def _write_log_for(self, thread_id: str) -> WorkspaceWriteLog | None:
        """The thread's write log, created on first use; None when sub-agents are off
        (no guard, no read tracking — the parent behaves exactly as before P5)."""
        if not is_subagents_enabled():
            return None
        return self._write_logs.setdefault(thread_id, WorkspaceWriteLog())

    def _build_registry(
        self,
        command_approval_callback: object | None = None,
        todo_ledger: TodoLedger | None = None,
        todo_persist_cb: Callable[[str | None], Awaitable[None]] | None = None,
        active_skills: dict[str, str] | None = None,
        active_skill_persist_cb: Callable[[str | None], Awaitable[None]] | None = None,
        mcp_approval_cb: object | None = None,
        exec_session_source: object | None = None,
        thread_id: str = "",
        read_observer: Callable[[str], None] | None = None,
        extra_sources: list[object] | None = None,
        escalation_approval_cb: object | None = None,
        taint: TurnTaint | None = None,
    ) -> AggregatingToolRegistry:
        if self.driver_requests is not None:
            # Driver mode: exactly the chat tools, whatever other features are switched on.
            return AggregatingToolRegistry([DriverToolSource(
                self.driver_requests,
                utterance=partial(self._driver_users_words, thread_id),
                earlier_words=partial(self._driver_earlier_words, thread_id),
                findings=partial(self._driver_findings, thread_id),
                turn_kind=lambda: self._turn_kinds.get(thread_id, "user"),
                history_read_content=partial(self._driver_has_read_content, thread_id),
                screen=self.screen_tasks, thread_id=thread_id)])
        sources: list[object] = [BuiltinToolSource(
            shadow_root=Path(self._workspace_path),
            real_workspace_path=Path(self._workspace_path),
            semantic_index=getattr(self._retrieval, "_semantic_index", None),
            retrieval_client=self._retrieval,
            command_approval_callback=command_approval_callback,
            read_observer=read_observer,
            sandbox_runtime=self._sandbox,
            escalation_approval_callback=escalation_approval_cb,
        )]
        from agentd.web.config import is_web_search_enabled
        from agentd.web.exa import ExaSearchClient
        from agentd.web.tool_source import WebSearchToolSource

        if is_web_search_enabled() and thread_id:
            sources.append(WebSearchToolSource(
                ExaSearchClient(),
                partial(self._mcp_approval_cb, thread_id, f"chat:{thread_id}", native_web=True),
                enabled=is_web_search_enabled))
        from agentd.web.config import is_web_fetch_enabled
        from agentd.web.fetch import WebFetchClient
        from agentd.web.fetch_source import WebFetchToolSource

        if is_web_fetch_enabled() and thread_id:
            sources.append(WebFetchToolSource(
                WebFetchClient(),
                partial(self._mcp_approval_cb, thread_id, f"chat:{thread_id}", native_fetch=True),
                enabled=is_web_fetch_enabled))
        if todo_ledger is not None:
            sources.append(TodoToolSource(todo_ledger, on_mutate=todo_persist_cb))
        if is_chat_history_tools_enabled() and thread_id:
            from agentd.chat_history.tool_source import ChatHistoryToolSource

            # Main agent only: sub-agents and team members build their own sources.
            sources.append(ChatHistoryToolSource(
                self._store, self._workspace_path, thread_id,
                active_turns=lambda: self._active_turns.keys(),
                anchor=self._memory_harness.anchor_markdown,
                progress=self._conversation.active_snapshot))
        # run_id = thread_id tags explicit remembers so a rewind can retire them.
        mts = self._memory_harness.memory_tool_source(  # None unless enabled
            thread_id, taint=taint)
        if mts is not None:
            sources.append(mts)
        if is_skills_enabled() and active_skills is not None:
            sources.append(SkillToolSource(
                SkillCatalogLoader(self._workspace_path), active_skills,
                on_activate=active_skill_persist_cb))
        if self._mcp_manager is not None and mcp_approval_cb is not None:
            from agentd.mcp.tool_source import McpToolSource

            sources.append(McpToolSource(self._mcp_manager, mcp_approval_cb))
        if exec_session_source is not None:
            sources.append(exec_session_source)
        sources.extend(extra_sources or [])
        return AggregatingToolRegistry(sources)

    async def _persist_todos(self, thread_id: str, raw: str | None) -> None:
        """Persist the in-flight ledger the moment write_todos mutates it, so GET /live
        renders the checklist WHILE the EDIT turn is still running. The DB column is /live's
        source of truth; without this mid-turn write the card never appears for a single
        continuous EDIT turn (the end-of-turn persistence in _run_loop is too late, and a
        terminal submit_changes clears the row anyway)."""
        self._store.set_controller_todos(thread_id, raw or None)

    async def _persist_active_skill(self, thread_id: str, raw: str | None) -> None:
        """Persist the thread's active skill the moment read_skill activates it — mirrors
        _persist_todos. Deliberately no clearing counterpart called from _run_loop's
        terminal handling (see ChatThread.controller_active_skill docstring): the next
        read_skill's replacement is the only eviction path."""
        self._store.set_controller_active_skill(thread_id, raw)

    def _seed_for(self, thread_id: str) -> list[dict[str, object]]:
        """The thread's prior controller turn history to replay as seed_history.

        In-memory cache first; on a miss (e.g. a backend restart cleared it) rehydrate
        from the durable store and re-cache — so the conversation the transcript still
        shows is not lost from the model's context (mirrors the planner replaying
        TaskRecord.planning_conversation_history on a feedback round)."""
        cached = self._histories.get(thread_id)
        if cached is not None:
            return cached
        thread = self._store.get_thread(thread_id)
        history = (thread.controller_conversation_history if thread else None) or []
        from agentd.chat.batch_history import interrupted_history
        recovered = interrupted_history(history)
        if recovered != history:
            self._store.set_controller_history(thread_id, recovered)
            history = recovered
        self._histories[thread_id] = history
        return history

    def _image_refs(self, attachments: list[dict[str, object]] | None) -> list[dict[str, object]]:
        if not attachments:
            return []
        if all(isinstance(ref, dict) and "asset_id" in ref and "data_url" not in ref
               for ref in attachments):
            from copy import deepcopy
            return deepcopy(attachments)
        from agentd.images import ImageAssetStore
        return ImageAssetStore(Path(self._workspace_path)).import_uploads(attachments)

    def _message_image_refs(
        self, thread_id: str, message_id: str | None,
    ) -> list[dict[str, object]]:
        thread = self._store.get_thread(thread_id)
        if thread is None:
            return []
        for message in thread.messages:
            if message.id == message_id:
                refs = message.metadata.get("image_attachments", [])
                return self._image_refs(refs) if isinstance(refs, list) else []
        return []

    @profile_workspace_turn
    @profile_async("controller.handle_message")
    async def handle_message(
        self, thread_id: str, message: str, channel_id: str, step_review: bool | None = None,
        forced_skills: list[str] | None = None,
        mentioned_files: list[dict[str, str]] | None = None,
        image_attachments: list[dict[str, object]] | None = None,
        plan_mode: bool | None = None,
        message_id: str | None = None,
        _claimed_feedback: PendingGate | None = None,
        voice_request: str | None = None,
        driver_reading: str | None = None,
        driver_marked: bool = False,
    ) -> None:
        """`driver_reading` marks a request the god mode driver routed here: `message` is
        still the user's own words, and the reading only advises (see chat/driven.py)."""
        self._reopen_screen()
        thread = self._store.get_thread(thread_id)
        if thread is None:
            raise ValueError(f"Thread {thread_id!r} not found")
        image_attachments = self._image_refs(image_attachments)
        self._user_spoke(thread_id, plan_mode, preserve_gates=_claimed_feedback is not None)
        if step_review is not None and not self._approval_owned:
            # Sets the value for future edits; never resolves gates (spec §5.4) — a
            # message in one thread must not accept edits waiting in another.
            self._set_legacy_review(not step_review)
        # Auto-name the thread from its first user message (mirrors ChatAgent).
        if not any(m.role == "user" and not is_voice_message(m) for m in thread.messages):
            title = (title_from_reading(driver_reading) if driver_reading
                     else message.strip().replace("\n", " ")[:50])
            self._store.update_title(thread_id, title)
            self._broadcaster.broadcast(channel_id, {
                "type": "thread_title_updated",
                "payload": {"thread_id": thread_id, "title": title},
            })
        mentioned_paths = [f["path"] for f in mentioned_files or [] if f.get("path")]
        # The client may supply the id: the webview echoes the user's message
        # optimistically, before this call persists it, so letting it choose the id keeps
        # the echoed bubble and the stored message in agreement — otherwise the echo has
        # no rewind anchor and the affordance is missing on the message you just sent
        # until the thread is reloaded. None (any other client) still gets a fresh uuid.
        anchor_message_id = self._store.append_message(thread_id, ChatMessage(
            role="user", content=message, id=message_id,
            metadata={**({"mentioned_files": mentioned_paths} if mentioned_paths else {}),
                      **({"image_attachments": image_attachments} if image_attachments else {}),
                      **({"voice": True} if voice_request else {}),
                      **({"driver": True} if driver_reading else {})}))
        # Driven from here until the user writes in this chat themself.
        if driver_reading:
            self._driven.mark(thread_id)
        else:
            self._driven.release(thread_id)
        turn_message = _with_mentioned_files(message, mentioned_files)
        if driver_reading:
            turn_message += driver_request_block(driver_reading, marked=driver_marked)
        if voice_request:
            reading, basis = self._voice_basis.pop(thread_id, ("", ""))
            # God mode's driver gets the exchange itself, with all that was said (below).
            is_quoted = reading == voice_request and self.driver_requests is None
            turn_message += voice_request_block(voice_request, basis if is_quoted else "")
        if self.driver_requests is not None:
            turn_message += since_last_request(thread.messages)
        await self._run_user_turn(
            thread, thread_id, anchor_message_id, turn_message,
            channel_id, step_review=step_review, plan_mode=plan_mode,
            forced_skills=forced_skills, image_attachments=image_attachments)

    def _user_spoke(
        self, thread_id: str, plan_mode: bool | None, *, preserve_gates: bool = False,
    ) -> None:
        """A user message takes any batch of wake notices and resets the wake loop
        (spec §5.3), and supersedes only the MAIN agent's cards (spec §3.8): a late decision
        on a superseded card hits `gate is None` and no-ops. A sub-agent's or a team's gate
        belongs to work that keeps running, so it stays."""
        self._cancel_wake_timer(thread_id)
        self._wake_turns.pop(thread_id, None)
        if self._auto_judge is not None:
            # A suspended Auto judge gets one fresh try, and a fresh budget, per message.
            self._auto_judge.breaker.reset_thread(thread_id)
        self._auto_ask_streak.pop(thread_id, None)
        self._wakes_suppressed.discard(thread_id)
        self._wake_cap_noted.discard(thread_id)
        self._turn_kinds[thread_id] = "user"
        if plan_mode is not None:
            self._plan_mode = plan_mode
        if not preserve_gates:
            self._store.clear_main_gates(thread_id)
        for coordinator in self._coordinators.values():
            if coordinator.thread_id == thread_id:
                coordinator.user_spoke()

    @profile_async("controller.user_turn")
    async def _run_user_turn(
        self, thread: ChatThread, thread_id: str, anchor_message_id: str | None,
        turn_message: str, channel_id: str, *, step_review: bool | None,
        plan_mode: bool | None, forced_skills: list[str] | None,
        image_attachments: list[dict[str, object]] | None = None,
    ) -> None:
        """The turn a persisted user message starts (handle_message, handle_queued_message).
        `thread` is the pre-turn state a rewind to this message restores."""
        # One id for this turn's in-flight pills message AND its rewind checkpoint.
        turn_id = uuid4().hex
        image_attachments = self._message_image_refs(thread_id, anchor_message_id)
        image_supported = True
        if image_attachments:
            from agentd.providers.image_capabilities import resolve_image_capability
            capability = await resolve_image_capability(
                getattr(self._reasoning, "_transport", None),
                getattr(self._reasoning, "_model", ""))
            image_supported = capability.supported
        if image_attachments and not image_supported:
            fallback = (
                "The selected model cannot process images; choose a vision-capable model "
                "or remove the image."
            )
            self._store.append_message(thread_id, ChatMessage(
                role="agent", content=fallback,
            ))
            self._broadcaster.broadcast(channel_id, {
                "type": "chat_done", "payload": {"error": fallback},
            })
            self._record_last_turn(thread_id, "failed", datetime.now(UTC))
            return
        if self._rewind is not None and anchor_message_id is not None:
            self._rewind.open_checkpoint(
                thread_id, anchor_message_id, turn_id, thread=thread,
                memory_anchor_md=self._memory_harness.anchor_markdown(thread_id))
        # A new turn invalidates any prior in-flight pills marker (a stopped/orphaned
        # earlier turn). Drop it so this turn's switch-back dedup is scoped to its own
        # message (finding 5); the orphan's pills stay as a normal message.
        self._store.clear_inflight_markers(thread_id)
        # Remember this turn's review toggle so a propose_mode → "implement" re-entry
        # (resolved via /mode-decision, which carries no step_review) honors it.
        self._step_review_by_thread[thread_id] = step_review
        seed = self._seed_for(thread_id)
        # Always a list, even on a thread's first turn (spec §5.2): the fold needs a user
        # message in persisted history, and a first message was never in it before.
        seed_history = [*seed, {"role": "user",
                                "content": self._fold_notices(thread_id, turn_id, turn_message),
                                **({"image_refs": image_attachments,
                                    "source_id": anchor_message_id} if image_attachments else {})}]
        # A plain message always starts fresh, in the phase the sticky Plan Mode toggle
        # selects (NEW-I6 — this MUST be the plan_mode computation, never a stray None).
        resume_phase = "PLAN" if plan_mode else "ACTIVE"
        outcome = await self._run_loop(
            thread_id, channel_id, turn_message, seed_history=seed_history,
            step_review=step_review, phase=resume_phase, turn_id=turn_id,
            # A plain message is ALWAYS a fresh entry, never a resume (see resolve_clarify):
            # passing (resume_phase == "ACTIVE") would suppress the C1b entry hint on every
            # follow-up turn in a thread.
            edit_is_resume=False, forced_skills=forced_skills,
            image_attachments=image_attachments)
        await self._finish(thread_id, channel_id, outcome, step_review, turn_id=turn_id)

    def accepts_queued(self, thread_id: str) -> bool:
        return (thread_id in self._active_turns and thread_id in self._accepting_queued
                and self._turn_kinds.get(thread_id) == "notice")

    def queue_message(
        self, thread_id: str, message: str, *, message_id: str | None,
        step_review: bool | None, plan_mode: bool | None,
        mentioned_files: list[dict[str, str]] | None, forced_skills: list[str] | None,
        image_attachments: list[dict[str, object]] | None = None,
    ) -> str:
        """Spec §5.3: persisted now, no checkpoint yet; delivered at the notice turn's next
        iteration top, or answered by its own turn when the notice turn ends first."""
        image_attachments = self._image_refs(image_attachments)
        turn_message = _with_mentioned_files(message, mentioned_files)
        paths = [f["path"] for f in mentioned_files or [] if f.get("path")]
        stored_id = self._store.append_message(thread_id, ChatMessage(
            role="user", content=message, id=message_id,
            metadata={**({"mentioned_files": paths} if paths else {}),
                      **({"image_attachments": image_attachments} if image_attachments else {})}))
        assert stored_id is not None
        self._wake_turns.pop(thread_id, None)
        self._wakes_suppressed.discard(thread_id)
        self._wake_cap_noted.discard(thread_id)
        for coordinator in self._coordinators.values():
            if coordinator.thread_id == thread_id:
                coordinator.user_spoke()
        if plan_mode is not None:
            self._plan_mode = plan_mode
        if step_review is not None and not self._approval_owned:
            self._set_legacy_review(not step_review)
        self._queued[stored_id] = {"turn_message": turn_message, "step_review": step_review,
                                   "forced_skills": forced_skills}
        self._main_inbox.setdefault(thread_id, []).append(InboxItem(
            kind="user", text=turn_message, wakes=False, source_id=stored_id))
        return stored_id

    async def handle_queued_message(self, thread_id: str, message_id: str) -> None:
        options = self._queued.pop(message_id, {})
        if self._store.get_thread(thread_id) is None:
            return
        self._user_spoke(thread_id, None)
        self._driven.release(thread_id)  # the user's own message takes the chat back
        # After everything the notice turn wrote: the checkpoint snapshot, the files and the
        # transcript position then agree (spec §5.3).
        self._store.move_message_to_end(thread_id, message_id)
        thread = self._store.get_thread(thread_id)
        assert thread is not None
        step_review = options.get("step_review")
        forced = options.get("forced_skills")
        await self._run_user_turn(
            thread, thread_id, message_id, str(options.get("turn_message",
                next((m.content for m in thread.messages if m.id == message_id), ""))),
            f"chat:{thread_id}",
            step_review=step_review if isinstance(step_review, bool) else None,
            plan_mode=self._plan_mode,
            forced_skills=list(forced) if isinstance(forced, list) else None,
            image_attachments=self._message_image_refs(thread_id, message_id))

    def episode_settled(self, thread_id: str, request_id: str | None = None) -> bool:
        """Whether a request's episode (default: the newest) has ended: no turn running or
        about to run, and no agent or team started by the request's turns still working
        (observability spec §6.3). With the request's turns unknown (a restart), every agent
        and team of the thread counts."""
        if thread_id in self._active_turns or thread_id in self._wake_timers:
            return False
        if any(n.delivery == "wake" for n in self._store.unclaimed_notices(thread_id)):
            return False
        request = request_id or self.latest_user_message_id(thread_id)
        turns = self._request_turns.get(request) if request is not None else None
        agents = self._store.list_agents(thread_id)
        if turns is not None:
            agents = [a for a in agents if a.turn_id in turns]
        if any(a.status in LIVE_STATUSES for a in agents):
            return False
        teams = self._store.teams.list_teams(thread_id)
        if turns is not None:
            started = set(self._store.teams.teams_for_turns(thread_id, sorted(turns)))
            teams = [t for t in teams if t.team_id in started]
        return not any(t.phase in LIVE_TEAM_PHASES for t in teams)

    def latest_user_message_id(self, thread_id: str) -> str | None:
        """The id of the thread's newest user message: the request a turn belongs to, so
        notice turns and continuations share their request's id (observability spec §6.1)."""
        thread = self._store.get_thread(thread_id)
        if thread is None:
            return None
        for message in reversed(thread.messages):
            if message.role == "user" and not is_voice_message(message):
                return message.id
        return None

    @profile_workspace_turn
    @profile_async("controller.setup_and_loop")
    async def _run_loop(
        self, thread_id: str, channel_id: str, goal: str, *,
        seed_history: list[dict[str, object]] | None, step_review: bool | None,
        phase: str | None = None, turn_id: str | None = None,
        edit_is_resume: bool = False, forced_skills: list[str] | None = None,
        notice_turn: bool = False,
        image_attachments: list[dict[str, object]] | None = None,
        continuation: bool = False,
    ) -> ControllerOutcome:
        """One turn, traced: the span wraps the whole turn, including its stop and failure
        exits (observability spec §6.1)."""
        turn_kind: TurnKind = (
            "notice" if notice_turn else "continuation" if continuation else "user")
        request_id = self.latest_user_message_id(thread_id)
        if request_id is not None and turn_id:
            self._request_turns.setdefault(request_id, set()).add(turn_id)
            self._request_turns.move_to_end(request_id)
            while len(self._request_turns) > _REQUEST_TURNS_LIMIT:
                self._request_turns.popitem(last=False)
        with turn_span(thread_id=thread_id, turn_id=turn_id or "", request_id=request_id,
                       turn_kind=turn_kind, goal=goal) as traced:
            info = _TurnInfo(
                started_at=datetime.now(UTC).isoformat(), turn_kind=turn_kind,
                request_id=request_id,
                trace_id=traced.ids[0] if traced is not None else None,
                span_id=traced.ids[1] if traced is not None else None)
            started = datetime.fromisoformat(info.started_at)
            if turn_id and thread_id in self._driven:
                self._driven_turns.add(turn_id)
            self._record_last_turn(thread_id, "running", started, turn_kind)
            try:
                outcome = await self._run_loop_body(
                    thread_id, channel_id, goal, seed_history=seed_history,
                    step_review=step_review, phase=phase, turn_id=turn_id,
                    edit_is_resume=edit_is_resume, forced_skills=forced_skills,
                    notice_turn=notice_turn, image_attachments=image_attachments,
                    turn_info=info)
            except asyncio.CancelledError:
                # Sync write before the re-raise, so the stop is on record.
                self._record_last_turn(thread_id, "stopped", started, turn_kind)
                raise
            if outcome.system_notice or outcome.turn_failed:
                self._record_last_turn(
                    thread_id,
                    "provider_stopped" if thread_id in self._provider_access else "failed",
                    started, turn_kind)
            elif outcome.kind in ("answer", "submit_changes"):
                self._record_last_turn(thread_id, "completed", started, turn_kind)
            else:
                # Ended by asking (clarify, propose_mode): the card is the chat's state.
                self._store.clear_last_turn(thread_id)
            if traced is not None:
                traced.set_outcome(outcome.kind, outcome.text or "",
                                   failed=outcome.system_notice)
            return outcome

    def _record_last_turn(self, thread_id: str, outcome: TurnOutcome | Literal["running"],
                          started_at: datetime, turn_kind: TurnKind | None = None) -> None:
        """How this chat's latest turn ended, for other chats and the driver to report.
        Best-effort: a status record never fails the turn it describes."""
        try:
            self._store.set_last_turn(thread_id, LastTurn(
                outcome=outcome, started_at=started_at, ended_at=datetime.now(UTC),
                turn_kind=turn_kind))
        except Exception:
            logger.warning("[controller] could not record the last turn (thread=%s)",
                           thread_id, exc_info=True)

    async def _run_loop_body(
        self, thread_id: str, channel_id: str, goal: str, *,
        seed_history: list[dict[str, object]] | None, step_review: bool | None,
        phase: str | None = None, turn_id: str | None = None,
        edit_is_resume: bool = False, forced_skills: list[str] | None = None,
        notice_turn: bool = False,
        image_attachments: list[dict[str, object]] | None = None,
        turn_info: _TurnInfo | None = None,
    ) -> ControllerOutcome:
        if any(entry.get("image_refs") for entry in seed_history or []):
            from agentd.providers.image_capabilities import resolve_image_capability
            capability = await resolve_image_capability(
                getattr(self._reasoning, "_transport", None),
                getattr(self._reasoning, "_model", ""))
            if not capability.supported:
                return ControllerOutcome(
                    "answer", history=seed_history, turn_failed=True,
                    text=("The selected model cannot process images in this conversation; "
                          "choose a supported vision model or rewind before the image. "
                          + capability.reason))
        # Three callers feed `phase` with different intents: handle_message (the
        # plan_mode-derived starting phase — Task 7), resolve_mode's "implement"
        # dispatch (always "ACTIVE"), resolve_clarify ("PLAN"/"ACTIVE"/None
        # defensively). Anything not one of the two legal values falls back to the
        # default, "ACTIVE".
        sm = ControllerPhaseSM(
            start="DRIVER" if self.driver_requests is not None
            else phase if phase in ("PLAN", "ACTIVE") else "ACTIVE")
        # Request-scoped todo ledger: rehydrate so it survives the PLAN->ACTIVE (mode
        # gate) and clarify-resume loop boundaries within one request.
        ledger = TodoLedger.from_json(self._store.get_controller_todos(thread_id))
        # ACTIVE is now the default phase for every plain turn — the session (which
        # needs the orchestrator's workspace_manager/patch_engine) must be buildable
        # from ANY phase, not just a mode-gated entry. Build a closure unconditionally
        # (free) and let ControllerLoop construct the real session lazily, on the
        # first actual `edit` dispatch (C1) — a pure Q&A/PLAN turn never pays for it.
        write_log = self._write_log_for(thread_id)
        edit_session_factory = (
            (lambda: TurnEditSession(
                turn_id=thread_id, real_path=Path(self._workspace_path),
                workspace_manager=self._orchestrator._workspace_manager,
                patch_engine=self._orchestrator._patch_engine,
                checkpoint_cb=(
                    partial(self._rewind.capture, thread_id)
                    if self._rewind is not None else None),
                write_guard=(
                    WriteGuard(write_log, MAIN_AGENT_ID, "main", "main")
                    if write_log is not None else None),
                protection=MainProtection(
                    team_rule=partial(self._main_team_rule, thread_id))))
            if self._orchestrator is not None else None)
        # run_command (ACTIVE-only; PLAN rejects it) is gated through the controller's
        # command callback — closes over this turn's thread/channel like edit_cb.
        command_cb = partial(self._command_approval_cb, thread_id, channel_id)
        escalation_cb = partial(self._escalation_approval_cb, thread_id, channel_id)
        # MCP tool calls gate through the same thread-gate machinery (kind="mcp_tool").
        mcp_cb = partial(self._mcp_approval_cb, thread_id, channel_id)
        # Persist the ledger mid-turn on every write_todos so /live renders it during the turn.
        todo_persist_cb = partial(self._persist_todos, thread_id)
        # PTY exec sessions (thread-scoped; start gated through the SAME command
        # approval gate as run_command). Available in PLAN and ACTIVE by design.
        exec_source = None
        if self._exec_sessions is not None:
            from agentd.exec_sessions.manager import SessionManager
            from agentd.exec_sessions.tool_source import ExecSessionToolSource

            assert isinstance(self._exec_sessions, SessionManager)
            exec_source = ExecSessionToolSource(
                self._exec_sessions, thread_id, command_cb,
                stdin_approval_callback=partial(self._stdin_approval_cb, thread_id, channel_id),
                sandbox_runtime=self._sandbox,
                escalation_approval_callback=escalation_cb)
        # Shared active-skills map: SkillToolSource (in the registry) writes activated bodies
        # here, the loop re-injects them into the dynamic tail each iteration. Rehydrated
        # from the thread's persisted single active skill (survives every turn boundary —
        # see ChatThread.controller_active_skill) so a multi-round flow like brainstorming's
        # "ask one question at a time" doesn't re-pay read_skill on every clarify round-trip.
        # A /skill forced-load then overrides it so the body is active from iteration 1.
        active_skills: dict[str, str] = {}
        stored_skill_raw = self._store.get_controller_active_skill(thread_id)
        # The driver follows no skill and no project notes: it is not a coding agent, and
        # either would be instructions from a folder that is nobody's project.
        skills_on = is_skills_enabled() and self.driver_requests is None
        if skills_on and stored_skill_raw:
            stored_skill = json.loads(stored_skill_raw)
            active_skills[stored_skill["name"]] = stored_skill["body"]
        if skills_on and forced_skills:
            self._seed_forced_skills(forced_skills, active_skills)
        active_skill_persist_cb = partial(self._persist_active_skill, thread_id)
        # Same loader class the forced_skills seeding above already uses (own instance —
        # SkillCatalogLoader's mtime cache is per-instance and cheap to build). Lets
        # ControllerLoop force-load a skill a just-saved plan doc's own text names as
        # REQUIRED, without the model having to notice and call read_skill itself
        # (see ControllerLoop._maybe_force_required_subskill).
        skill_catalog_loader = (
            SkillCatalogLoader(self._workspace_path) if skills_on else None)
        # The parent's dispatch_agents (spec §6.1) — only when sub-agents are enabled.
        dispatch_sources: list[object] = (
            [self._dispatch_source(thread_id, turn_id, None)]
            if self._subagents is not None and turn_id else [])
        if dispatch_sources and turn_id and is_teams_enabled() and self._teams is not None:
            dispatch_sources.append(self._main_team_source(
                thread_id, turn_id, can_execute=lambda: sm.phase == "ACTIVE"))
        # On-demand MCP loading (pilot, main agent only): MCP schemas leave the catalog and
        # the model loads a server's tools with load_capabilities when it needs them.
        capabilities = None
        if is_capability_loading_enabled() and self._mcp_manager is not None:
            from agentd.capabilities.tool_source import CapabilitySession, CapabilityToolSource
            from agentd.chat.controller_prompts import mcp_bundle_guidance

            capabilities = CapabilitySession(
                guidance=mcp_bundle_guidance(RenderContext.main()),
                summaries={f"mcp.{server}": text for server, text
                           in self._mcp_manager.server_instructions().items()},
                window_tokens=lambda: self._memory_harness.image_context_window)
            dispatch_sources.append(CapabilityToolSource(capabilities))
        taint = TurnTaint()  # one per turn: has it read untrusted output yet?
        self._main_taints[thread_id] = taint
        loop = ControllerLoop(
            self._reasoning,
            self._build_registry(command_cb, ledger, todo_persist_cb,
                                  taint=taint,
                                  active_skills=active_skills,
                                  active_skill_persist_cb=active_skill_persist_cb,
                                  thread_id=thread_id,
                                  escalation_approval_cb=escalation_cb,
                                  mcp_approval_cb=mcp_cb,
                                  exec_session_source=exec_source,
                                  read_observer=(
                                      write_log.read_observer(
                                          Path(self._workspace_path), MAIN_AGENT_ID)
                                      if write_log is not None else None),
                                  extra_sources=dispatch_sources), self._broadcaster,
            channel_id=channel_id, phase_sm=sm, edit_session_factory=edit_session_factory,
            todo_ledger=ledger, taint=taint,
            context_observer_factory=lambda: self._context_usage.observer(thread_id, turn_id),
            context_invalidate=lambda: self._context_usage.invalidate(thread_id),
            task_subsystem_enabled=self._task_subsystem_enabled,
            memory_harness=self._memory_harness, active_skills=active_skills,
            skill_catalog_loader=skill_catalog_loader,
            active_skill_persist_cb=active_skill_persist_cb,
            progress_note_cb=partial(self._progress_note_cb, thread_id),
            # Store half of the pills-segment boundary: freeze the in-flight pills message
            # in place so the next tool result appends a fresh one after whatever durable
            # message landed in between (the loop owns WHEN — see mark_pills_boundary).
            pills_seal_cb=(
                partial(self._store.seal_inflight_pills, thread_id, turn_id)
                if turn_id else None),
            capabilities=capabilities)
        plan_context: dict[str, object] = {
            "goal": goal, "workspace_path": self._workspace_path,
            # run_id keys the per-thread compaction segments + anchored summary.
            "run_id": thread_id}
        notes = self._untrusted_project_notes() if self.driver_requests is None else None
        if notes is not None:
            plan_context["untrusted_project_notes"] = notes
        if getattr(self._memory_harness, "recall_v2", False):
            self._memory_harness.bind_memory_state(self._store)
            thread = self._store.get_thread(thread_id)
            plan_context["memory_v2"] = True
            plan_context["memory_recap"] = thread.recap if thread else ""
            plan_context["memory_turn_key"] = turn_id or channel_id
            plan_context["memory_budget_key"] = (
                self._store.turn_message_id(thread_id, turn_id or "")
                or next((message.id for message in reversed(thread.messages if thread else [])
                         if message.role == "user" and message.id
                         and not is_voice_message(message)), None)
                or turn_id or channel_id
            )
            from agentd.memory.recall_context import previous_closing

            plan_context["memory_closing"] = previous_closing(
                {"role": message.role, "type": message.type, "content": message.content,
                 "metadata": message.metadata}
                for message in reversed(thread.messages if thread else [])
            )
        # A clarify-resume continues an in-flight EDIT feature — NOT a fresh entry — so the
        # loop must NOT show the "first action, decide your approach" entry hint. The per-turn
        # _edit_applied flag resets on the new loop, and a cohesive (no-list) edit leaves the
        # ledger empty, so without this signal the entry hint would wrongly re-appear mid-feature.
        # (A history scan can't tell this feature's prior edit from an earlier feature's — this
        # explicit flag can.) resolve_mode("implement") is a fresh entry → default False.
        plan_context["edit_is_resume"] = edit_is_resume
        # A turn started by notices (agent reports, team milestones), not by the user: the
        # entry hint ("nothing is started yet, decide the approach") read as an order to
        # start the work again; the notice hint says what woke it instead.
        plan_context["notice_turn"] = notice_turn
        if turn_starts_tainted(plan_context):
            taint.mark()
        if history_carries_untrusted(seed_history):
            taint.mark_history()
        # Debug-artifact keys (KV-safe: build_controller_step_payload ignores them) so
        # create_controller_step can dump the exact per-iteration LLM bytes under
        # chat/<thread_id>/<turn_id>/ (controller analog of the task path's plan-turn-NN).
        if turn_id:
            plan_context["artifact_thread_id"] = thread_id
            plan_context["artifact_turn_id"] = turn_id
            # Baseline so per-iteration artifact numbering is 0-based WITHIN this turn
            # (history includes the replayed seed_history from prior turns).
            plan_context["artifact_seed_len"] = len(seed_history or [])
        capacity, capacity_source, capacity_model = self._context_usage.capacity()
        plan_context["context_capacity"] = capacity
        plan_context["capacity_source"] = capacity_source
        plan_context["capacity_model"] = capacity_model
        # "Review each edit" on → hold each patch for a decision; off → instant promote.
        # LIVE for the whole turn: the composer checkbox posts /review-pref, which mutates
        # this control, and the loop re-reads it before every edit. The message's
        # step_review is only the STARTING value.
        # Always wired, even when the turn starts in auto-accept — otherwise a mid-turn
        # flip TO review would have no gate to call and would silently keep promoting.
        edit_cb = partial(self._edit_decision_cb, thread_id, channel_id)
        # Single durable-record writer for every edit resolution (both modes): persists
        # an inert diff_card, + a breadcrumb (gated) or a live render (auto-accepted).
        # Whether an edit was gated is decided per edit BY THE LOOP (trailing arg), not
        # frozen here — mid-turn flips make it vary within one turn.
        record_cb = partial(self._edit_record_cb, thread_id, channel_id)
        # Incremental durable pill persistence (finding 5): upsert the in-flight pills
        # message per tool result so a switch/reopen mid-turn reconstructs them.
        pills_cb = partial(self._persist_inflight_pills, thread_id, turn_id) \
            if turn_id else None
        max_iters = int(os.environ.get("CRUCIBLE_CONTROLLER_MAX_ITERS", "500"))
        if self.driver_requests is not None:
            # A driver turn is short: list, read, answer. A cap in model calls (the loop
            # runs max_iters + 1 of them) whose last one must answer, so a model stuck on
            # one call ends with an answer, not minutes of retries (plan 7).
            max_iters = max(1, int(os.environ.get("CRUCIBLE_DRIVER_MAX_ITERS", "16"))) - 1
        steering = None
        if turn_id:
            started_at = datetime.now(UTC).isoformat()
            count_live = getattr(self._store, "count_live_agents", None)

            def snapshot() -> dict[str, object]:
                return progress_snapshot(
                    phase=sm.phase, started_at=started_at, calls=loop.tool_calls,
                    todos=[{"title": i.title, "status": i.status} for i in ledger.items],
                    waiting_on=self._main_gate_kinds(thread_id),
                    agents_running=count_live(thread_id) if callable(count_live) else 0)

            steering = self._conversation.open_turn(thread_id, turn_id, snapshot)
        # Reachable by the mid-turn durable writers for exactly the loop's lifetime.
        self._active_loops[thread_id] = loop
        self._provider_access.pop(thread_id, None)  # a new turn: the last stop is history
        if turn_id:
            self._live_turns[thread_id] = turn_id
        # Same lifetime, for the same reason: /review-pref reaches in here mid-turn.
        self._turn_dispatches[thread_id] = TurnDispatches()
        self._announced[thread_id] = 0
        # The turn task is detached, so this context change stays local to it (spec §3.11).
        usage_owner = f"thread:{thread_id}"
        USAGE_OWNER.set(usage_owner)
        from agentd.providers.request_budget import REQUEST_ADMISSION
        REQUEST_ADMISSION.set(None)  # notices may be scheduled from a capped child task
        try:
            outcome = await loop.run(
                plan_context, max_iters=max_iters, seed_history=seed_history,
                observed_prompt=self._observed_prompts.get(thread_id),
                turn_control=self._review_control, edit_decision_cb=edit_cb,
                edit_record_cb=record_cb, retrieval_delta_cb=self._retrieval_delta_cb,
                on_pills_update=pills_cb,
                history_update_cb=partial(self._store.set_controller_history, thread_id),
                inbox_drain=partial(self._drain_main, thread_id, turn_id) if turn_id else None,
                terminal_guard=partial(self._main_terminal_guard, thread_id),
                live_work=partial(self._live_work, thread_id),
                approval_mode=partial(self._policy_value_for, thread_id),
                sandbox_state=self._sandbox_state, steering=steering,
                screen_status=(partial(self._screen_status, thread_id)
                               if self.screen_tasks is not None else None))
        except asyncio.CancelledError:
            # /stop cancels the turn's asyncio.Task, raising here BEFORE the normal post-run
            # persistence below ever runs. Capture what the turn accumulated — its exploration
            # AND any edits it already instant-promoted to the real workspace — so the NEXT turn
            # rehydrates it instead of seeding from stale pre-turn state ("forgot what it just
            # did"). The diff_cards were persisted live (edit_record_cb), but those live in the
            # transcript column, NOT in controller_conversation_history (the model's replayed
            # context), so without this the model has no memory of its own stopped-turn edits.
            # Sync writes only (no further await) → the re-raised cancellation can't interrupt
            # them; then re-raise so stop_turn's own teardown/breadcrumb proceeds.
            partial_hist = loop.partial_history()
            if partial_hist:
                self._histories[thread_id] = partial_hist
                self._store.set_controller_history(thread_id, partial_hist)
                if turn_id:
                    self._store.deliver_claimed_notices(thread_id, turn_id)
            if turn_id:
                # Not in the finally: the normal path persists AFTER it. A claim this
                # stopped turn never wrote is retried by the next main turn (spec §5.2).
                self._store.release_claimed_notices(thread_id, turn_id)
            # Captured explicitly (not left to the shared line after this try/except):
            # a re-raise skips everything below, so this branch is the only place that
            # would ever record it.
            self._observed_prompts[thread_id] = loop.partial_observed_prompt()
            self._store.set_controller_todos(
                thread_id, ledger.to_json() if ledger.items else None)
            raise
        except Exception as exc:
            # A provider call (or any other step of the loop) raised something we don't
            # have specific recovery for — e.g. a cloud model exhausting its whole output
            # budget on thinking and returning no text content (observed live: Ollama
            # Cloud's Nemotron-3-Super burned 32768 tokens of <think> and never emitted a
            # response). Before this handler existed, that exception propagated straight
            # out of the SSE route uncaught: the stream died mid-flight with no chat_done,
            # no breadcrumb, nothing — turn_active still flipped false (cleanup elsewhere
            # runs regardless) so the composer re-enabled, but the todo list stayed frozen
            # at whatever was last persisted and nothing in the transcript or the live UI
            # ever indicated a failure happened. From the user's chair this reads as the
            # agent silently giving up mid-task, not as an error — the worst version of
            # "the UI looks stuck" because there isn't even a stuck state to notice.
            #
            # Fix: treat it like a normal turn-ending "answer" so it flows through the
            # already-correct chat_response + chat_done broadcast path below (_finish),
            # instead of inventing a new outcome kind every caller/frontend would need to
            # learn. Same partial-state persistence as the cancellation branch, but no
            # re-raise — the turn ends cleanly with a visible, actionable message.
            stopped = find_access_stop(exc)
            if stopped is None:
                logger.exception(
                    "[controller] turn failed with an unhandled exception (thread=%s)",
                    thread_id)
            else:
                # Not a crash: the account's plan access stopped inference. The card on
                # /live carries the action (Manage usage / Sign in again / API key).
                logger.warning("[controller] turn stopped on provider access (thread=%s): "
                               "%s %s", thread_id, stopped.kind, stopped.code)
                self._provider_access[thread_id] = access_payload(stopped)
            partial_hist = loop.partial_history()
            if partial_hist:
                self._histories[thread_id] = partial_hist
                self._store.set_controller_history(thread_id, partial_hist)
                if turn_id:
                    self._store.deliver_claimed_notices(thread_id, turn_id)
            self._store.set_controller_todos(
                thread_id, ledger.to_json() if ledger.items else None)
            outcome = ControllerOutcome(
                kind="answer",
                text=(f"⚠️ {describe_access_stop(stopped)}" if stopped is not None
                      else f"⚠️ The turn failed and had to stop: {exc}"),
                history=partial_hist,
                system_notice=True,
            )
        finally:
            # Released on EVERY exit (including the re-raised cancel) so a later
            # out-of-turn breadcrumb can never mark a dead loop's boundary, and so a
            # /review-pref arriving after the turn ends answers 409 instead of
            # mutating a control nothing reads.
            self._active_loops.pop(thread_id, None)
            self._turn_dispatches.pop(thread_id, None)
            self._announced.pop(thread_id, None)
            self._live_turns.pop(thread_id, None)
            if turn_id:
                # Corrections still waiting expire here; none starts a turn of its own.
                self._conversation.close_turn(thread_id, turn_id)
            self._store.add_thread_usage(thread_id, METER.take(usage_owner))
        self._histories[thread_id] = outcome.history or []
        # Reached for the normal-completion AND generic-exception branches (the
        # cancellation branch already recorded its own and re-raised past this point).
        # loop.partial_observed_prompt() is read here rather than duplicated in the
        # exception branch above because loop.run() itself sets it before returning —
        # one accessor covers both live paths.
        self._observed_prompts[thread_id] = loop.partial_observed_prompt()
        # Turn trace artifact (controller analog of tool-trace.json): the whole turn's
        # info in one file for offline debugging — phase, verbatim history, pills,
        # thinking, outcome. Best-effort, never fails the turn.
        if turn_id:
            self._write_turn_trace(thread_id, turn_id, goal, sm.phase, outcome, turn_info)
        # Durably persist the verbatim turn history so a backend restart rehydrates
        # seed_history instead of re-exploring cold (mirrors the planner persisting
        # planning_conversation_history on the TaskRecord).
        self._store.set_controller_history(thread_id, outcome.history or [])
        if getattr(self._memory_harness, "recall_v2", False) and outcome.kind in {
            "answer", "submit_changes",
        }:
            from agentd.memory.recap import validate_recap

            for entry in reversed(outcome.history or []):
                if entry.get("role") != "assistant":
                    continue
                try:
                    action = json.loads(str(entry.get("content", "")))
                    if (isinstance(action, dict)
                            and action.get("type") in {"answer", "submit_changes"}):
                        self._store.set_recap(thread_id, validate_recap(action.get("recap")))
                        break
                except (ValueError, TypeError):
                    continue
        if turn_id:
            # Delivered once the text is in persisted history (spec §5.2).
            self._store.deliver_claimed_notices(thread_id, turn_id)
        # Persist the ledger across this request's loop boundaries; clear on a terminal
        # outcome so the next request starts fresh. propose_mode/clarify are non-terminal —
        # the follow-on loop rehydrates the in-progress list.
        if outcome.kind in ("submit_changes", "answer"):
            self._store.set_controller_todos(thread_id, None)
        else:
            self._store.set_controller_todos(
                thread_id, ledger.to_json() if ledger.items else None)
        # A clarify raised mid-EDIT must resume in EDIT when answered. Carry the resume
        # target IN the gate payload (resolve_clarify reads it) rather than a side map
        # keyed on thread. sm.phase reflects the phase the loop ran in (EDIT is one-way,
        # never transitions back).
        if outcome.kind == "clarify":
            payload = dict(outcome.payload or {})
            payload["resume_phase"] = sm.phase if sm.phase in ("PLAN", "ACTIVE") else None
            outcome.payload = payload
        return outcome

    async def _retrieval_delta_cb(self, touched: list[str]) -> str | None:
        """Append-only retrieval delta after an accepted edit (spec §6).

        Source edits are live, but graph/vector rebuilds are asynchronous. Record
        invalidation immediately without claiming a new graph is already current.
        Candidate hints remain historical; later search_index calls use the snapshot
        current at lookup, and ordinary reads verify current source."""
        if not touched:
            return None
        return json.dumps({
            "schema_version": 1, "kind": "evidence_invalidation", "paths": touched,
            "workspace": "real", "index_state": "unverified_after_edit",
            "guidance": (
                "Accepted edits changed source. Earlier excerpts and relationships for these "
                "paths may be stale. Use read_file/search_code for current source; "
                "query_graph may still reflect the previous snapshot until indexing finishes."),
        })

    @profile_async("controller.persist_and_publish")
    async def _finish(
        self, thread_id: str, channel_id: str, outcome: ControllerOutcome,
        step_review: bool | None, turn_id: str | None = None,
    ) -> None:
        if outcome.kind == "answer":
            if outcome.is_question:
                self._driver_question[thread_id] = outcome.text
            # Persist the turn's tool pills + thinking onto the message so they survive
            # a reload (live SSE pills/thinking die) — mirrors ChatAgent's metadata.
            self._write_turn_message(thread_id, turn_id, outcome.text, outcome)
            if outcome.text:  # empty: god mode's driver has nothing to add
                self._broadcaster.broadcast(
                    channel_id, {"type": "chat_response", "payload": {"chunk": outcome.text}})
            mark("controller.response_published")
            self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})
        elif outcome.kind == "clarify":
            await self._present_clarify_choice(thread_id, channel_id, outcome)
        elif outcome.kind == "submit_changes":
            # Cross-session memory (Phase 2): an edit-promoting turn (NOT answer/clarify/QnA)
            # consolidates into durable memory — closes the short-thread inline-edit hole.
            # Best-effort, fire-and-forget; no-op unless memory + a consolidator are enabled.
            if (outcome.text or "").strip():
                self._memory_harness.schedule_consolidation(
                    run_id=thread_id, scope_kind="workspace",
                    scope_id=str(self._workspace_path), transcript=outcome.text or "",
                    seq_lo=None, seq_hi=None)
            # Persist the EDIT turn's summary + exploration pills/thinking. The per-edit
            # diff_cards are already durable (edit_record_cb); without this closing
            # message the turn's pills/thinking vanish on reload (smoke-found gap #3).
            summary = outcome.text or ""
            if summary or self._turn_metadata(outcome):
                self._write_turn_message(thread_id, turn_id, summary, outcome)
                if summary:
                    self._broadcaster.broadcast(
                        channel_id, {"type": "chat_response", "payload": {"chunk": summary}})
            self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})
        elif outcome.kind == "propose_mode":
            await self._present_mode_choice(thread_id, channel_id, outcome)

    def _write_turn_trace(
        self, thread_id: str, turn_id: str, goal: str, phase: str,
        outcome: ControllerOutcome, info: _TurnInfo | None = None,
    ) -> None:
        """One-file turn trace for offline debugging (controller analog of the task
        path's tool-trace.json). Best-effort — never fails the turn."""
        try:
            from agentd.runtime.artifacts import chat_turn_artifacts_root

            out = chat_turn_artifacts_root(thread_id, turn_id, self._workspace_path)
            out.mkdir(parents=True, exist_ok=True)
            (out / "turn-trace.json").write_text(
                json.dumps({
                    "thread_id": thread_id,
                    "turn_id": turn_id,
                    "goal": goal,
                    "phase": phase,
                    "outcome_kind": outcome.kind,
                    "outcome_text": outcome.text,
                    "history": outcome.history or [],
                    "tool_events": outcome.tool_events or [],
                    "thinking_log": outcome.thinking_log or [],
                    # Episode ordering and the trace this turn exported to (spec §6.3).
                    "started_at": info.started_at if info else None,
                    "ended_at": datetime.now(UTC).isoformat(),
                    "turn_kind": info.turn_kind if info else None,
                    "request_id": info.request_id if info else None,
                    "trace_id": info.trace_id if info else None,
                    "span_id": info.span_id if info else None,
                }, indent=2, default=str),
                encoding="utf-8",
            )
        except Exception:
            logger.debug("[controller] turn-trace dump failed", exc_info=True)

    async def _persist_inflight_pills(
        self, thread_id: str, turn_id: str,
        tool_events: list[dict[str, object]], thinking_log: list[str],
    ) -> None:
        """Per-tool-result callback (finding 5): upsert the in-flight turn's durable
        pills message so a switch/reopen mid-turn reconstructs them from the transcript."""
        self._store.upsert_inflight_pills(
            thread_id, turn_id, tool_events, thinking_log or None)

    def _write_turn_message(
        self, thread_id: str, turn_id: str | None, content: str, outcome: ControllerOutcome,
    ) -> None:
        """Write the turn's closing agent message. If pills were persisted incrementally
        during the turn, FINALIZE that same in-flight message (set content, drop the
        marker) — no duplicate. Otherwise (a turn with no tool calls) append fresh."""
        metadata = self._turn_metadata(outcome)
        if turn_id and self._store.finalize_inflight_pills(
            thread_id, turn_id, content,
            metadata.get("tool_events") or [],  # type: ignore[arg-type]
            metadata.get("thinking_log"),  # type: ignore[arg-type]
            system_notice=outcome.system_notice,
        ):
            return
        self._store.append_message(
            thread_id, ChatMessage(role="agent", content=content, metadata=metadata))

    @staticmethod
    def _turn_metadata(outcome: ControllerOutcome) -> dict[str, object]:
        """Durable pills + thinking for a turn's agent message (reload survival)."""
        metadata: dict[str, object] = {}
        if outcome.system_notice:
            metadata["system_notice"] = True
        if outcome.tool_events:
            metadata["tool_events"] = outcome.tool_events
        if outcome.thinking_log:
            metadata["thinking_log"] = outcome.thinking_log
        return metadata

    async def _present_mode_choice(
        self, thread_id: str, channel_id: str, outcome: ControllerOutcome,
    ) -> None:
        """Class-A gate: set a durable thread gate (/live renders it via LiveSlot,
        survives reload) and END the message stream. No SSE mode event — chat gates
        render purely from the /live poll (CLAUDE.md). Resolved by /mode-decision (F2)."""
        # Persist the exploration pills + thinking as a durable record (mirrors ChatAgent
        # writing a pills-only message before task cards) so they survive a reload; the
        # gate itself is durable via pending_controller_gates.
        metadata = self._turn_metadata(outcome)
        if metadata:
            self._store.append_message(thread_id, ChatMessage(
                role="agent", content="", metadata=metadata))
        self._store.add_controller_gate(
            thread_id, PendingGate.new("mode", outcome.payload or {}))
        self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})

    async def _present_clarify_choice(
        self, thread_id: str, channel_id: str, outcome: ControllerOutcome,
    ) -> None:
        """Class-A gate: render the clarify question + options as a durable live card
        (/live → ClarifyGate), survives reload. No chat bubble — the question lives in
        the card; resolve_clarify writes the combined Q→A breadcrumb on resolution.
        Resolved by POST /clarify-decision. Mirrors _present_mode_choice."""
        metadata = self._turn_metadata(outcome)
        if metadata:
            self._store.append_message(thread_id, ChatMessage(
                role="agent", content="", metadata=metadata))
        self._store.add_controller_gate(
            thread_id, PendingGate.new("clarify", outcome.payload or {}))
        self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})

    async def _edit_decision_cb(
        self, thread_id: str, channel_id: str, diff: list[DiffEntry], *,
        child: AgentHandle | None = None,
    ) -> dict[str, object]:
        """Hold the SSE stream open while a per-edit review gate is pending.

        Sets the durable `edit` thread gate (/live renders the diff), creates the
        decision future, and awaits it — mirroring _pause_for_step_review. On a
        dropped client (no decision) it auto-rejects after the timeout so the loop
        unwinds cleanly. The gate clears in place in the finally (Class-A)."""
        # temp_path: the card's view-diff button opens the native diff against the shadow
        # copy; without it every live edit gate could only say "shadow path missing".
        payload: dict[str, object] = {"diff_entries": [
            {"path": d.path, "additions": d.additions, "deletions": d.deletions,
             "unified_diff": d.unified_diff, "temp_path": d.temp_path}
            for d in diff]}
        if any(is_protected(d.path) for d in diff):
            # Resolved only by an explicit decision on this card (spec §3.9).
            payload["protected"] = True
        if child is not None and child.context.capped:
            payload["review_required"] = True  # an untrusted agent's edit (spec §3.12)
        if child is not None:
            # A child edits in its own shadow (spec §7.5). Informational: a child gate is
            # never recovered after a restart (§11.5).
            payload["shadow_key"] = f"chatturn-{thread_id}-{child.agent_id}"
        gate = self._store.add_controller_gate(
            thread_id, PendingGate.new("edit", payload, agent=self._gate_agent(child)))
        loop = asyncio.get_event_loop()
        fut: asyncio.Future[dict[str, object]] = loop.create_future()
        self._pending_edit[gate.gate_id] = fut
        self._pending_edit_gates[gate.gate_id] = (thread_id, gate)
        self._set_child_status(child, "waiting")
        timeout = float(os.environ.get(_EDIT_DECISION_TIMEOUT_ENV, "0") or "0")
        try:
            if timeout > 0:
                return await asyncio.wait_for(fut, timeout=timeout)
            return await fut
        except TimeoutError:
            return {"decision": "reject", "reason": "decision timed out"}
        finally:
            self._pending_edit.pop(gate.gate_id, None)
            self._pending_edit_gates.pop(gate.gate_id, None)
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._refresh_child_gate_status(thread_id, child)

    async def _edit_record_cb(
        self, thread_id: str, channel_id: str,
        diff: list[DiffEntry], decision: str, reason: str, was_gated: bool,
    ) -> None:
        """Durably record a resolved edit (the loop's single transcript writer).

        Persists an inert diff_card (renders Applied/Discarded on reload, never
        interactive — mirrors engine._write_chat_step_diff_record). temp_path is
        omitted: the edit is instant-promoted (shadow==real) so a native diff is
        meaningless, and the turn-shadow is rmtree'd at turn end. When the edit was
        gated the live EditGate already showed the diff, so we add a breadcrumb (the
        card materializes on reload); when it auto-accepted there was no gate, so we
        render the inert card live too.

        `was_gated` is what happened to THIS edit, decided per edit by the loop against
        the live preference — not the turn's starting mode, which a mid-turn
        /review-pref may have flipped since (a gated edit would lose its breadcrumb,
        and an auto-accepted one would get a false ✓)."""
        diff_payload = [
            {"path": d.path, "additions": d.additions,
             "deletions": d.deletions, "unified_diff": d.unified_diff}
            for d in diff]
        resolved = "applied" if decision == "accept" else "discarded"
        # A mid-turn durable message: pills from after the edit belong after this card.
        self._mark_pills_boundary(thread_id)
        self._store.append_message(thread_id, ChatMessage(
            role="agent", content="", type="diff_card",
            metadata={"diff_entries": diff_payload, "resolved": resolved}))
        # Render the inert card live in BOTH modes so the accepted/rejected diff stays
        # in the transcript without waiting for a reload. In review mode the live
        # EditGate (pinned /live slot) has already cleared by now, so this fills the
        # hole it leaves; `resolved` is set so the card is inert (no dead buttons).
        self._broadcaster.broadcast(channel_id, {
            "type": "diff_ready",
            "payload": {"diff_entries": diff_payload, "resolved": resolved}})
        if decision == "stale":
            # Refused by the write guard (spec §7.4): always recorded, gated or not — the
            # user may have clicked Accept on an edit that nevertheless did not land.
            self._write_breadcrumb(
                thread_id, channel_id, f"✗ Not applied: {reason}", edit_outcome=True)
            return
        files = ", ".join(d.path for d in diff) or "(no files)"
        if was_gated:
            if decision == "accept":
                text = f"✓ Edit accepted: {files}"
            else:
                text = f"✗ Edit rejected: {files}"
                if reason:
                    text += f" — {reason}"  # surface the user's reason in the record
            self._write_breadcrumb(thread_id, channel_id, text, edit_outcome=True)

    @property
    def sandbox_runtime(self) -> SandboxRuntime | None:
        return self._sandbox

    def _sandbox_active(self) -> bool:
        return self._sandbox is not None and self._sandbox.active()

    def _sandbox_state(self) -> str:
        """What the agent is told: "on", "unavailable" (commands run unprotected) or
        "off". Before the startup probe finishes it says nothing ("off")."""
        if self._sandbox is None or not self._sandbox.enabled:
            return "off"
        if self._sandbox.active():
            return "on"
        return "off" if self._sandbox.status().reason is None else "unavailable"

    def approval_state(self) -> ApprovalState:
        return ApprovalState(auto_accept=self._review_control.auto_accept_edits,
            shell_policy=self._shell_policy.value, version=self._approval_version,
            owned=self._approval_owned, process_id=self.context_process_id(),
            sandbox=self._sandbox.status() if self._sandbox is not None else None)

    def _set_legacy_review(self, auto_accept: bool) -> None:
        if self._review_control.auto_accept_edits != auto_accept:
            self._approval_version += 1
        self._review_control.auto_accept_edits = auto_accept

    def set_approval_mode(self, *, auto_accept: bool, shell_policy: ShellPolicy,
                          resolve_waiting: bool, expected_process_id: str,
                          expected_version: int, force_version: bool = False,
                          sandbox: bool | None = None) -> ApprovalModeResult:
        before = self.approval_state()
        if before.process_id != expected_process_id or before.version != expected_version:
            raise ApprovalConflict(before)
        # Single-process asyncio: no await between CAS, ownership and policy writes.
        changed = before.auto_accept != auto_accept or self._shell_policy != shell_policy
        if sandbox is not None and self._sandbox is not None and self._sandbox.enabled != sandbox:
            # Applies from the next command; a running session keeps the wall it started in.
            self._sandbox.enabled = sandbox
            changed = True
        self._approval_owned = True
        self._review_control.auto_accept_edits = auto_accept
        self._shell_policy = shell_policy
        if changed and self._auto_judge is not None:
            # Choosing a mode again is the user's way to retry a judge that was switched off.
            self._auto_judge.breaker.reset_process()
        if changed or not before.owned or force_version:
            self._approval_version += 1
        result = (self._resolve_waiting_edits() if resolve_waiting and not before.auto_accept
                  and auto_accept else ReviewPrefResult(auto_resolved=0, background=0))
        return ApprovalModeResult(**self.approval_state().model_dump(),
            auto_resolved_edits=result.auto_resolved, background=result.background)

    def set_review_pref(self, *, auto_accept: bool) -> ReviewPrefResult:
        """Legacy clients keep their semantics until the approval API takes ownership."""
        if self._approval_owned:
            raise ApprovalManaged()
        self._set_legacy_review(auto_accept)
        return (self._resolve_waiting_edits() if auto_accept
                else ReviewPrefResult(auto_resolved=0, background=0))

    def _resolve_waiting_edits(self) -> ReviewPrefResult:
        """Explicit false→true only in the owned API; never touch command gates."""
        resolved = background = 0
        for gate_id, (_thread_id, gate) in list(self._pending_edit_gates.items()):
            if gate.payload.get("protected") or gate.payload.get("review_required"):
                continue
            future = self._pending_edit.get(gate_id)
            if future is None or future.done():
                continue
            future.set_result({"decision": "accept", "reason": "auto-accept turned on"})
            resolved += 1
            if gate.agent is not None:
                background += 1
        return ReviewPrefResult(auto_resolved=resolved, background=background)

    def set_plan_mode(self, plan_mode: bool) -> None:
        self._plan_mode = plan_mode

    def _select_gate(
        self, thread_id: str, kind: str, gate_id: str | None,
    ) -> PendingGate | None:
        """The pending gate a decision targets (spec §4.5 route semantics).

        gate_id given → that gate, else GateNotFoundError (→ 404). gate_id omitted → the
        single pending gate of that kind (keeps pre-multi-gate clients working), None when
        there is none, GateAmbiguousError (→ 409) when there are several."""
        thread = self._store.get_thread(thread_id)
        gates = [g for g in (thread.pending_controller_gates if thread is not None else [])
                 if g.kind == kind]
        if gate_id is not None:
            match = next((g for g in gates if g.gate_id == gate_id), None)
            if match is None:
                raise GateNotFoundError(f"no pending {kind} gate {gate_id!r} on {thread_id}")
            return match
        if len(gates) > 1:
            raise GateAmbiguousError(
                f"{len(gates)} {kind} gates are pending on {thread_id}; pass gate_id")
        return gates[0] if gates else None

    async def resolve_edit(
        self, thread_id: str, decision: dict[str, object], gate_id: str | None = None,
    ) -> bool:
        """Resolve the per-edit gate (POST /edit-decision). Fires the future when a
        live waiter exists (never mutates/persists during the await — Class-A safety).

        Backend-restart orphan: when the EditGate persisted in sqlite but the in-memory
        waiter is gone (no future for its gate_id), clear the stale gate + write a
        breadcrumb so the UI unwedges (turn_active is already False post-restart → input
        re-enables). The user re-issues the edit. Matches the orphaned-task degradation."""
        gate = self._select_gate(thread_id, "edit", gate_id)
        if gate is None:
            return False
        fut = self._pending_edit.get(gate.gate_id)
        if fut is None or fut.done():
            # No live waiter (worker died mid-turn). The generation is NOT lost: the
            # edit was already applied to the shadow — only the promote didn't run —
            # and the persisted gate carries the exact paths it covered. So an accept
            # is reconstructible from durable state alone. Live incident: a 288-line
            # pathfinding.py was discarded here and survived only because the shadow
            # had not yet been rmtree'd by the next edit.
            promoted: list[str] = []
            if str(decision.get("decision", "")) == "accept":
                promoted = self._promote_orphaned_edit(thread_id, gate)
            # Clear AFTER promoting: the gate is the only record of which paths the
            # edit covered, so losing it first would strand the shadow again.
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._write_breadcrumb(
                thread_id, f"chat:{thread_id}",
                (f"✓ Recovered {len(promoted)} file(s) from the interrupted turn: "
                 + ", ".join(promoted))
                if promoted else
                "Previous turn ended — please re-send your request.")
            return bool(promoted)
        fut.set_result(decision)
        return True

    def _promote_orphaned_edit(self, thread_id: str, gate: PendingGate) -> list[str]:
        """Promote a dead turn's shadow edit into the real workspace.

        Reuses promote_files (the same call TurnEditSession.accept makes) so there is
        one promote path, and promotes ONLY the paths the gate recorded — never
        whatever else happens to be sitting in the shadow. Best-effort: recovery must
        never raise into the decision route.
        """
        if self._orchestrator is None:
            return []
        entries = gate.payload.get("diff_entries") or []
        paths = [str(e.get("path")) for e in entries if isinstance(e, dict) and e.get("path")]
        if not paths:
            return []
        try:
            wm = self._orchestrator._workspace_manager
            shadow = wm._resolve_shadow_path(f"chatturn-{thread_id}")
            if not shadow.exists():
                return []
            real = Path(self._workspace_path)
            present = [p for p in paths if (shadow / p).exists()]
            if not present:
                return []
            promote_files(shadow, real, present)
            logger.info("[controller] recovered %d orphaned edit file(s) for %s: %s",
                        len(present), thread_id, present)
            return present
        except Exception:
            logger.warning("[controller] orphaned-edit recovery failed for %s",
                           thread_id, exc_info=True)
            return []

    async def _command_approval_cb(
        self, thread_id: str, channel_id: str,
        command: str, args: list[str], cwd: str, *, child: AgentHandle | None = None,
        reason: str = "",
    ) -> ApprovalOutcome:
        """Gate a run_command in a chat EDIT turn (mirror engine._build_command_approval_
        callback on the controller's thread-gate machinery instead of task status).

        ALLOW_ALL skips the gate; a workspace-remembered rule auto-approves (the same
        CommandRuleStore the task path uses, so approvals carry across both surfaces);
        otherwise raise a durable kind="command" gate and await /command-decision. The
        gate clears in place in the finally (Class-A); on approve+remember the rule is
        persisted via the shared rule_from_decision derivation."""
        if self._policy_for(thread_id, child) == ShellPolicy.ALLOW_ALL:
            return ApprovalOutcome.allow()
        auto_reason: str | None = None
        if self._policy_for(thread_id, child) == ShellPolicy.AUTO:
            decision = await self._auto_gate.decide_command(
                command, args, self._judge_request(thread_id, child), agent_reason=reason,
                cwd=cwd, sandboxed=self._sandbox_active())
            if self._policy_for(thread_id, child) != ShellPolicy.AUTO:
                # The user switched modes while the judge was deciding: the new mode rules.
                return await self._command_approval_cb(
                    thread_id, channel_id, command, args, cwd, child=child, reason=reason)
            if decision.kind == "run":
                if decision.note:
                    self._auto_ask_streak.pop(thread_id, None)
                return ApprovalOutcome.allow(note=decision.note)
            if decision.kind == "deny":
                cmdline = f"{command} {' '.join(args)}".strip()
                self._gate_breadcrumb(thread_id, channel_id,
                                      f"✗ Auto blocked: {cmdline} — {decision.reason}", child)
                return ApprovalOutcome.deny("policy", reason=decision.reason)
            auto_reason = decision.reason
        elif CommandRuleStore(self._workspace_path).matches(command, args):
            return ApprovalOutcome.allow()
        return await self._ask_command(thread_id, channel_id, command, args, cwd, child=child,
                                       auto_reason=auto_reason)

    async def _escalation_approval_cb(
        self, thread_id: str, channel_id: str, escalation: Escalation,
        command: str, args: list[str], cwd: str, *, child: AgentHandle | None = None,
    ) -> ApprovalOutcome:
        """Leaving the sandbox or reaching hosts it blocks. Full access lets it through;
        Auto asks the judge (the deny list still denies); otherwise the user decides on a
        card. A remembered command rule never covers it."""
        if self._policy_for(thread_id, child) == ShellPolicy.ALLOW_ALL:
            return ApprovalOutcome.allow()
        auto_reason: str | None = None
        if self._policy_for(thread_id, child) == ShellPolicy.AUTO:
            decision = await self._auto_gate.decide_escalation(
                escalation, command, args, self._judge_request(thread_id, child),
                hosts_allowed=set(escalation.hosts) <= self._chat_hosts.get(thread_id, set()))
            if self._policy_for(thread_id, child) != ShellPolicy.AUTO:
                return await self._escalation_approval_cb(
                    thread_id, channel_id, escalation, command, args, cwd, child=child)
            if decision.kind == "run":
                return ApprovalOutcome.allow(note=decision.note)
            if decision.kind == "deny":
                cmdline = f"{command} {' '.join(args)}".strip()
                self._gate_breadcrumb(thread_id, channel_id,
                                      f"✗ Auto blocked: {cmdline} — {decision.reason}", child)
                return ApprovalOutcome.deny("policy", reason=decision.reason)
            auto_reason = decision.reason
        return await self._ask_command(thread_id, channel_id, command, args, cwd, child=child,
                                       auto_reason=auto_reason, escalation=escalation)

    def _auto_gate_payload(self, thread_id: str, payload: dict[str, object],
                           auto_reason: str | None) -> dict[str, object]:
        """Auto's reason on the card, and after three approved Auto asks in a row the
        offer to switch to Accept edits (the judge is probably miscalibrated for this
        work; spec §6.6)."""
        if auto_reason is not None:
            payload["auto_reason"] = auto_reason
            if self._auto_ask_streak.get(thread_id, 0) >= _AUTO_ASK_STREAK_OFFER:
                payload["offer_switch"] = True
        return payload

    def _note_auto_ask(self, thread_id: str, auto_reason: str | None, approved: bool) -> None:
        if auto_reason is None:
            return
        self._auto_ask_streak[thread_id] = (
            self._auto_ask_streak.get(thread_id, 0) + 1 if approved else 0)

    async def _ask_command(
        self, thread_id: str, channel_id: str, command: str, args: list[str], cwd: str, *,
        child: AgentHandle | None = None, auto_reason: str | None = None,
        remember: bool = True, escalation: Escalation | None = None,
    ) -> ApprovalOutcome:
        """Raise the durable command card and wait for the user's decision. With an
        escalation the card asks to leave the sandbox or allow hosts instead; "remember"
        then stores the hosts for this workspace, never a command rule."""
        gate_payload = self._auto_gate_payload(thread_id, {
            "command": command, "args": args, "cwd": cwd,
            "mentions_protected": command_mentions_protected(command, args)}, auto_reason)
        if escalation is not None:
            gate_payload["escalation"] = escalation.model_dump()
        gate = self._store.add_controller_gate(thread_id, PendingGate.new(
            "command", gate_payload, agent=self._gate_agent(child)))
        loop = asyncio.get_event_loop()
        fut: asyncio.Future[CommandDecision] = loop.create_future()
        self._pending_command[gate.gate_id] = fut
        # Instant-render poke (consistency with the task path's command_approval_requested):
        # the card still renders FROM /live (durable on reload) — this only nudges the FE
        # poll so it appears immediately instead of on the next 1s tick. Registered the
        # waiter first so a fast decision always finds it.
        poke: dict[str, object] = {
            "decision_id": uuid4().hex,
            "command": command,
            "args": args,
            "cwd": cwd,
            "step_id": "",
        }
        if child is not None:
            poke["agent"] = {"id": child.agent_id, "label": child.context.label,
                             "name": child.context.name}
        self._broadcaster.broadcast(channel_id, {
            "type": "command_approval_requested", "payload": poke})
        self._set_child_status(child, "waiting")
        denied_by: DeniedBy = "user"
        timeout = self._command_decision_timeout_sec
        try:
            with span("approval.wait"):
                decision = await (asyncio.wait_for(fut, timeout) if timeout > 0 else fut)
        except TimeoutError:
            decision = CommandDecision(approve=False)
            denied_by = "timeout"
        finally:
            self._pending_command.pop(gate.gate_id, None)
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._refresh_child_gate_status(thread_id, child)

        if escalation is None:
            rule = rule_from_decision(decision, command, args) if remember else None
            if rule is not None:
                CommandRuleStore(self._workspace_path).add(rule)
        elif (decision.approve and decision.remember and escalation.kind == "allow_hosts"
              and self._sandbox is not None):
            for host in escalation.hosts:
                self._sandbox.store.add_host(host)
        if decision.approve and escalation is not None and escalation.kind == "allow_hosts":
            self._chat_hosts.setdefault(thread_id, set()).update(escalation.hosts)
        self._note_auto_ask(thread_id, auto_reason, decision.approve)
        self._gate_breadcrumb(thread_id, channel_id,
                              _decision_breadcrumb(command, escalation, decision.approve), child)
        return ApprovalOutcome.from_command(decision, denied_by=denied_by)

    async def _stdin_approval_cb(
        self, thread_id: str, channel_id: str, session_id: str, session_command: str,
        chars: str,
    ) -> ApprovalOutcome:
        """Typing into a running terminal session. Ungated outside Auto (as before), except
        into a session let out of the sandbox: "Allow once" must not become a standing
        unsandboxed shell. In Auto, short answers run and anything else is judged (spec §6.4)."""
        # The session's own wall decides, not today's switch: it keeps what it started in.
        from agentd.exec_sessions.manager import SessionManager

        in_sandbox = (isinstance(self._exec_sessions, SessionManager)
                      and self._exec_sessions.session_sandbox(thread_id, session_id) is not None)
        if self._policy_for(thread_id) != ShellPolicy.AUTO:
            if (self._policy_for(thread_id) == ShellPolicy.ASK and self._sandbox_active()
                    and not in_sandbox and not is_control_key(chars)):
                return await self._ask_command(
                    thread_id, channel_id, "write_stdin", [session_id, chars], "", remember=False)
            return ApprovalOutcome.allow()
        decision = await self._auto_gate.decide_stdin(
            session_command, chars, self._judge_request(thread_id, None), sandboxed=in_sandbox)
        if self._policy_for(thread_id) != ShellPolicy.AUTO or decision.kind == "run":
            if decision.note:
                self._auto_ask_streak.pop(thread_id, None)
            return ApprovalOutcome.allow(note=decision.note)
        # Remembering a rule for typed input would not match anything useful later.
        return await self._ask_command(
            thread_id, channel_id, "write_stdin", [session_id, chars], "",
            auto_reason=decision.reason, remember=False)

    async def resolve_command(
        self, thread_id: str, decision: CommandDecision, gate_id: str | None = None,
    ) -> bool:
        """Resolve the run_command gate (POST /command-decision). Fires the live waiter;
        never mutates/persists during the await (Class-A). Restart orphan (gate in sqlite
        but the in-memory waiter died) clears the stale gate + a breadcrumb — mirrors
        resolve_edit so the UI unwedges and the user re-sends."""
        gate = self._select_gate(thread_id, "command", gate_id)
        if gate is None:
            return False
        fut = self._pending_command.get(gate.gate_id)
        if fut is None or fut.done():
            # Restart orphan: the gate outlived its waiter. Clear it + breadcrumb.
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._write_breadcrumb(
                thread_id, f"chat:{thread_id}",
                "Previous turn ended — please re-send your request.")
            return False
        fut.set_result(decision)
        return True

    async def _mcp_approval_cb(
        self, thread_id: str, channel_id: str,
        server: str, tool: str, args: dict[str, object], *,
        child: AgentHandle | None = None,
        native_web: bool = False,
        native_fetch: bool = False,
    ) -> ApprovalOutcome:
        """Gate an MCP tool call (mirror of _command_approval_cb on the same
        thread-gate machinery). A remembered (server, tool) rule auto-approves;
        otherwise raise a durable kind="mcp_tool" gate and await /mcp-decision."""
        from agentd.mcp.config import mcp_decision_timeout_sec
        from agentd.mcp.rules import McpRuleStore
        from agentd.web.config import (
            FETCH_SERVER,
            FETCH_TOOL,
            NATIVE_SERVER,
            NATIVE_TOOL,
            WebFetchRuleStore,
            WebSearchRuleStore,
        )

        if native_web and native_fetch:
            return ApprovalOutcome.deny("policy")
        if native_fetch and (server, tool) != (FETCH_SERVER, FETCH_TOOL):
            return ApprovalOutcome.deny("policy")
        if native_web and (server, tool) != (NATIVE_SERVER, NATIVE_TOOL):
            return ApprovalOutcome.deny("policy")
        rules = (WebFetchRuleStore(self._workspace_path) if native_fetch
                 else WebSearchRuleStore(self._workspace_path) if native_web
                 else McpRuleStore(self._workspace_path))
        if rules.matches(server, tool):
            return ApprovalOutcome.allow()
        auto_reason: str | None = None
        if self._shell_policy == ShellPolicy.AUTO:
            decision_auto = await self._auto_gate.decide_tool_call(
                _tool_kind(native_web, native_fetch), server, tool, args,
                self._judge_request(thread_id, child))
            if self._shell_policy == ShellPolicy.AUTO:
                if decision_auto.kind == "run":
                    if decision_auto.note:
                        self._auto_ask_streak.pop(thread_id, None)
                    return ApprovalOutcome.allow(note=decision_auto.note)
                auto_reason = decision_auto.reason

        payload: dict[str, object] = {"server": server, "tool": tool, "args": args}
        if native_web:
            payload["native_web"] = True
        elif native_fetch:
            payload["native_fetch"] = True
        gate = self._store.add_controller_gate(thread_id, PendingGate.new(
            "mcp_tool", self._auto_gate_payload(thread_id, payload, auto_reason),
            agent=self._gate_agent(child)))
        loop = asyncio.get_event_loop()
        fut: asyncio.Future[McpToolDecision] = loop.create_future()
        self._pending_mcp[gate.gate_id] = fut
        # Instant-render poke — the card still renders FROM /live (durable on reload).
        poke = dict(payload)
        if child is not None:
            poke["agent"] = {"id": child.agent_id, "label": child.context.label,
                             "name": child.context.name}
        self._broadcaster.broadcast(channel_id, {
            "type": "mcp_approval_requested", "payload": poke})
        self._set_child_status(child, "waiting")
        denied_by: DeniedBy = "user"
        timeout = mcp_decision_timeout_sec()
        try:
            with span("approval.wait"):
                decision = await (asyncio.wait_for(fut, timeout) if timeout > 0 else fut)
        except TimeoutError:
            decision = McpToolDecision(approve=False)
            denied_by = "timeout"
        finally:
            self._pending_mcp.pop(gate.gate_id, None)
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._refresh_child_gate_status(thread_id, child)

        if decision.approve and decision.remember:
            rules.add(server, tool)
        self._note_auto_ask(thread_id, auto_reason, decision.approve)
        subject = "Web fetch" if native_fetch else "Web search" if native_web else "MCP tool"
        self._gate_breadcrumb(
            thread_id, channel_id,
            f"✓ {subject} approved: {server}.{tool}" if decision.approve
            else f"✗ {subject} rejected: {server}.{tool}", child)
        if decision.approve:
            return ApprovalOutcome.allow()
        return ApprovalOutcome.deny(denied_by)

    async def resolve_mcp(
        self, thread_id: str, decision: McpToolDecision, gate_id: str | None = None,
    ) -> bool:
        """Resolve the mcp_tool gate (POST /mcp-decision). Fires the live waiter;
        never mutates/persists during the await (Class-A). Restart orphan clears
        the stale gate + breadcrumb — mirrors resolve_command."""
        gate = self._select_gate(thread_id, "mcp_tool", gate_id)
        if gate is None:
            return False
        fut = self._pending_mcp.get(gate.gate_id)
        if fut is None or fut.done():
            # Restart orphan: the gate outlived its waiter. Clear it + breadcrumb.
            self._store.remove_controller_gate(thread_id, gate.gate_id)
            self._write_breadcrumb(
                thread_id, f"chat:{thread_id}",
                "Previous turn ended — please re-send your request.")
            return False
        fut.set_result(decision)
        return True

    def reap_subagents(self) -> None:
        """Startup reap (spec §11.5): children never survive a restart. Fail their rows,
        drop their gates (with a breadcrumb), and delete their leftover shadows. The
        parent's orphaned-edit recovery (_promote_orphaned_edit) is unchanged."""
        reaped = self._store.reap_agents("backend restarted")
        failed_teams = self._store.teams.fail_live_teams("backend restarted")
        for team_id in failed_teams:
            # A reaped team has no coordinator: a late report must not reopen it.
            coordinator = self._coordinators.pop(team_id, None)
            if coordinator is not None:
                coordinator.close()
        if self._teams is not None:
            for team_id in failed_teams:
                for member in self._store.teams.members(team_id):
                    last = self._store.teams.latest_activity_for(team_id, member.label)
                    if last is not None and last.kind != "wrapped_up":
                        self._teams.record(team_id, member.label, "wrapped_up",
                                           activation=last.activation,
                                           payload={"status": "failed", "report": "",
                                                    "reason": "backend restarted"})
                self._teams.record(team_id, "team", "phase",
                                   payload={"phase": "FAILED", "reason": "backend restarted"})
        for thread_id in self._store.remove_child_gates():
            self._store.append_message(thread_id, ChatMessage(
                role="agent",
                content="✗ Sub-agent approvals were cleared — the backend restarted.",
                metadata={"breadcrumb": True}))
        if self._orchestrator is not None:
            root = self._orchestrator._workspace_manager._root_path
            for shadow in root.glob("chatturn-*-agent-*"):
                shutil.rmtree(shadow, ignore_errors=True)
        released = self._store.release_all_unpersisted_notices()
        for thread in self._store.list_threads(self._workspace_path):
            for team in self._store.teams.list_teams(thread.thread_id):
                if team.pending_lead_request_seq:
                    self._store.teams.update_team(team.team_id, lead_exchange_status="blocked")
                self._recover_team_delivery(team)
        logger.info("[subagent] reap rows=%d notices_released=%d teams=%d", reaped, released,
                    len(failed_teams))

    def _recover_team_delivery(self, team: TeamRecord) -> None:
        """Drain durable publication intent, including results already committed as DONE."""
        from agentd.teams.milestones import milestone_text

        if team.result_notice_pending and team.result_seq:
            result = self._store.teams.get_post(team.team_id, team.result_seq)
            if result:
                headline, body = milestone_text(team, "recommendation_ready", {
                    **result.payload, "text": result.text, "result_seq": result.seq,
                    "actual_phase": team.phase,
                    "members": self._teams.member_summaries(team.team_id) if self._teams else []})
                self.team_milestone(team, "recommendation_ready", headline, body)
        for post in self._store.teams.posts(team.team_id):
            if post.recipient == "main" and post.payload.get("channel") == "main_lead":
                self.team_milestone(
                    team, "lead_reply", f"Team {team.name!r}: lead replied",
                    f"Lead {post.author} replied to main (#{post.seq}):\n{post.text}",
                    logical_id=f"team-reply:{team.team_id}:{post.seq}")

    def attach_context_runtime(self, runtime) -> None:
        self._context_usage.attach_runtime(runtime)

    def context_process_id(self) -> str:
        return self._context_usage.process_id

    async def close_context_usage(self) -> None:
        await self._context_usage.close()

    def context_usage(self, thread_id: str):
        """The exact object published on the dedicated context_usage channel."""
        return self._context_usage.snapshot(thread_id)

    def forget_turn_caches(self, thread_id: str) -> None:
        """A rewind restored the thread's stored controller state; drop what this process
        cached from before it, or the next turn re-seeds from the rewound history and
        writes it straight back (the model kept remembering rewound turns until a
        restart)."""
        self._histories.pop(thread_id, None)
        self._observed_prompts.pop(thread_id, None)
        self._context_usage.invalidate(thread_id)

    def forget_rewound_agents(
        self, thread_id: str, turn_ids: list[str], from_seq: int | None = None,
        restored_files: list[str] | None = None,
    ) -> int:
        """Remove what the rewound turns' children left (spec §11.6): their rows, their
        memory runs (best-effort), and the thread's write log — reset, because a stale
        log would refuse edits citing agents the rewind just erased; an empty one is
        always safe (§7.1)."""
        # Rewound messages must stop authorizing anything the Auto judge decides.
        self._forget_judge_history(thread_id)
        # By stamp (spec §8.10) — catches agents from continuation turns, which open no
        # checkpoint — plus by turn id for rows written before stamps existed.
        stamped = (self._store.delete_agents_from_checkpoint(thread_id, from_seq)
                   if from_seq is not None else [])
        agent_ids = stamped + self._store.delete_agents_for_turns(thread_id, turn_ids)
        # Notices of deleted agents go with them; notices folded into the rewound turns
        # are offered again, since the restored history no longer holds them (spec §8.10).
        self._store.delete_notices_for_sources(thread_id, agent_ids)
        team_ids = sorted(set(
            (self._store.teams.teams_from_checkpoint(thread_id, from_seq)
             if from_seq is not None else [])
            + self._store.teams.teams_for_turns(thread_id, turn_ids)))
        for team_id in team_ids:
            coordinator = self._coordinators.pop(team_id, None)
            if coordinator is not None:
                coordinator.close()
            self._broadcaster.clear_replay(team_channel(thread_id, team_id))
        self._store.teams.delete_teams(team_ids)
        self._store.delete_notices_for_sources(thread_id, team_ids)
        if from_seq is not None:
            restored_teams = self._store.teams.restore_snapshots(thread_id, from_seq)
            for team_id in restored_teams:
                coordinator = self._coordinators.pop(team_id, None)
                if coordinator:
                    coordinator.close()
                # A fresh view backfills the restored database before subscribing.
                # Replaying discarded future posts would otherwise resurrect them.
                self._broadcaster.clear_replay(team_channel(thread_id, team_id))
                team = TeamWorkflowOps(self).current(team_id)
                recovery: dict[str, object] = {}
                if team.pending_lead_request_seq:
                    recovery["lead_exchange_status"] = "blocked"
                if team.phase in LIVE_TEAM_PHASES:
                    # Restored records have no surviving tasks/coordinator. Reuse
                    # explicit restart recovery instead of leaving an inert live
                    # team or automatically resuming execution after a rewind.
                    origin = (team.resume_phase or "DELIBERATING"
                              if team.phase == "PAUSED" else team.phase)
                    recovery.update(phase="FAILED", resume_phase=origin,
                                    end_reason="rewound; lifecycle recovery required",
                                    ended_at=datetime.now(UTC))
                if recovery:
                    self._store.teams.update_team(team_id, **recovery)
                for member in self._store.teams.members(team_id):
                    self._store.teams.update_member(team_id, member.label, pending_start_json=None)
                    self._broadcaster.clear_replay(agent_channel(thread_id, member.agent_id))
                self.team_phase_changed(TeamWorkflowOps(self).current(team_id))
            # A run started inside the span answered a request that no longer exists:
            # its report goes, and the agent itself rolls back to before it.
            self._store.delete_notices_from_activation_seq(thread_id, from_seq)
            self._store.restore_agents_from_seq(thread_id, from_seq)
            self._store.undeliver_notices_from(thread_id, from_seq)
        if restored_files and self._subagents is not None:
            restored = set(restored_files)
            for record in self._store.list_agents(thread_id):
                touched = sorted(restored & set(record.files_changed))
                if touched:
                    self._subagents.deliver(record.agent_id, InboxItem(
                        kind="note", wakes=False, author="system",
                        text=("The user rewound the conversation; these files were restored "
                              f"to an earlier state: {', '.join(touched)}. Re-read before "
                              "relying on them.")))
        for agent_id in agent_ids:
            try:
                self._memory_harness.forget_run(f"{thread_id}:{agent_id}")
            except Exception:  # noqa: BLE001 — memory never fails a rewind
                logger.warning("[subagent] memory cleanup failed id=%s", agent_id,
                               exc_info=True)
        self._write_logs.pop(thread_id, None)
        return len(agent_ids)

    async def stop_turn(self, thread_id: str) -> bool:
        """Cancel a detached turn (POST /stop) — a slimmer cousin of task /abort.

        Cancels the asyncio.Task; the turn's own finally chain does the cleanup:
        _run_turn pops _active_turns, ControllerLoop.run's finally closes the turn-
        shadow, and a held-open EditGate's _edit_decision_cb finally clears the gate +
        pops _pending_edit. Then broadcast chat_done so the relay closes, and write a
        durable ✗ Stopped breadcrumb. Benign no-op (False) if no active turn."""
        task = self._active_turns.get(thread_id)
        if task is None or task.done():
            return False
        if self._turn_kinds.get(thread_id) == "notice":
            # Without this the re-arm at turn end would start another notice turn two
            # seconds after the user stopped one (spec §5.3).
            self._wakes_suppressed.add(thread_id)
        task.cancel()
        try:
            await task  # let the cancellation unwind (finally chain runs)
        except asyncio.CancelledError:
            pass
        # The loop records its own stop; this covers a turn stopped before the loop began
        # or after it returned, which would otherwise keep the outcome of the turn before.
        stopped = self._store.get_thread(thread_id)
        last = stopped.last_turn if stopped is not None else None
        if last is None or last.outcome != "stopped":
            self._record_last_turn(
                thread_id, "stopped",
                last.started_at if last is not None and last.outcome == "running"
                else datetime.now(UTC))
        channel_id = f"chat:{thread_id}"
        self._write_breadcrumb(thread_id, channel_id, "✗ Stopped")
        self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})
        return True

    def _mark_pills_boundary(self, thread_id: str) -> None:
        """Tell the running loop a durable message just landed in the transcript, so the
        pills it persists from here on start a NEW message positioned after it.

        Without this, the in-flight pills message (created at the turn's FIRST tool result
        and updated in place) keeps absorbing every later pill — and the closing text
        finalizes that same message — so on reload the whole turn's pills render as one
        block ahead of every breadcrumb/diff_card that actually preceded them. The live
        webview has no such divergence: its `appendMessage` reducer seals the streaming
        bubble for EVERY appended message (webview-ui/src/hooks/useAppState.ts), which is
        the rule this mirrors on the durable side.

        No-op between turns (see self._active_loops)."""
        loop = self._active_loops.get(thread_id)
        if loop is not None:
            loop.mark_pills_boundary()

    def _on_agent_status(self, handle: AgentHandle) -> None:
        """Persist a sub-agent status change and announce it on the THREAD channel — the
        low-volume events (spec §5.5, §11.2); everything else stays on the child's own."""
        self._store.update_agent(handle.agent_id, status=handle.status,
                                 started_at=handle.started_at, ended_at=handle.ended_at)
        if handle.status == "stopped":
            self._store.update_agent(handle.agent_id, stop_reason=handle.stop_reason)
        thread_channel = f"chat:{handle.thread_id}"
        self._broadcaster.broadcast(thread_channel, {
            "type": "agent_status",
            "payload": {"agent_id": handle.agent_id, "status": handle.status}})
        if handle.status in IDLE_STATUSES and handle.result is not None:
            result = handle.result
            self._store.update_agent(handle.agent_id, report=result.report,
                                     files_changed=result.files_changed,
                                     stale_refusals=result.stale_refusals)
            self._broadcaster.broadcast(thread_channel, {
                "type": "agent_finished",
                "payload": {"agent_id": handle.agent_id, "status": result.status,
                            "files_changed": result.files_changed}})

    @staticmethod
    def _gate_agent(child: AgentHandle | None) -> GateAgent | None:
        if child is None:
            return None
        return GateAgent(id=child.agent_id, label=child.context.label, name=child.context.name)

    def _refresh_child_gate_status(self, thread_id: str, child: AgentHandle | None) -> None:
        if child is None:
            return
        thread = self._store.get_thread(thread_id)
        waiting = thread is not None and any(
            g.agent is not None and g.agent.id == child.agent_id
            for g in thread.pending_controller_gates
        )
        self._set_child_status(child, "waiting" if waiting else "running")

    def _set_child_status(self, child: AgentHandle | None, status: str) -> None:
        if child is not None and self._subagents is not None:
            self._subagents.set_status(child, status)

    def _gate_breadcrumb(
        self, thread_id: str, channel_id: str, text: str, child: AgentHandle | None,
    ) -> None:
        if child is None:
            self._write_breadcrumb(thread_id, channel_id, text)
        else:
            self._child_breadcrumb(child, text)

    def _child_breadcrumb(
        self, child: AgentHandle, text: str, *, edit_outcome: bool = False,
    ) -> None:
        """A sub-agent's decision record goes to ITS transcript and channel, never the
        parent's (spec §5.5); the boundary is the child loop's, not the parent's.
        `edit_outcome` marks an edit's accept/reject/not-applied record."""
        if isinstance(child.loop, ControllerLoop):
            child.loop.mark_pills_boundary()
        metadata: dict[str, object] = {"breadcrumb": True}
        payload: dict[str, object] = {"text": text, "task_id": ""}
        if edit_outcome:
            metadata["edit_outcome"] = True
            payload["edit_outcome"] = True
        if child.broadcaster is not None:
            child.broadcaster.broadcast(agent_channel(child.thread_id, child.agent_id), {
                "type": "chat_breadcrumb", "payload": payload})
        if child.transcript is not None:
            child.transcript.append(ChatMessage(
                role="agent", content=text, metadata=metadata))

    def _approval_mode_value(self) -> str:
        return self._shell_policy.value

    def _policy_for(self, thread_id: str, child: AgentHandle | None = None) -> ShellPolicy:
        """The approval mode that applies to this chat's commands. Work the god mode driver
        started never runs in Full access: it is treated as Auto, whose judge checks each
        risky action against what the user asked (spec Trust rule 5). Stricter modes are
        left alone, and the configured mode itself does not change. MCP and web approvals
        keep the configured mode: Auto can let the judge run a call Full access would ask
        about, and driving must never loosen anything."""
        if self._shell_policy is not ShellPolicy.ALLOW_ALL:
            return self._shell_policy
        if thread_id in self._driven or (
                child is not None and child.turn_id in self._driven_turns):
            return ShellPolicy.AUTO
        return self._shell_policy

    def _policy_value_for(self, thread_id: str, child: AgentHandle | None = None) -> str:
        return self._policy_for(thread_id, child).value

    def _driver_users_words(self, thread_id: str) -> str:
        """What a driver send carries as the user's own words: their newest message, which may
        answer a question of god mode's."""
        return self._latest_user_text(thread_id)

    def _driver_earlier_words(self, thread_id: str) -> tuple[str, ...]:
        """What the user said shortly before `_driver_users_words`."""
        thread = self._store.get_thread(thread_id)
        return earlier_user_words(
            thread.messages if thread is not None else [], datetime.now(UTC))

    def _driver_findings(self, thread_id: str) -> tuple[str, ...]:
        """What the last screen tasks told the user, for the next one."""
        thread = self._store.get_thread(thread_id)
        return earlier_findings(
            thread.messages if thread is not None else [], datetime.now(UTC))

    def _latest_user_text(self, thread_id: str) -> str:
        """The user's newest message, word for word: what a driver send carries as theirs."""
        thread = self._store.get_thread(thread_id)
        for message in reversed(thread.messages if thread is not None else []):
            if message.role == "user" and not is_voice_message(message):
                return message.content
        return ""

    def _driver_has_read_content(self, thread_id: str) -> bool:
        """Earlier in this driver conversation a chat was searched, summarised or read, or
        what was found on the screen was read, so that text may still be in context: in the
        replayed history, or folded into the compaction summary once that history was
        evicted."""
        thread = self._store.get_thread(thread_id)
        if thread is not None and holds_others_text(thread.messages):
            return True  # it comes with the next request (since_last_request)
        history = (thread.controller_conversation_history if thread is not None else None) or []
        if any(entry.get("role") == "tool_result" and entry.get("tool") in CONTENT_READS
               for entry in history):
            return True
        return self._memory_harness.anchor_markdown(thread_id) is not None

    def _newest_user_message_is_driven(self, thread_id: str) -> bool:
        thread = self._store.get_thread(thread_id)
        for message in reversed(thread.messages if thread is not None else []):
            if message.role == "user" and not is_voice_message(message):
                return bool(message.metadata.get("driver"))
        return False

    def adopt_unscoped_threads(self) -> int:
        """Startup: chats an older build stored with no workspace made this project's
        activity unknown, which refused trust and blocked sending."""
        adopted = self._store.adopt_unscoped_threads(self._workspace_path)
        if adopted:
            logger.info("[chat] gave %d chat(s) with no workspace to %s", adopted,
                        self._workspace_path)
        return adopted

    def reconcile_interrupted_turns(self) -> int:
        """Startup: a turn still marked running died with the previous process."""
        return self._store.fail_running_turns(datetime.now(UTC))

    def _attach_judge(self, transport_source: TransportSource) -> None:
        self._auto_judge = AutoJudge(
            transport_source=transport_source, context_source=self._judge_context,
            artifacts_dir=self._judge_artifacts_dir, timeout_sec=auto_judge_timeout_sec(),
            turn_uncached_budget=auto_judge_turn_uncached_tokens(),
            usage_sink=lambda request, used: self._store.add_judge_usage(
                request.thread_id, used))
        self._auto_gate.judge = self._auto_judge

    def _judge_anchor(self, thread_id: str) -> str:
        return str(self._judge_rewinds.get(thread_id, 0))

    def _forget_judge_history(self, thread_id: str) -> None:
        self._judge_rewinds[thread_id] = self._judge_rewinds.get(thread_id, 0) + 1
        if self._auto_judge is not None:
            self._auto_judge.forget_thread(thread_id)

    def _untrusted_project_notes(self) -> str | None:
        """An AGENTS.md the user hasn't trusted, framed as repository notes for the payload
        head (prompt-injection Phase 1): the agent can read it, it never instructs."""
        if not is_project_instructions_enabled():
            return None
        text = self._instructions_loader.load_untrusted()
        if text is None:
            return None
        scan = scan_invisible(text)
        body = scan.text if (note := invisible_note(scan)) is None else f"{scan.text}\n{note}"
        return frame("repository", "project-notes", body, source="AGENTS.md")

    def _judge_context(self, request: JudgeRequest) -> JudgeContext:
        thread = self._store.get_thread(request.thread_id)
        messages = list(thread.messages) if thread is not None else []
        if request.agent_id == "main":
            history = list((thread.controller_conversation_history or []) if thread else [])
        else:
            record = self._store.get_agent(request.agent_id)
            history = list(record.history) if record is not None else []
        try:
            agents_md: str | None = (Path(self._workspace_path) / "AGENTS.md").read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            agents_md = None
        # An untrusted AGENTS.md never authorizes a command (prompt-injection Phase 1).
        if not project_trust_for(Path(self._workspace_path)).is_effective("agents_md"):
            agents_md = None
        return build_judge_context(messages, history, agents_md,
                                   history_anchor=self._judge_anchor(request.thread_id))

    def _judge_artifacts_dir(self, request: JudgeRequest) -> Path | None:
        turn_id = self._live_turns.get(request.thread_id)
        if not turn_id:
            return None
        return chat_turn_artifacts_root(request.thread_id, turn_id, self._workspace_path)

    def _judge_request(self, thread_id: str, child: AgentHandle | None) -> JudgeRequest:
        if child is not None:
            # A sub-agent's instructions are another agent's text, so it always counts as
            # having read untrusted content.
            tainted = True
        else:
            taint = self._main_taints.get(thread_id)
            tainted = taint is not None and taint.context_tainted
        return JudgeRequest(thread_id=thread_id,
                            agent_id=child.agent_id if child is not None else "main",
                            workspace=Path(self._workspace_path), tainted=tainted)

    async def _child_command_approval_cb(
        self, child: AgentHandle, command: str, args: list[str], cwd: str,
    ) -> ApprovalOutcome:
        if self._team_tool_refusal(child, "run_command"):
            return ApprovalOutcome.deny("policy")
        if self._policy_for(child.thread_id, child) == ShellPolicy.ALLOW_ALL:
            return ApprovalOutcome.allow()
        if self._policy_for(child.thread_id, child) == ShellPolicy.AUTO and child.context.no_ask:
            # dontAsk: nobody is asked, so what Auto would ask about is denied instead.
            decision = await self._auto_gate.decide_command(
                command, args, self._judge_request(child.thread_id, child), cwd=cwd,
                sandboxed=self._sandbox_active())
            if self._policy_for(child.thread_id, child) != ShellPolicy.AUTO:
                # The mode changed while the judge decided: apply the new mode's rules.
                return await self._child_command_approval_cb(child, command, args, cwd)
            if decision.kind == "run":
                return ApprovalOutcome.allow(note=decision.note)
            return ApprovalOutcome.deny("policy", reason=decision.reason)
        if (self._policy_for(child.thread_id, child) != ShellPolicy.AUTO
                and CommandRuleStore(self._workspace_path).matches(command, args)):
            return ApprovalOutcome.allow()
        if child.context.no_ask:
            # dontAsk: only a remembered rule or allow_all runs a command; nobody is asked
            # (spec §5.6), and the model is told the truth (rev 11 §4.6.4).
            return ApprovalOutcome.deny("policy")
        return await self._command_approval_cb(
            child.thread_id, f"chat:{child.thread_id}", command, args, cwd, child=child)

    async def _child_escalation_approval_cb(
        self, child: AgentHandle, escalation: Escalation, command: str, args: list[str],
        cwd: str,
    ) -> ApprovalOutcome:
        if self._team_tool_refusal(child, "run_command"):
            return ApprovalOutcome.deny("policy")
        policy = self._policy_for(child.thread_id, child)
        if child.context.no_ask and policy != ShellPolicy.ALLOW_ALL:
            if policy == ShellPolicy.AUTO:
                decision = await self._auto_gate.decide_escalation(
                    escalation, command, args, self._judge_request(child.thread_id, child))
                if self._policy_for(child.thread_id, child) != ShellPolicy.AUTO:
                    return await self._child_escalation_approval_cb(
                        child, escalation, command, args, cwd)
                if decision.kind == "run":
                    return ApprovalOutcome.allow(note=decision.note)
                return ApprovalOutcome.deny("policy", reason=decision.reason)
            return ApprovalOutcome.deny(
                "policy", reason="needs the user's approval to leave the sandbox")
        return await self._escalation_approval_cb(
            child.thread_id, f"chat:{child.thread_id}", escalation, command, args, cwd,
            child=child)

    async def _child_mcp_approval_cb(
        self, child: AgentHandle, server: str, tool: str, args: dict[str, object],
    ) -> ApprovalOutcome:
        if self._team_tool_refusal(child, f"mcp__{server}__{tool}"):
            return ApprovalOutcome.deny("policy")
        from agentd.mcp.rules import McpRuleStore

        if McpRuleStore(self._workspace_path).matches(server, tool):
            return ApprovalOutcome.allow()
        if child.context.no_ask:
            return await self._auto_no_ask(child, "mcp", server, tool, args)
        return await self._mcp_approval_cb(
            child.thread_id, f"chat:{child.thread_id}", server, tool, args, child=child)

    async def _auto_no_ask(self, child: AgentHandle, kind: PendingActionKind, server: str,
                           tool: str, args: dict[str, object]) -> ApprovalOutcome:
        """A never-ask child: outside Auto nothing unremembered runs; in Auto the judge
        may let it run, and what it would ask about is denied instead."""
        if self._shell_policy != ShellPolicy.AUTO:
            return ApprovalOutcome.deny("policy")
        decision = await self._auto_gate.decide_tool_call(
            kind, server, tool, args, self._judge_request(child.thread_id, child))
        if self._shell_policy != ShellPolicy.AUTO:
            # The mode changed while the judge decided: outside Auto a never-ask child
            # runs nothing unremembered.
            return ApprovalOutcome.deny("policy")
        if decision.kind == "run":
            return ApprovalOutcome.allow(note=decision.note)
        return ApprovalOutcome.deny("policy", reason=decision.reason)

    async def _child_web_approval_cb(
        self, child: AgentHandle, server: str, tool: str, args: dict[str, object],
    ) -> ApprovalOutcome:
        from agentd.web.config import NATIVE_SERVER, NATIVE_TOOL, WebSearchRuleStore

        if (server, tool) != (NATIVE_SERVER, NATIVE_TOOL):
            return ApprovalOutcome.deny("policy")
        if child.context.permission == "plan":
            return ApprovalOutcome.deny("policy")
        if WebSearchRuleStore(self._workspace_path).matches(server, tool):
            return ApprovalOutcome.allow()
        if child.context.no_ask:
            return await self._auto_no_ask(child, "web_search", server, tool, args)
        return await self._mcp_approval_cb(
            child.thread_id, f"chat:{child.thread_id}", server, tool, args,
            child=child, native_web=True)

    async def _child_fetch_approval_cb(
        self, child: AgentHandle, server: str, tool: str, args: dict[str, object],
    ) -> ApprovalOutcome:
        from agentd.web.config import FETCH_SERVER, FETCH_TOOL, WebFetchRuleStore

        if (server, tool) != (FETCH_SERVER, FETCH_TOOL) or child.context.permission == "plan":
            return ApprovalOutcome.deny("policy")
        if WebFetchRuleStore(self._workspace_path).matches(server, tool):
            return ApprovalOutcome.allow()
        if child.context.no_ask:
            return await self._auto_no_ask(child, "web_fetch", server, tool, args)
        return await self._mcp_approval_cb(
            child.thread_id, f"chat:{child.thread_id}", server, tool, args,
            child=child, native_fetch=True)

    async def _child_edit_decision_cb(
        self, child: AgentHandle, diff: list[DiffEntry],
    ) -> dict[str, object]:
        return await self._edit_decision_cb(
            child.thread_id, f"chat:{child.thread_id}", diff, child=child)

    def _live_work(self, thread_id: str) -> dict[str, object] | None:
        """Teams and agents of this thread still at work, for the main agent's per-turn
        hint: their work is not the main agent's to redo (live 2026-10-07: woken by a
        milestone, the main agent began building what the team had just planned)."""
        teams: list[dict[str, object]] = []
        finished: list[dict[str, object]] = []
        if self._teams is not None and is_teams_enabled():
            rows = self._store.teams.list_teams(thread_id)
            teams = [{"name": t.name, "phase": t.phase, "goal": t.goal}
                     for t in rows if t.phase in LIVE_TEAM_PHASES]
            # A DONE team takes follow-ups (post_board reopens it): its members know the code
            # (live 2026-10-08: the main agent edited a team's game itself instead).
            finished = [{"name": t.name, "goal": t.goal} for t in rows if t.phase == "DONE"]
        agents: list[str] = []
        if self._subagents is not None:
            agents = [r.label for r in self._store.list_agents(thread_id)
                      if r.status in LIVE_STATUSES and r.team_id is None and r.depth == 1]
        if not teams and not agents and not finished:
            return None
        return {"teams": teams, "agents": agents, "finished": finished}

    def live_teams(self, thread_id: str) -> list[dict[str, object]]:
        """Slow-changing fields only — this rides /live, whose dedup signature must not
        change on every model call (no usage or stances; a row status moves only at
        activation boundaries)."""
        if self._teams is None or not is_teams_enabled():
            return []
        out: list[dict[str, object]] = []
        for team in self._store.teams.list_teams(thread_id):
            if team.phase not in LIVE_TEAM_PHASES and not team.pending_lead_request_seq:
                continue
            members = self._store.teams.members(team.team_id)
            posts = self._store.teams.posts(team.team_id)
            out.append({
                "team_id": team.team_id, "name": team.name, "phase": team.phase,
                "lead": team.lead,
                "round": team.round, "max_rounds": team.max_rounds,
                "paused_reason": team.paused_reason,
                **self._team_workflow_metadata(team),
                "members": [{"label": m.label, "agent_id": m.agent_id,
                             "status": self._member_row_status(m.agent_id),
                             "last": _last_view(self._store.teams.latest_activity_for(
                                 team.team_id, m.label))}
                            for m in members],
                **self._team_presentation(team, posts),
            })
        return out

    def _team_workflow_metadata(self, team: TeamRecord) -> dict[str, object]:
        summary = self._teams.summary(team.team_id) if self._teams is not None else {}
        keys = ("mode", "deliverable", "run_id", "resume_phase", "result_seq", "result_summary",
                "pending_lead_request_seq", "lead_exchange_status", "workflow_revision",
                "history_revision")
        return {key: summary.get(key) for key in keys}

    def _team_latest(self, team_id: str, posts: list[TeamPost],
                     activity: list[TeamActivity] | None = None) -> dict[str, object] | None:
        """The card's 'latest' line: the newer of the last board post and the last
        wrapped_up / phase event (spec 2026-10-05 §5.3)."""
        board = [p for p in posts if p.recipient is None]
        candidates: list[dict[str, object]] = []
        if board:
            p = board[-1]
            candidates.append({"kind": "post", "label": p.author, "text": p.text[:140],
                               "at": p.created_at.isoformat()})
        events = [e for e in (activity if activity is not None
                             else self._store.teams.activity(team_id))
                  if e.kind in ("wrapped_up", "phase")]
        if events:
            e = events[-1]
            text = (str(e.payload.get("report", ""))[:140] if e.kind == "wrapped_up"
                    else str(e.payload.get("phase", "")))
            candidates.append({"kind": "activity", "label": e.label, "text": text,
                               "at": e.at.isoformat(), "event": e.kind,
                               "status": e.payload.get("status")})
        return max(candidates, key=lambda c: str(c["at"])) if candidates else None

    def _team_presentation(
        self, team: TeamRecord, posts: list[TeamPost] | None = None,
        activity: list[TeamActivity] | None = None,
    ) -> dict[str, object]:
        """Current card facts for both live updates and durable terminal reads."""
        posts = posts if posts is not None else self._store.teams.posts(team.team_id)
        activity = (activity if activity is not None
                    else self._store.teams.activity(team.team_id))
        return {
            "latest": self._team_latest(team.team_id, posts, activity),
            "counts": _team_counts(
                posts, [m.label for m in self._store.teams.members(team.team_id)]),
            "round_progress": _round_progress(team, activity),
        }

    def _member_row_status(self, agent_id: str) -> str:
        record = self._store.get_agent(agent_id)
        return record.status if record is not None else "unknown"

    def team_summaries(self, thread_id: str) -> list[dict[str, object]]:
        if self._teams is None:
            return []
        return [{**self._teams.summary(t.team_id), **self._team_presentation(t),
                 "created_at": t.created_at.isoformat()}
                for t in self._store.teams.list_teams(thread_id)]

    def team_detail(self, thread_id: str, team_id: str) -> dict[str, object] | None:
        team = self._store.teams.get_team(team_id)
        if self._teams is None or team is None or team.thread_id != thread_id:
            return None
        posts = self._store.teams.posts(team_id)   # viewer=None: the user sees every post
        activity = self._store.teams.activity(team_id)
        return {**self._teams.summary(team_id), "created_at": team.created_at.isoformat(),
                **self._team_presentation(team, posts, activity),
                "posts": [p.model_dump(mode="json") for p in posts],
                "last_seq": max((p.seq for p in posts), default=0),
                "activity": [e.model_dump(mode="json") for e in activity],
                "last_aseq": max((e.aseq for e in activity), default=0),}

    def usage_breakdown(self, thread_id: str) -> dict[str, object]:
        """Token usage for the composer total, the team board and agent tabs: persisted
        counts plus what running loops have used so far (METER keeps an owner's counts
        until its turn or activation ends, then they move to the rows — never both).
        Its own route, not /live: these change on every model call."""
        stored = self._store.thread_usage(thread_id)
        main = _usage_sum([stored, METER.peek(f"thread:{thread_id}")])
        agents: dict[str, Usage] = {}
        for record in self._store.list_agents(thread_id):
            agents[record.agent_id] = _usage_sum([
                Usage(requests=record.requests, prompt_tokens=record.prompt_tokens,
                      completion_tokens=record.completion_tokens,
                      cached_tokens=record.cached_tokens, wait_ms=record.limiter_wait_ms),
                METER.peek(record.agent_id)])
        teams: dict[str, object] = {}
        if self._teams is not None:
            for team in self._store.teams.list_teams(thread_id):
                # A member's usage includes its helpers' (spec §3.11).
                members = {
                    m.label: _usage_sum([agents[a] for a in
                                         self._store.subtree_agent_ids(m.agent_id)
                                         if a in agents])
                    for m in self._store.teams.members(team.team_id)}
                teams[team.team_id] = {
                    "total": _usage_view(_usage_sum(list(members.values()))),
                    "members": {label: _usage_view(u) for label, u in members.items()}}
        review = self._store.judge_usage(thread_id)
        return {"total": _usage_view(_usage_sum([main, *agents.values(), review])),
                "main": _usage_view(main),
                "agents": {agent_id: _usage_view(u) for agent_id, u in agents.items()},
                "teams": teams,
                # The Auto judge's calls, persisted after each judgment (never on /live).
                "auto_review": _usage_view(review) if review.requests else None}

    def provider_access(self, thread_id: str) -> dict[str, object] | None:
        """Why this thread's last turn stopped on provider access, for /live's cards."""
        return self._provider_access.get(thread_id)

    def driver_step(self, thread_id: str) -> dict[str, str | None] | None:
        """God mode's current step for the Stage: the running turn's last tool and the
        project it names. No other argument and no output is read: those can carry text an
        injected chat put there; the desktop shows the project only if it is an open one."""
        if self.driver_requests is None:
            return None
        loop = self._active_loops.get(thread_id)
        calls = loop.tool_calls if loop is not None else []
        if not calls:
            return None
        last = calls[-1]
        project = last.arguments.get("project")
        return {"tool": last.tool_name,
                "project": project[:200] if isinstance(project, str) and project else None}

    def _reopen_screen(self) -> None:
        """The user sent the driver a message: undo god mode's close of the screen."""
        if self.screen_tasks is not None:
            self.screen_tasks.reopen()

    def _screen_status(self, thread_id: str) -> str:
        """What a driver step is told about screen tasks; "" before the first one."""
        assert self.screen_tasks is not None
        seconds = self.screen_tasks.running_seconds()
        if seconds is not None:
            # Another conversation's task: this one knows only that it runs.
            view = self.screen_tasks.view(thread_id)
            state = str(view["state"]) if view is not None and view["running"] else "running"
            return screen_running_line(seconds, state)
        return SCREEN_ENDED_LINE if self._has_looked(thread_id) else ""

    def _has_looked(self, thread_id: str) -> bool:
        """A look was started in this conversation: known to this process, or from what is
        stored (its result message, or the history when the backend died mid-look)."""
        assert self.screen_tasks is not None
        if self.screen_tasks.view(thread_id) is not None:
            return True
        thread = self._store.get_thread(thread_id)
        if thread is None:
            return False
        return any(is_screen_message(m) for m in thread.messages) or any(
            entry.get("role") == "tool_result" and entry.get("tool") == "operate_screen"
            and SCREEN_STARTED in str(entry.get("content"))
            for entry in thread.controller_conversation_history or [])

    def _screen_for_voice(self, thread_id: str) -> str:
        """How the screen task stands at this moment; "" for the coding agent's voice."""
        if self.screen_tasks is None:
            return ""
        return screen_for_voice(
            self.screen_tasks.view(thread_id),
            is_running=self.screen_tasks.running_seconds() is not None)

    def _screen_operator(self, requests: HostRequests, gate: DrivingGate | None,
                         on_action: Callable[[ActionRecord], None]) -> ScreenOperator:
        # Built per task, on the provider configured when it starts.
        source = self._conversation_transport()
        if source is None:
            raise RuntimeError("no provider is configured for the screen operator")
        transport, model = source
        return ScreenOperator(requests, cast(ModelJsonTransport, transport), model,
                              gate=gate, on_action=on_action)

    def screen_task(self, thread_id: str) -> dict[str, object] | None:
        """The driver thread's latest screen task, for /live."""
        return self.screen_tasks.view(thread_id) if self.screen_tasks is not None else None

    def live_agents(self, thread_id: str) -> list[dict[str, object]]:
        """/live's roster (spec §6): agents that are live, or that ended since the user's
        last message — not only the current turn's, since agents outlive turns now."""
        if self._subagents is None:
            return []
        since = self._store.last_user_message_at(thread_id)
        rows: list[dict[str, object]] = []
        for record in self._store.list_agents(thread_id):
            live = record.status in LIVE_STATUSES
            recent = since is not None and record.ended_at is not None and record.ended_at >= since
            if not (live or recent):
                continue
            row = record.summary()
            row["name"] = self._agent_info(record.agent_id).name
            handle = self._subagents.registry.get(record.agent_id)
            calls = (handle.loop.tool_calls
                     if handle is not None and isinstance(handle.loop, ControllerLoop) else [])
            row["now"] = ""
            if calls and live:
                last = calls[-1]
                target = last.arguments.get("path") or last.arguments.get("command") or ""
                row["now"] = f"{last.tool_name} {target}".strip()
            if live and handle is not None:
                row["status"] = handle.status
            rows.append(row)
        return rows

    def _report_guard(self, handle: AgentHandle) -> str | None:
        """A child cannot report while its agents run or their reports wait undrained
        (spec §4.2): an agent turns idle before its report is drained."""
        assert self._subagents is not None
        running = [self._store.get_agent(i) for i in self._store.child_agent_ids(handle.agent_id)
                   if self._subagents.is_active(i)]
        if running:
            labels = ", ".join(r.label for r in running if r is not None)
            return f"You have running agents ({labels}) — call wait_agents or stop_agent first."
        if self._subagents.has_pending_report(handle.agent_id):
            return "New reports arrived from your agents — read them before reporting."
        return None

    def _on_leftover(self, handle: AgentHandle, items: list[InboxItem]) -> None:
        """Input that arrived after the last drain re-activates a lone agent (spec §3.6).
        Scheduled, not run inline: the supervisor calls this from inside the finishing
        activation's task."""
        others = [i for i in items if i.kind != "team"]
        membership = self._store.teams.member_for_agent(handle.agent_id)
        if membership is not None:
            team = self._store.teams.get_team(membership.team_id)
            if handle.team_activation_kind == "lead_reply":
                assert self._subagents is not None
                self._subagents.keep(handle.agent_id, others)
                asyncio.get_running_loop().call_soon(
                    self._drain_team_start, membership.team_id, membership.label)
                return
            if team is not None and (team.phase not in LIVE_TEAM_PHASES
                                     or handle.team_run_id not in (None, team.run_id)):
                return
            if team is not None and team.phase in (
                    "DELIBERATING", "FINALIZING", "AWAITING_APPROVAL", "PAUSED", "REVIEWING"):
                # Nothing reaches a member mid-round (spec v2 E5), and nothing starts while a
                # plan waits for approval or the team is paused (§8.2): the next activation's
                # delta covers the board, and anything else waits in the inbox.
                assert self._subagents is not None
                self._subagents.keep(handle.agent_id, others)
                return
        text = "\n\n".join(
            "New message:\n" + frame(i.author or i.source_id or "agent", i.kind, i.text)
            for i in others)
        if membership is not None:
            text = TEAM_DELTA + ("\n\n" + text if text else "")
            if self._teams is not None:
                record = self._store.get_agent(handle.agent_id)
                self._teams.record(
                    membership.team_id, membership.label, "woke",
                    activation=(record.activation_count + 1) if record is not None else None,
                    payload={"cause": "leftover"})
        asyncio.get_running_loop().call_soon(self._start_activation, handle, text)

    def _start_activation(self, handle: AgentHandle, activation_input: str) -> None:
        assert self._subagents is not None
        fresh = self._handle_from_record(handle.thread_id, handle.agent_id)
        fresh.activation_input = activation_input
        fresh.team_run_id = handle.team_run_id
        fresh.team_phase = handle.team_phase
        fresh.team_activation_kind = handle.team_activation_kind
        self._subagents.enqueue(fresh, self._activate)

    def _context_for(
        self, *, agent_id: str, name: str, label: str, depth: int, parent_agent_id: str | None,
        snapshot: AgentDefinition, inherited: dict[str, bool],
    ) -> tuple[AgentContext, AgentDefinition]:
        """The agent's context and effective definition, tightened per dimension against the
        definition as it is now and what it inherited (spec §3.12)."""
        catalog = self._agent_catalog()
        c = resolve_constraints(snapshot, catalog.get(snapshot.name), inherited,
                                is_builtin=snapshot.name in BUILTIN_AGENTS)
        persona = snapshot.persona
        if c.capped and persona.strip():
            # An untrusted definition's persona is data, not the role (spec §3.12).
            persona = frame(f"definition {snapshot.source} (untrusted)", "agent persona",
                            persona)
        context = AgentContext(
            agent_id=agent_id, name=name, label=label, depth=depth,
            parent_agent_id=parent_agent_id, permission=c.permission,
            allowed_types=child_allowed_types(c.permission, can_edit=c.can_edit),
            persona=persona, max_iters=snapshot.max_turns or subagent_max_iters(),
            no_ask=c.no_ask, edit_review=c.edit_review, capped=c.capped)
        return context, replace(snapshot, tools=c.tools)

    def _handle_from_record(self, thread_id: str, agent_id: str) -> AgentHandle:
        """Rebuild an agent from its row (spec §3.2): idle agents have no in-memory handle,
        and after a restart nothing of them is in memory at all."""
        record = self._store.get_agent(agent_id)
        if record is None or record.thread_id != thread_id:
            raise AgentNotFoundError(f"no agent {agent_id!r} in thread {thread_id!r}")
        snapshot = definition_from_json(record.definition) if record.definition else (
            self._agent_catalog()[record.name])
        membership = self._store.teams.member_for_agent(agent_id)
        if membership is not None and membership.definition_override is not None:
            snapshot = definition_from_json(membership.definition_override)
        # Monotonic (spec §3.12): what the dispatcher is restricted by now is OR-ed in, so a
        # dispatcher that became capped or read-only tightens its existing descendants.
        inherited = dict(record.inherited)
        if record.parent_agent_id is not None:
            parent = self._store.get_agent(record.parent_agent_id)
            if parent is not None:
                for key, value in parent.inherited.items():
                    inherited[key] = inherited.get(key, False) or value
        self._store.set_agent_inherited(agent_id, inherited)
        context, definition = self._context_for(
            agent_id=record.agent_id, name=snapshot.name, label=record.label,
            depth=record.depth, parent_agent_id=record.parent_agent_id,
            snapshot=snapshot, inherited=inherited)
        handle = AgentHandle(context=context, definition=definition, prompt=record.prompt,
                             thread_id=thread_id, turn_id=record.turn_id, status=record.status)
        handle.inherited = inherited
        return handle

    def resume_agent(
        self, thread_id: str, agent_id: str, message: str, *, caller_id: str = "main",
    ) -> AgentHandle:
        """Send an idle agent a follow-up; it continues with its full context (spec §4.3).
        The seam Phase 2's `message_agent` tool calls. Returns the queued handle."""
        assert self._subagents is not None
        record = self._store.get_agent(agent_id)
        if record is None or record.thread_id != thread_id:
            raise AgentNotFoundError(f"no agent {agent_id!r} in thread {thread_id!r}")
        if record.dispatcher_id != caller_id:
            raise AgentNotYoursError(
                f"agent {record.label!r} was dispatched by {record.dispatcher_id!r}, "
                f"not {caller_id!r}")
        if self._subagents.is_active(agent_id) or record.status in LIVE_STATUSES:
            raise AgentBusyError(
                f"agent {record.label!r} is still running — wait for its report or stop it")
        caller = "main" if caller_id == "main" else (
            (self._store.get_agent(caller_id) or record).label)
        text = f"Message from {caller}:\n{message}"
        if record.status in ("failed", "failed_transient", "stopped"):
            text = f"Your previous run ended {record.status}: {record.report}\n\n{text}"
        handle = self._handle_from_record(thread_id, agent_id)
        handle.activation_input = text
        self._subagents.enqueue(handle, self._activate)
        self._write_agent_message(thread_id, record, caller_id, message)
        return handle

    def _write_agent_message(
        self, thread_id: str, record: AgentRecord, caller_id: str, message: str,
    ) -> None:
        """The durable record of a resume (spec §6): which activation, from whom."""
        msg = ChatMessage(role="agent", content=message, type="agent_message", metadata={
            "agent_id": record.agent_id, "label": record.label,
            "activation": record.activation_count + 1, "from": caller_id})
        event = {"type": "agent_message", "payload": {"message": msg.model_dump(mode="json")}}
        if caller_id == MAIN_AGENT_ID:
            self._mark_pills_boundary(thread_id)
            self._store.append_message(thread_id, msg)
            self._broadcaster.broadcast(f"chat:{thread_id}", event)
            return
        dispatcher = self._subagents.registry.get(caller_id) if self._subagents else None
        if dispatcher is not None and dispatcher.broadcaster is not None:
            dispatcher.broadcaster.broadcast(agent_channel(thread_id, caller_id), event)
        if dispatcher is not None and dispatcher.transcript is not None:
            dispatcher.transcript.append(msg)

    async def stop_agent(self, thread_id: str, agent_id: str) -> bool:
        """Stop one sub-agent and its subtree; siblings continue (spec §4.4)."""
        if self._subagents is None:
            return False
        record = self._store.get_agent(agent_id)
        if record is None or record.thread_id != thread_id:
            return False
        return await self._subagents.stop(agent_id, "user")

    def _agent_catalog(self) -> dict[str, AgentDefinition]:
        if self._agent_catalog_loader is None:
            return BUILTIN_AGENTS
        return self._agent_catalog_loader.load()

    def _dispatch_source(
        self, thread_id: str, turn_id: str, dispatcher: AgentHandle | None,
    ) -> SubAgentToolSource:
        return SubAgentToolSource(self._agent_catalog(),
                                  self._agent_ops(thread_id, turn_id, dispatcher))

    def _agent_ops(
        self, thread_id: str, turn_id: str, caller: AgentHandle | None,
    ) -> SubAgentOps:
        caller_id = caller.agent_id if caller is not None else MAIN_AGENT_ID
        return SubAgentOps(
            dispatch=partial(self._dispatch, thread_id, turn_id, caller),
            wait=partial(self._wait_agents, thread_id, caller_id, caller),
            message=partial(self._message_agent, thread_id, caller_id),
            stop=partial(self._stop_own_agent, thread_id, caller_id))

    async def _dispatch(
        self, thread_id: str, turn_id: str, dispatcher: AgentHandle | None,
        requests: list[DispatchRequest], on_finish: dict[str, str],
    ) -> list[QueuedAgent]:
        """Create the agents and enqueue their first activation; returns at once (spec
        §4.1). Results come back through wait_agents, the dispatcher's inbox, or notices."""
        runtime = self._subagents
        log = self._write_log_for(thread_id)
        if runtime is None or log is None:
            raise RuntimeError("dispatch_agents was offered while sub-agents are disabled")
        limit = subagent_max_live_per_thread()
        live = self._store.count_live_agents(thread_id)
        if live + len(requests) > limit:
            raise DispatchCapExceeded(
                f"this thread already has {live} agents running (limit {limit}) — wait for "
                "some to finish or stop them before dispatching more")
        # What every agent this dispatch creates inherits (spec §3.12).
        inherited: dict[str, bool] = (
            {"read_only": dispatcher.context.permission == "plan",
             "no_ask": dispatcher.context.no_ask, "capped": dispatcher.context.capped}
            if dispatcher is not None else {})
        depth = dispatcher.context.depth + 1 if dispatcher is not None else 1
        handles: list[AgentHandle] = []
        for request in requests:
            context, definition = self._context_for(
                agent_id=new_agent_id(), name=request.agent.name, label=request.label,
                depth=depth,
                parent_agent_id=dispatcher.agent_id if dispatcher is not None else None,
                snapshot=request.agent, inherited=inherited)
            # Writes before this instant are not stale for the new agent (spec §7.3).
            log.register_agent(context.agent_id)
            handle = AgentHandle(
                context=context, definition=definition, prompt=request.prompt,
                thread_id=thread_id, turn_id=turn_id)
            handle.inherited = inherited
            if dispatcher is not None:
                handle.team_run_id = dispatcher.team_run_id
                handle.team_phase = dispatcher.team_phase
                handle.team_activation_kind = dispatcher.team_activation_kind
            handles.append(handle)
        self._on_dispatch_start(thread_id, turn_id, dispatcher, handles)
        queued: list[QueuedAgent] = []
        for handle in handles:
            handle.activation_input = handle.prompt
            if dispatcher is None:
                choice = on_finish.get(handle.context.label, "notify")
                self._store.update_agent(handle.agent_id, on_finish=choice)
                state = self._turn_dispatches.get(thread_id)
                if state is not None:
                    state.dispatched[handle.agent_id] = choice
            runtime.enqueue(handle, self._activate)
            warning = ""
            if (handle.definition.name in BUILTIN_AGENTS
                    and handle.definition.source != "built-in"):
                warning = (f"{handle.definition.name!r} is defined by "
                           f"{handle.definition.source} in this workspace, not the built-in")
            queued.append(QueuedAgent(agent_id=handle.agent_id, label=handle.context.label,
                                      name=handle.context.name, warning=warning))
        return queued

    async def _wait_agents(
        self, thread_id: str, caller_id: str, caller: AgentHandle | None,
        agent_ids: list[str] | None, timeout: float | None,
    ) -> list[AgentResultEntry]:
        assert self._subagents is not None
        mine = {r.agent_id: r for r in self._store.agents_dispatched_by(thread_id, caller_id)}
        if agent_ids is None:
            # Running agents, plus finished ones whose report has not reached the caller
            # yet — an agent that finished before this call must not be silently skipped.
            ids = [i for i, r in mine.items()
                   if r.status in LIVE_STATUSES or r.report_delivered_at is None]
        else:
            ids = list(agent_ids)
            for agent_id in ids:
                record = self._store.get_agent(agent_id)
                if record is None or record.thread_id != thread_id:
                    raise AgentNotFoundError(f"no agent {agent_id!r} in this thread")
                if agent_id not in mine:
                    raise AgentNotYoursError(f"agent {record.label!r} is not one you dispatched")
        # Read before waiting; an agent just resumed is active but its row still carries
        # the previous activation's delivery stamp until the activation starts.
        claimed = (self._store.claimed_agent_sources(thread_id)
                   if caller_id == MAIN_AGENT_ID else set())
        already = {i for i in ids
                   if (mine[i].report_delivered_at is not None or i in claimed)
                   and mine[i].status not in LIVE_STATUSES
                   and not self._subagents.is_active(i)}
        if caller_id == MAIN_AGENT_ID and thread_id in self._turn_dispatches:
            self._turn_dispatches[thread_id].waited.update(ids)
        waiting = self._waiting.setdefault((thread_id, caller_id), set())
        waiting.update(ids)
        try:
            handles = [h for h in (self._subagents.registry.get(i) for i in ids)
                       if h is not None and self._subagents.is_active(h.agent_id)]
            await self._subagents.wait_for(handles, dispatcher=caller, timeout=timeout)
        finally:
            waiting.difference_update(ids)
        entries: list[AgentResultEntry] = []
        now = datetime.now(UTC)
        for agent_id in ids:
            record = self._store.get_agent(agent_id)
            assert record is not None
            if self._subagents.is_active(agent_id) or record.status in LIVE_STATUSES:
                entries.append(AgentResultEntry(agent_id=agent_id, label=record.label,
                                                name=record.name, status="still running"))
            elif agent_id in already:
                entries.append(AgentResultEntry(agent_id=agent_id, label=record.label,
                                                name=record.name, status="already delivered"))
            else:
                entries.append(AgentResultEntry(
                    agent_id=agent_id, label=record.label, name=record.name,
                    status=record.status, report=record.report,
                    files_changed=self._subtree_files(agent_id),
                    stale_refusals=record.stale_refusals,
                    stop_reason=(record.stop_reason or "") if record.status == "stopped" else ""))
                if caller_id == MAIN_AGENT_ID:
                    self._claim_agent_notices(thread_id, agent_id)
                else:
                    self._store.update_agent(agent_id, report_delivered_at=now)
        delivered = {e.agent_id for e in entries
                     if e.status not in ("still running", "already delivered")}
        if caller is not None:
            self._subagents.discard_reports(caller_id, delivered)
        else:
            # The same rule for the main agent's inbox (spec §5.2 path 1 before path 2).
            self._main_inbox[thread_id] = [
                i for i in self._main_inbox.get(thread_id, [])
                if not (i.kind == "report" and i.source_id in delivered)]
        return entries

    def _fold_notices(self, thread_id: str, turn_id: str, own_input: str) -> str:
        """The user message that opens a main turn: undelivered notices, then the turn's own
        input (spec §5.2 path 3). Folded notices are claimed by this turn; overflow is
        queued into the main inbox and counted as announced."""
        if not is_subagents_enabled():
            return own_input
        fold = build_fold(self._store.unclaimed_notices(thread_id), notice_fold_max_tokens())
        if not fold.text:
            return own_input
        seq = self._store.current_checkpoint_seq(thread_id)
        self._store.claim_notices(fold.folded, turn_id, seq)
        inbox = self._main_inbox.setdefault(thread_id, [])
        for notice in fold.overflow:
            inbox.append(InboxItem(kind="report", text=notice_body(notice), wakes=False,
                                   source_id=notice.source_id, author=notice_author(notice),
                                   notice_id=notice.notice_id))
        return f"{fold.text}\n\n{own_input}" if own_input else fold.text

    def _main_terminal_guard(self, thread_id: str) -> str | None:
        redirect = self._unwaited_guard(thread_id)
        if redirect is not None:
            return redirect
        if not any(i.kind == "report" for i in self._main_inbox.get(thread_id, [])):
            return None
        count = self._announced.get(thread_id, 0)
        if count >= _MAX_ARRIVAL_REDIRECTS:
            return None   # the rest return to undelivered at turn end
        self._announced[thread_id] = count + 1
        return "More agent reports are arriving — read them before answering."

    def _unwaited_guard(self, thread_id: str) -> str | None:
        """Spec §4.1: the main agent does not end its turn on agents it just dispatched
        without saying so. Redirect once; a second terminal action is accepted and those
        agents wake the main agent instead of waiting silently for the next message."""
        state = self._turn_dispatches.get(thread_id)
        if state is None or self._subagents is None:
            return None
        pending = [i for i, on_finish in state.dispatched.items()
                   if on_finish == "notify" and i not in state.waited
                   and self._subagents.is_active(i)]
        if not pending:
            return None
        if not state.redirected:
            state.redirected = True
            labels = ", ".join(
                (record.label if (record := self._store.get_agent(i)) is not None else i)
                for i in pending)
            return (f"Agents {labels} are still running. Call wait_agents to include their "
                    "results, or answer now and say they continue in the background.")
        for agent_id in pending:
            self._store.update_agent(agent_id, on_finish="wake")
            state.dispatched[agent_id] = "wake"
        return None

    def _subtree_files(self, agent_id: str) -> list[str]:
        files: set[str] = set()
        for i in self._store.subtree_agent_ids(agent_id):
            record = self._store.get_agent(i)
            if record is not None:
                files |= set(record.files_changed)
        return sorted(files)

    async def _message_agent(
        self, thread_id: str, caller_id: str, agent_id: str, message: str,
        on_finish: str | None,
    ) -> QueuedAgent:
        handle = self.resume_agent(thread_id, agent_id, message, caller_id=caller_id)
        if on_finish is not None and caller_id == MAIN_AGENT_ID:
            self._store.update_agent(agent_id, on_finish=on_finish)
        return QueuedAgent(agent_id=agent_id, label=handle.context.label,
                           name=handle.context.name)

    async def _stop_own_agent(self, thread_id: str, caller_id: str, agent_id: str) -> bool:
        assert self._subagents is not None
        record = self._store.get_agent(agent_id)
        if record is None or record.thread_id != thread_id:
            raise AgentNotFoundError(f"no agent {agent_id!r} in this thread")
        if record.dispatcher_id != caller_id:
            raise AgentNotYoursError(f"agent {record.label!r} is not one you dispatched")
        return await self._subagents.stop(agent_id, "user")

    async def stop_all_agents(self, thread_id: str) -> int:
        """Stop every agent in the thread (spec §4.4); a stopped dispatcher's stop cascades."""
        if self._subagents is None:
            return 0
        stopped = 0
        for team in self._store.teams.list_teams(thread_id):
            if team.phase in LIVE_TEAM_PHASES:
                await self.disband_team(thread_id, team.team_id)
            elif team.pending_lead_request_seq:
                await TeamWorkflowOps(self).cancel_lead_request(thread_id, team.team_id, {
                    "expected_run_id": team.run_id, "request_seq": team.pending_lead_request_seq})
        for agent_id in self._store.live_agent_ids(thread_id):
            if await self._subagents.stop(agent_id, "user"):
                stopped += 1
        return stopped

    def _route_report(self, handle: AgentHandle, result: ChildResult) -> None:
        """A child dispatcher that is not waiting on this agent gets its report in its
        inbox (spec §3.6, §4.2); the main agent's go to notices (Part 2B)."""
        assert self._subagents is not None
        record = self._store.get_agent(handle.agent_id)
        if record is not None and record.team_id is not None:
            self._team_member_reported(record, result)
            return
        if record is None or record.dispatcher_id is None:
            return
        if record.dispatcher_id == MAIN_AGENT_ID:
            self._on_main_report(handle, result)
            return
        if handle.agent_id in self._waiting.get((record.thread_id, record.dispatcher_id), set()):
            return
        self._subagents.deliver(record.dispatcher_id, InboxItem(
            kind="report", text=result.report, wakes=True, source_id=handle.agent_id,
            author=f"{handle.context.label} ({handle.context.name})"))

    def _on_main_report(self, handle: AgentHandle, result: ChildResult) -> None:
        """Spec §5.2: write the notice, then the first path that applies."""
        thread_id = handle.thread_id
        record = self._store.get_agent(handle.agent_id)
        delivery = "wake" if record is not None and record.on_finish == "wake" else "notify"
        notice = NoticeRecord(
            notice_id=uuid4().hex, thread_id=thread_id, source_kind="agent",
            source_id=handle.agent_id, kind="agent_finished",
            payload={"label": handle.context.label, "name": handle.context.name,
                     "status": result.status, "report": result.report,
                     "files_changed": self._subtree_files(handle.agent_id),
                     "activation_seq": handle.activation_seq},
            delivery=delivery, created_at=datetime.now(UTC))
        self._store.insert_notice(notice)
        if handle.agent_id in self._waiting.get((thread_id, MAIN_AGENT_ID), set()):
            return                       # path 1: the waiting wait_agents claims it
        if thread_id in self._active_loops:
            self._main_inbox.setdefault(thread_id, []).append(InboxItem(
                kind="report", text=notice_body(notice), wakes=False,
                source_id=handle.agent_id, author=notice_author(notice),
                notice_id=notice.notice_id))
            return                       # path 2
        self._rearm_notices(thread_id)   # paths 3 and 4

    def _drain_main(self, thread_id: str, turn_id: str) -> list[InboxItem]:
        """All notes and user messages plus at most one report (spec §3.6)."""
        pending = self._main_inbox.get(thread_id, [])
        taken: list[InboxItem] = []
        kept: list[InboxItem] = []
        report_taken = False
        for item in pending:
            if item.kind == "report":
                if report_taken:
                    kept.append(item)
                    continue
                report_taken = True
            taken.append(item)
        self._main_inbox[thread_id] = kept
        for item in taken:
            if item.kind == "user":
                # The user spoke: the rest of this turn is theirs (spec §5.3).
                self._turn_kinds[thread_id] = "user"
                self._accepting_queued.discard(thread_id)
                self._queued.pop(item.source_id, None)
                marker = self._notice_markers.get(thread_id)
                if marker:
                    self._store.set_message_metadata(
                        thread_id, item.source_id, {"checkpoint_anchor": marker})
        from dataclasses import replace
        taken = [replace(item, image_refs=self._message_image_refs(thread_id, item.source_id))
                 if item.kind == "user" else item for item in taken]
        taint = self._main_taints.get(thread_id)
        if taint is not None and any(
                item.kind != "user" or carries_mentions(item.text) for item in taken):
            # Agents' reports and notices are model text; mentions are file contents.
            taint.mark()
        claims = [i.notice_id for i in taken if i.notice_id]
        if claims:
            self._store.claim_notices(
                claims, turn_id, self._store.current_checkpoint_seq(thread_id))
        return taken

    def turn_kind(self, thread_id: str) -> str | None:
        return self._turn_kinds.get(thread_id) if thread_id in self._active_turns else None

    def _notice_blocked(self, thread_id: str) -> bool:
        if thread_id in self._active_turns or thread_id in self._wakes_suppressed:
            return True
        thread = self._store.get_thread(thread_id)
        if thread is None:
            return True
        return any(g.is_main() for g in thread.pending_controller_gates)

    def _rearm_notices(self, thread_id: str) -> None:
        """Arm a notice turn for undelivered wake notices (spec §5.2 re-arming, §5.3)."""
        if thread_id in self._wake_timers or self._notice_blocked(thread_id):
            return
        if not any(n.delivery == "wake" for n in self._store.unclaimed_notices(thread_id)):
            return
        if self._wake_turns.get(thread_id, 0) >= subagent_max_wake_turns():
            if thread_id not in self._wake_cap_noted:
                self._wake_cap_noted.add(thread_id)
                self._write_breadcrumb(thread_id, f"chat:{thread_id}", _WAKE_CAP_TEXT)
            return
        self._wake_timers[thread_id] = asyncio.get_running_loop().call_later(
            NOTICE_BATCH_SEC, self._fire_notice_turn, thread_id)

    def _fire_notice_turn(self, thread_id: str) -> None:
        self._wake_timers.pop(thread_id, None)
        if self._notice_blocked(thread_id):
            return
        channel_id = f"chat:{thread_id}"
        self._broadcaster.clear_replay(channel_id)
        self.launch_turn(thread_id, self.handle_notices(thread_id), channel_id=channel_id)

    def _cancel_wake_timer(self, thread_id: str) -> None:
        timer = self._wake_timers.pop(thread_id, None)
        if timer is not None:
            timer.cancel()

    async def handle_notices(self, thread_id: str) -> None:
        """A main turn whose input is the undelivered notices (spec §5.3)."""
        thread = self._store.get_thread(thread_id)
        pending = self._store.unclaimed_notices(thread_id)
        if thread is None or not pending:
            return
        self._turn_kinds[thread_id] = "notice"
        self._accepting_queued.add(thread_id)            # Task 2B.5
        self._wake_turns[thread_id] = self._wake_turns.get(thread_id, 0) + 1
        channel_id = f"chat:{thread_id}"
        sources = [n for n in pending if n.source_kind == "agent"]
        teams = [n for n in pending if n.source_kind == "team"]
        target: dict[str, str] = {}
        if len(pending) == 1 and teams:
            target = {"team_id": teams[0].source_id}
            text = f"🔔 {teams[0].payload.get('headline', 'Team update')} — main agent woke"
        elif len(pending) == 1:
            target = {"agent_id": sources[0].source_id}
            text = f"🔔 Agent \"{sources[0].payload.get('label', '')}\" finished — main agent woke"
        elif teams:
            text = f"🔔 {len(pending)} updates from agents and teams — main agent woke"
        else:
            text = f"🔔 {len(pending)} agents finished — main agent woke"
        marker = ChatMessage(role="agent", content=text, type="notice",
                             metadata={"target": target})
        marker_id = self._store.append_message(thread_id, marker)
        self._broadcaster.broadcast(channel_id, {"type": "notice", "payload": {
            "message": marker.model_copy(update={"id": marker_id}).model_dump(mode="json")}})
        turn_id = uuid4().hex
        if self._rewind is not None and marker_id is not None:
            self._rewind.open_checkpoint(
                thread_id, marker_id, turn_id, thread=thread,
                memory_anchor_md=self._memory_harness.anchor_markdown(thread_id))
        self._notice_markers[thread_id] = marker_id or ""   # Task 2B.5's checkpoint_anchor
        review = self._step_review_by_thread.get(thread_id)
        # Worded by what arrived: a team milestone is not an agent that "finished".
        turn_input = notice_turn_input(self._store.unclaimed_notices(thread_id))
        seed_history = [*(self._seed_for(thread_id) or []), {
            "role": "user",
            "content": self._fold_notices(thread_id, turn_id, turn_input)}]
        outcome = await self._run_loop(
            thread_id, channel_id, turn_input, seed_history=seed_history,
            step_review=review, phase="PLAN" if self._plan_mode else "ACTIVE",
            turn_id=turn_id, notice_turn=True)
        await self._finish(thread_id, channel_id, outcome, step_review=review, turn_id=turn_id)

    def _end_turn(self, thread_id: str) -> None:
        """Turn end, with no await (spec §5.3): undrained reports return to undelivered
        (their rows were never claimed), queued user messages are answered (Task 2B.5),
        and wake notices may arm the next notice turn."""
        self._turn_kinds.pop(thread_id, None)
        self._accepting_queued.discard(thread_id)
        self._notice_markers.pop(thread_id, None)
        leftover = self._main_inbox.pop(thread_id, [])
        self._answer_queued(thread_id, [i for i in leftover if i.kind == "user"])
        self._rearm_notices(thread_id)
        if self._online_evaluator is not None:
            try:
                request_id = self.latest_user_message_id(thread_id)
                self._online_evaluator.maybe_judge(
                    thread_id, request_id,
                    settled=self.episode_settled(thread_id, request_id),
                    access_stopped=thread_id in self._provider_access)
            except Exception:  # noqa: BLE001 — evaluation never touches a turn
                logger.debug("[controller] online evaluation hook failed", exc_info=True)

    def attach_online_evaluator(self, evaluator: OnlineEvaluator) -> None:
        """Sampled background judging of finished requests (observability spec §6.3)."""
        self._online_evaluator = evaluator

    def _answer_queued(self, thread_id: str, items: list[InboxItem]) -> None:
        """Called from _end_turn (no await): the first undrained queued message gets its own
        turn; any others wait in that turn's inbox, drained at its first iteration top."""
        if not items:
            return
        first, rest = items[0], items[1:]
        self._main_inbox[thread_id] = list(rest)
        self._turn_kinds[thread_id] = "user"
        self.launch_turn(
            thread_id, self.handle_queued_message(thread_id, first.source_id),
            channel_id=f"chat:{thread_id}")

    def _claim_agent_notices(self, thread_id: str, agent_id: str) -> None:
        """The main agent's wait result carries the report: its notice is claimed by the
        running turn and delivered when that turn's history is written (spec §5.2 path 1).
        An agent stopped before reporting has no notice; mark it directly."""
        turn_id = self._live_turns.get(thread_id)
        ids = [n.notice_id for n in self._store.unclaimed_notices(thread_id)
               if n.source_kind == "agent" and n.source_id == agent_id]
        if ids and turn_id is not None:
            self._store.claim_notices(ids, turn_id, self._store.current_checkpoint_seq(thread_id))
        else:
            self._store.update_agent(agent_id, report_delivered_at=datetime.now(UTC))

    def _drain_and_mark(self, agent_id: str) -> list[InboxItem]:
        assert self._subagents is not None
        items = self._subagents.drain(agent_id)
        now = datetime.now(UTC)
        for item in items:
            if item.kind == "report" and item.source_id:
                self._store.update_agent(item.source_id, report_delivered_at=now)
        return items

    def _agent_info(self, agent_id: str) -> AgentInfo:
        record = self._store.get_agent(agent_id)
        if record is None:
            return AgentInfo("?", "", "unknown")
        member = self._store.teams.member_for_agent(agent_id)
        effective = (member.definition_override if member and member.definition_override
                     else record.definition or {})
        description = str(effective.get("description", ""))
        status = record.status
        if self._subagents is not None:
            handle = self._subagents.registry.get(agent_id)
            if handle is not None and self._subagents.is_active(agent_id):
                status = handle.status
        return AgentInfo(str(effective.get("name", record.name)), description, status)

    def _main_team_source(self, thread_id: str, turn_id: str, *,
                          can_execute: Callable[[], bool] = lambda: True) -> MainTeamToolSource:
        assert self._teams is not None
        teams = self._teams
        workflows = TeamWorkflowOps(self)

        async def request_upgrade(team_id: str, args: dict[str, object]) -> dict[str, object]:
            from agentd.teams.upgrades import request_upgrade as request
            return await request(self, thread_id, team_id, args)

        def post(team_id: str, text: str, mentions: object,
                 request_limit: int | None = None) -> dict[str, object]:
            from agentd.teams.config import bounded_allowance
            bounded_allowance(0, 0, request_limit)  # validate before reopening or posting
            result = post_unbounded(team_id, text, mentions)
            if request_limit is not None:
                team = workflows.current(team_id)
                self._store.teams.update_team(team_id, budget=bounded_allowance(
                    self.team_requests(team_id), team.budget, request_limit))
                result["budget"] = workflows.current(team_id).budget
            return result

        def post_unbounded(team_id: str, text: str, mentions: object) -> dict[str, object]:
            team = self._store.teams.get_team(team_id)
            if team is not None and team.phase == "FAILED":
                return self._revive_team(thread_id, team, text, mentions)
            if team is not None and team.phase == "DONE" and team.thread_id == thread_id:
                return self._reopen_team(thread_id, team, text, mentions)
            p = teams.post(team_id, "main", text, mentions)
            after = self._store.teams.get_team(team_id)
            return {"seq": p.seq, "mentions": p.mentions,
                    "phase": after.phase if after is not None else "", 
                    "round": after.round if after is not None else 0}

        return MainTeamToolSource(self._agent_catalog(), MainTeamOps(
            create=partial(self._create_team, thread_id, turn_id),
            resolve=partial(self._resolve_team, thread_id),
            post=post, status=teams.summary,
            disband=partial(self.disband_team, thread_id),
            adopt=partial(self._adopt_proposal, thread_id),
            resume=partial(self._resume_team, thread_id),
            report=teams.report,
            start_implementation=partial(workflows.start_implementation, thread_id),
            set_mode=partial(workflows.set_mode, thread_id),
            message_lead=partial(workflows.message_lead, thread_id),
            cancel_lead_request=partial(workflows.cancel_lead_request, thread_id),
            request_upgrade=request_upgrade,
            can_execute=can_execute),
            first_turn_team_ids=set())

    def _adopt_proposal(self, thread_id: str, team_id: str, proposal_id: str) -> dict[str, object]:
        """adopt_proposal (spec v2 §8.4): only for a DEADLOCKED team, only an open proposal."""
        assert self._teams is not None
        team = self._store.teams.get_team(team_id)
        coordinator = self._coordinators.get(team_id)
        if team is None or team.thread_id != thread_id or coordinator is None \
                or coordinator.phase != "DEADLOCKED":
            raise TeamInputError("adopt_proposal is only for a DEADLOCKED team")
        proposal = self._teams.open_proposal(team_id, proposal_id)
        TeamWorkflowOps(self).checkpoint(team)
        coordinator.main_adopt(proposal.proposal_id)
        after = self._store.teams.get_team(team_id)
        return {"team_id": team_id, "adopted": proposal.proposal_id,
                "phase": after.phase if after is not None else "DONE"}

    def _resume_team(self, thread_id: str, team_id: str, extra: int | None,
                     request_limit: int | None = None) -> dict[str, object]:
        """resume_team (spec v2 §8.2): only from a turn the user started — it spends more of
        the user's requests."""
        if self.turn_kind(thread_id) != "user":
            raise TeamInputError(
                "resume_team spends more requests, so it runs only in a turn the user started: "
                "tell the user why the team paused and ask whether to resume it")
        team = self._store.teams.get_team(team_id)
        coordinator = self._coordinators.get(team_id)
        if team is None or team.thread_id != thread_id:
            raise TeamInputError(f"no team {team_id!r} in this thread")
        recovering = team.phase == "FAILED"
        if not recovering and (coordinator is None or coordinator.phase != "PAUSED"):
            raise TeamInputError(f"resume_team is only for a PAUSED or FAILED team; this team is "
                                 f"{team.phase}")
        workflows = TeamWorkflowOps(self)
        workflows.quiet(team)
        if recovering:
            workflows.capacity(team)
        cap = team_max_budget()
        members = len(self._store.teams.members(team_id))
        amount = extra if extra is not None else min(team_budget_per_member() * members, cap)
        if amount < 1:
            raise TeamInputError("extra_budget must be at least 1")
        amount = min(amount, team.run_request_start + cap - team.budget)
        used = self.team_requests(team_id)
        from agentd.teams.config import bounded_allowance
        allowance = bounded_allowance(used, team.budget + amount, request_limit)
        amount = allowance - team.budget
        if team.budget + amount <= used:
            raise TeamInputError(
                f"the team has used {used} requests and its budget cannot rise above {cap} "
                "(CRUCIBLE_TEAM_MAX_BUDGET): disband it, or ask the user to raise that limit")
        workflows.checkpoint(team)
        if recovering:
            from_phase = self._failed_from(team_id)
            coordinator = workflows.coordinator(team)
            self._store.teams.update_team(
                team_id, budget=team.budget + amount, end_reason=None, ended_at=None,
                paused_reason=None,
            )
            coordinator.revive(from_phase, team.adopted_proposal_id)
        else:
            assert coordinator is not None
            coordinator.resume(amount)
        after = self._store.teams.get_team(team_id)
        assert after is not None
        return {"team_id": team_id, "phase": after.phase, "budget": after.budget}

    def decide_team_plan(self, thread_id: str, gate_id: str, decision: str,
                         feedback: str | None) -> dict[str, object]:
        """The user's decision on a team_plan card (spec v2 §8.5). Order: unknown gate → 404,
        a card that no longer matches → 409, invalid feedback → 422; then the gate goes
        first, so a second click finds nothing."""
        thread = self._store.get_thread(thread_id)
        gate = next((g for g in (thread.pending_controller_gates if thread else [])
                     if g.gate_id == gate_id), None)
        if gate is None:
            raise GateNotFoundError(f"no pending gate {gate_id!r} on this thread")
        if gate.kind == "team_plan" and gate.payload.get("action") == "upgrade_members":
            from agentd.teams.upgrades import decide_upgrade
            return decide_upgrade(self, thread_id, gate, decision)
        team_id = gate.team.id if gate.team is not None else ""
        team = self._store.teams.get_team(team_id)
        coordinator = self._coordinators.get(team_id)
        if (gate.kind != "team_plan" or team is None or coordinator is None
                or team.phase != "AWAITING_APPROVAL"
                or team.adopted_proposal_id != gate.payload.get("proposal_id")
                or gate.payload.get("run_id", team.run_id) != team.run_id):
            raise TeamPlanConflict("this card no longer matches the team's plan")
        text = (feedback or "").strip()
        if decision == "feedback" and not 1 <= len(text) <= TEXT_MAX:
            raise TeamPlanInvalid(f"feedback must be 1 to {TEXT_MAX} characters")
        if decision not in ("approve", "feedback", "reject"):
            raise TeamPlanInvalid("decision must be approve, feedback or reject")
        if decision == "approve" and team.mode is not None:
            from agentd.teams.finalization import validate_execution
            assert self._teams is not None
            plan = self._store.teams.get_post(team_id, int(str(team.adopted_proposal_id)[1:]))
            try:
                validate_execution(self._teams, team, plan)
            except TeamInputError as exc:
                raise TeamPlanConflict(str(exc)) from exc
        TeamWorkflowOps(self).checkpoint(team)
        self._store.remove_controller_gate(thread_id, gate_id)
        pid = team.adopted_proposal_id
        crumb = {"approve": f"✓ Approved {pid} of team {team.name!r}",
                 "feedback": f"↻ Sent {pid} of team {team.name!r} back for another round",
                 "reject": f"✗ Rejected {pid} of team {team.name!r}"}[decision]
        approved = (self._store.teams.get_post(team_id, int(str(pid)[1:]))
                    if decision == "approve" and pid else None)
        self._write_breadcrumb(
            thread_id, f"chat:{thread_id}", crumb,
            authorization=({"kind": "approved_team_plan", "text": approved.text}
                           if approved is not None else None))
        coordinator.approval(decision, text or None)
        after = self._store.teams.get_team(team_id)
        return {"team_id": team_id, "phase": after.phase if after is not None else None}

    def _main_team_rule(self, thread_id: str, key: str) -> str | None:
        """A file a live team's plan covers is the team's: the main agent restarts the
        member that owns it instead of editing it (spec v2 §8.6, tightened after the 5B
        live smoke)."""
        for team in self._store.teams.list_teams(thread_id):
            if team.phase not in LIVE_TEAM_PHASES or team.mode == "deliberate":
                continue
            if team.mode is not None and team.phase not in {
                    "IMPLEMENTING", "REVIEWING", "AWAITING_APPROVAL"}:
                continue
            plans = [p for p in self._store.teams.posts(team.team_id) if p.kind == "proposal"
                     and (p.closed is None or p.proposal_id == team.adopted_proposal_id)]
            for plan in plans:
                for part in plan.payload.get("assignments", []):
                    if isinstance(part, dict) and key in (part.get("files") or []):
                        owner = str(part.get("member"))
                        return (f"{key} belongs to team {team.name!r} ({owner}) — post_board "
                                f"mentioning @{owner} instead of editing it yourself")
                if key in (plan.payload.get("shared_files") or []):
                    return (f"{key} is shared by team {team.name!r} — post_board to the team "
                            "instead of editing it yourself")
        return None

    def _failed_from(self, team_id: str) -> str:
        """The live phase a FAILED team was in (its activity record), PAUSED skipped."""
        team = self._store.teams.get_team(team_id)
        if team and team.resume_phase:
            return team.resume_phase
        for event in reversed(self._store.teams.activity(team_id)):
            phase = str(event.payload.get("phase", "")) if event.kind == "phase" else ""
            if phase in LIVE_TEAM_PHASES and phase != "PAUSED":
                return phase
        return "DELIBERATING"

    def _revive_team(self, thread_id: str, team: TeamRecord, text: str,
                     mentions: object) -> dict[str, object]:
        """post_board to a FAILED team reopens it where it failed (asked for after the 5B
        live smoke: a member failing on the provider, or a backend restart, should not
        throw the team away). The post lands first, so the revived round carries it."""
        assert self._teams is not None
        live = self._store.teams.count_live_teams(thread_id)
        if not team.pending_lead_request_seq and live >= team_max_live_per_thread():
            raise TeamInputError(f"this thread already has {live} live teams (limit "
                                 f"{team_max_live_per_thread()}) — disband one first")
        from_phase = self._failed_from(team.team_id)
        TeamWorkflowOps(self).checkpoint(team)
        coordinator = TeamCoordinator(       # built while the row still says FAILED
            team.team_id, self._store.teams, self._teams, self,
            CoordinatorTrace(chat_turn_artifacts_root(thread_id, team.created_turn_id,
                                                      self._workspace_path)
                             / "teams" / team.team_id / "coordinator.jsonl"),
            round_timeout_s=team_round_timeout_s())
        self._store.teams.update_team(team.team_id, phase=from_phase, end_reason=None,
                                      ended_at=None)
        p = self._teams.post(team.team_id, "main", text, mentions)
        self._coordinators[team.team_id] = coordinator
        coordinator.revive(from_phase, team.adopted_proposal_id)
        after = self._store.teams.get_team(team.team_id)
        assert after is not None
        return {"seq": p.seq, "mentions": p.mentions, "revived": True,
                "phase": after.phase, "round": after.round}

    def _reopen_team(self, thread_id: str, team: TeamRecord, text: str,
                     mentions: object) -> dict[str, object]:
        """post_board to a DONE team reopens it for a follow-up request: a new deliberation
        round on the same board, with the members' transcripts (their context) intact and a
        fresh default budget. A DISBANDED team stays closed."""
        assert self._teams is not None
        workflows = TeamWorkflowOps(self)
        workflows.quiet(team)
        if not team.lead and team.mode is not None:
            raise TeamInputError("a lead is required to reopen this team")
        workflows.checkpoint(team)
        live = self._store.teams.count_live_teams(thread_id)
        if live >= team_max_live_per_thread():
            raise TeamInputError(f"this thread already has {live} live teams (limit "
                                 f"{team_max_live_per_thread()}) — disband one first")
        members = self._store.teams.members(team.team_id)
        fresh = min(team_budget_per_member() * len(members), team_max_budget())
        new_round = team.round + 1
        for member in members:
            self._store.teams.set_assignment(team.team_id, member.label, None)
            self._store.teams.set_in_quorum(team.team_id, member.label, True)
        self._store.teams.reset_wakes(team.team_id)
        self._store.teams.update_team(
            team.team_id, phase="DELIBERATING", round=new_round, max_rounds=new_round + 3,
            budget=team.requests + fresh, adopted_proposal_id=None, closing_proposal_id=None,
            review_cycles=0, stuck_count=0, paused_reason=None, end_reason=None,
            ended_at=None, mode="deliberate", run_id=team.run_id + 1,
            run_request_start=team.requests, resume_phase=None)
        p = self._teams.post(team.team_id, "main", text, mentions)
        coordinator = TeamCoordinator(
            team.team_id, self._store.teams, self._teams, self,
            CoordinatorTrace(chat_turn_artifacts_root(thread_id, team.created_turn_id,
                                                      self._workspace_path)
                             / "teams" / team.team_id / "coordinator.jsonl"),
            round_timeout_s=team_round_timeout_s())
        self._coordinators[team.team_id] = coordinator
        wake = list(p.mentions)
        if wake and team.lead and team.lead not in wake:
            wake.append(team.lead)          # the lead writes the plan for the request
        coordinator.kickoff("post", wake, reason="reopened")
        after = self._store.teams.get_team(team.team_id)
        assert after is not None
        return {"seq": p.seq, "mentions": p.mentions, "reopened": True,
                "phase": after.phase, "round": after.round}

    def live_team_names(self, thread_id: str) -> list[str]:
        """Teams that have not ended block a rewind (spec v2 §8.10)."""
        return self._store.teams.live_team_names(thread_id)

    def _resolve_team(self, thread_id: str, ref: str) -> str:
        teams = self._store.teams.list_teams(thread_id)
        for team in reversed(teams):   # newest first: names may repeat across teams
            if ref in (team.team_id, team.name):
                return team.team_id
        names = ", ".join(t.name for t in teams) or "none"
        raise TeamInputError(f"no team {ref!r} in this thread (teams: {names})")

    async def _create_team(
        self, thread_id: str, turn_id: str, req: CreateTeamRequest,
    ) -> dict[str, object]:
        """create_team (spec v2 §7.1): rows, the kickoff post, then the first activations.
        Returns at once; the team runs in the background."""
        assert self._teams is not None and self._subagents is not None
        log = self._write_log_for(thread_id)
        assert log is not None
        live_teams = self._store.teams.count_live_teams(thread_id)
        if live_teams >= team_max_live_per_thread():
            raise TeamInputError(
                f"this thread already has {live_teams} live teams (limit "
                f"{team_max_live_per_thread()}) — disband one first")
        live_agents = self._store.count_live_agents(thread_id)
        if live_agents + len(req.members) > subagent_max_live_per_thread():
            raise TeamInputError(
                f"{live_agents} agents are running in this thread; {len(req.members)} more "
                f"would pass the limit of {subagent_max_live_per_thread()}")
        built = [(spec, *self._context_for(
            agent_id=new_agent_id(), name=spec.agent.name, label=spec.label, depth=1,
            parent_agent_id=None, snapshot=spec.agent, inherited={})) for spec in req.members]
        if req.kickoff_kind == "proposal":
            # The main agent's plan is validated like any proposal (spec v2 §8.3).
            edit_ok = {ctx.label: "edit" in ctx.allowed_types for _s, ctx, _d in built}
            parts, shared = check_assignments(
                parse_assignments(req.kickoff_assignments, [s.label for s in req.members]),
                req.kickoff_shared_files, workspace=Path(self._workspace_path),
                can_edit=lambda label: req.mode == "deliberate" or edit_ok.get(label, False))
            req = replace(req, kickoff_assignments=parts, kickoff_shared_files=shared)
        execution_payload: dict[str, object] = {}
        if req.mode == "implement":
            from agentd.teams.finalization import fingerprint_files
            paths = {str(f) for part in req.kickoff_assignments
                     for f in (part["files"] if isinstance(part["files"], list) else [])}
            execution_payload = {
                "execution_instruction": True,
                "file_fingerprints": fingerprint_files(
                    Path(self._workspace_path), sorted(paths | set(req.kickoff_shared_files)))}
        now = datetime.now(UTC)
        team = TeamRecord(
            team_id=new_team_id(), thread_id=thread_id, name=req.name, goal=req.goal,
            max_rounds=req.max_rounds, round_started_at=now, approval_gate=req.approval_gate,
            budget=req.budget, created_turn_id=turn_id, lead=req.lead,
            checkpoint_seq=self._store.current_checkpoint_seq(thread_id), created_at=now,
            mode=req.mode, deliverable_kind=req.deliverable_kind,
            deliverable_description=req.deliverable_description)
        self._store.teams.create_team(team)
        self._teams.record(team.team_id, "team", "phase",
                           payload={"phase": team.phase, "round": team.round})
        thread_channel = f"chat:{thread_id}"
        members: list[dict[str, str]] = []
        for _spec, context, definition in built:
            log.register_agent(context.agent_id)
            self._store.insert_agent(AgentRecord(
                agent_id=context.agent_id, thread_id=thread_id, turn_id=turn_id,
                parent_agent_id=None, depth=1, name=context.name, label=context.label,
                prompt=f"Member {context.label} of team {req.name!r}: {req.goal}",
                status="awaiting_peer", definition=definition_to_json(definition),
                dispatcher_id=None, team_id=team.team_id, checkpoint_seq=team.checkpoint_seq))
            self._store.teams.add_member(TeamMember(
                team_id=team.team_id, agent_id=context.agent_id, label=context.label))
            self._broadcaster.broadcast(thread_channel, {"type": "agent_started", "payload": {
                "agent_id": context.agent_id, "parent_agent_id": None, "depth": 1,
                "name": context.name, "label": context.label}})
            members.append({"label": context.label, "agent_id": context.agent_id})
        anchor = ChatMessage(role="agent", content="", type="team_created", metadata={
            "team_id": team.team_id, "name": team.name, "turn_id": turn_id,
            "agent_ids": [m["agent_id"] for m in members]})
        self._mark_pills_boundary(thread_id)
        self._store.append_message(thread_id, anchor)
        self._broadcaster.broadcast(thread_channel, {
            "type": "team_created", "payload": {"message": anchor.model_dump(mode="json")}})
        kickoff = self._store.teams.append_post(
            team.team_id, author="main",
            kind="proposal" if req.kickoff_kind == "proposal" else "post",
            text=req.kickoff_text, mentions=req.kickoff_mentions, round=0,
            payload=({"assignments": req.kickoff_assignments,
                      "shared_files": req.kickoff_shared_files, "supersedes": [],
                      **execution_payload}
                     if req.kickoff_kind == "proposal" else {}))
        self._broadcast_post(team, kickoff)
        coordinator = TeamCoordinator(
            team.team_id, self._store.teams, self._teams, self,
            CoordinatorTrace(chat_turn_artifacts_root(thread_id, turn_id, self._workspace_path)
                             / "teams" / team.team_id / "coordinator.jsonl"),
            round_timeout_s=team_round_timeout_s())
        self._coordinators[team.team_id] = coordinator
        if req.mode == "implement":
            coordinator.start_execution(kickoff.proposal_id)
        else:
            coordinator.kickoff(req.kickoff_kind, req.kickoff_mentions)
        after = self._store.teams.get_team(team.team_id)
        assert after is not None
        return {"team_id": team.team_id, "members": members, "phase": after.phase,
                "round": after.round, "run_id": after.run_id, "mode": after.mode}

    def _team_activity(self, team: TeamRecord, event: TeamActivity) -> None:
        """Every activity event streams on the team channel (spec 2026-10-05 §5.2)."""
        self._broadcaster.broadcast(team_channel(team.thread_id, team.team_id), {
            "type": "team_activity", "aseq": event.aseq,
            "payload": {"event": event.model_dump(mode="json")}})

    def _broadcast_post(self, team: TeamRecord, post: TeamPost) -> None:
        self._broadcaster.broadcast(team_channel(team.thread_id, team.team_id), {
            "type": "team_post", "seq": post.seq,
            "payload": {"post": post.model_dump(mode="json")}})

    def _team_posted(self, team: TeamRecord, post: TeamPost) -> None:
        """Every stored post: stream it, then let the team's coordinator decide who sees it
        and when (spec v2 §8.3 — during deliberation nothing reaches a member mid-round)."""
        self._broadcast_post(team, post)
        coordinator = self._coordinators.get(team.team_id)
        if coordinator is not None:
            coordinator.on_post(post)

    # ── CoordinatorHost (spec v2 §8.1) ──────────────────────────────────────

    def _member_can_edit(self, team_id: str, label: str) -> bool:
        """Spec v2 §8.3: a member assigned files must be able to edit (permission not plan,
        and its definition keeps the edit action)."""
        team = self._store.teams.get_team(team_id)
        member = self._store.teams.member(team_id, label)
        if team is None or member is None:
            return False
        handle = self._handle_from_record(team.thread_id, member.agent_id)
        return "edit" in handle.context.allowed_types

    def _team_membership_of(self, agent_id: str) -> TeamMember | None:
        """The team an agent works for: its own membership, or its dispatcher's (a member's
        helpers follow the team's edit, budget and usage rules)."""
        current: str | None = agent_id
        for _ in range(subagent_max_depth() + 1):
            if current is None:
                return None
            membership = self._store.teams.member_for_agent(current)
            if membership is not None:
                return membership
            record = self._store.get_agent(current)
            current = record.parent_agent_id if record is not None else None
        return None

    def _team_edit_rule(self, team_id: str, label: str, key: str, *,
                        expected_run_id: int | None = None,
                        activation_kind: str = "lifecycle",
                        agent_id: str | None = None) -> str | None:
        team = self._store.teams.get_team(team_id)
        if team is None:
            return "the team no longer exists"
        if expected_run_id is not None and expected_run_id != team.run_id:
            return "this activation belongs to an earlier team run"
        member = self._store.teams.member(team_id, label)
        if (team.phase == "FINALIZING" and activation_kind == "finalization"
                and label == team.lead and member is not None and member.agent_id == agent_id):
            return None  # The lead saves requested documents with ordinary edits.
        if team.mode == "deliberate" or activation_kind == "lead_reply":
            return "deliberation and lead consultation do not allow implementation edits"
        shared: set[str] = set()
        if team.adopted_proposal_id is not None:
            plan = self._store.teams.get_post(team_id, int(team.adopted_proposal_id.lstrip("Pp")))
            shared = {str(f) for f in (plan.payload if plan else {}).get("shared_files", [])}
        return team_edit_refusal(team, self._store.teams.members(team_id), label, key, shared)

    def _team_tool_refusal(self, handle: AgentHandle, tool: str) -> str | None:
        membership = self._team_membership_of(handle.agent_id)
        if membership is None:
            return None
        team = self._store.teams.get_team(membership.team_id)
        if team is None or handle.team_run_id not in (None, team.run_id):
            return "this activation belongs to an earlier or deleted team run"
        if team.mode is None and handle.team_activation_kind != "lead_reply":
            return None  # historical workflow
        if team.phase in {"PAUSED", "FAILED", "DISBANDED", "AWAITING_APPROVAL"}:
            return "team work is paused, closed, or waiting for approval"
        if (team.mode == "deliberate" or team.phase in {"DELIBERATING", "FINALIZING", "DONE"}
                or handle.team_activation_kind == "lead_reply"):
            from agentd.teams.execution_policy import READ_TOOLS
            if (handle.team_activation_kind == "lead_reply" and tool in MEMBER_TOOL_NAMES
                    and tool not in {"team_read", "team_reply_main"}):
                return "lead consultation permits reading and replying to main only"
            if tool not in READ_TOOLS | MEMBER_TOOL_NAMES:
                return "team investigation permits read tools and discussion only"
        return None

    def _member_handle(self, team_id: str, label: str) -> AgentHandle | None:
        member = self._store.teams.member(team_id, label)
        if member is None or self._subagents is None:
            return None
        if not self._subagents.is_active(member.agent_id):
            return None
        return self._subagents.registry.get(member.agent_id)

    async def stop_member(self, team_id: str, label: str, reason: str) -> None:
        member = self._store.teams.member(team_id, label)
        if member is not None and self._subagents is not None:
            await self._subagents.stop(member.agent_id, reason)

    def force_final(self, team_id: str, label: str) -> bool:
        handle = self._member_handle(team_id, label)
        if handle is None or not isinstance(handle.loop, ControllerLoop):
            return False
        handle.loop.force_final()
        return True

    def active_seconds(self, team_id: str, label: str) -> float | None:
        handle = self._member_handle(team_id, label)
        return active_seconds(handle, datetime.now(UTC)) if handle is not None else None

    def start_member(self, team_id: str, label: str, extra: str = "") -> None:
        """Scheduled, never inline: the round's last reporter calls this from inside its own
        finishing activation, which is still active until that task ends (the same rule
        as _on_leftover)."""
        team = self._store.teams.get_team(team_id)
        if team is None:
            return
        self._store.teams.update_member(team_id, label, pending_start_json={
            "run_id": team.run_id, "phase": team.phase, "extra": extra})
        asyncio.get_running_loop().call_soon(
            self._start_scheduled_member, team_id, label, team.run_id, team.phase, extra)

    def _start_scheduled_member(self, team_id: str, label: str, run_id: int,
                                phase: str, extra: str) -> None:
        team = self._store.teams.get_team(team_id)
        if team and team.run_id == run_id and team.phase == phase:
            self._start_member_now(team_id, label, extra)

    def _start_member_now(self, team_id: str, label: str, extra: str = "") -> None:
        assert self._subagents is not None
        team = self._store.teams.get_team(team_id)
        member = self._store.teams.member(team_id, label)
        if team is None or member is None or team.phase not in {
                "DELIBERATING", "FINALIZING", "IMPLEMENTING", "REVIEWING"}:
            return
        if self._subagents.is_active(member.agent_id):
            self._store.teams.update_member(team_id, label, pending_start_json={
                "run_id": team.run_id, "phase": team.phase, "extra": extra})
            handle = self._subagents.registry.get(member.agent_id)
            if handle and handle.task:
                handle.task.add_done_callback(
                    lambda _task: self._drain_team_start(team_id, label))
            return
        self._store.teams.update_member(team_id, label, pending_start_json=None)
        handle = self._handle_from_record(team.thread_id, member.agent_id)
        handle.activation_input = TEAM_DELTA + (f"\n\n{extra}" if extra else "")
        handle.team_run_id = team.run_id
        handle.team_phase = team.phase
        handle.team_activation_kind = "finalization" if team.phase == "FINALIZING" else "lifecycle"
        self._subagents.enqueue(handle, self._activate)

    def _drain_team_start(self, team_id: str, label: str) -> None:
        team = self._store.teams.get_team(team_id)
        member = self._store.teams.member(team_id, label)
        if team is None or member is None or self.is_busy(team_id, label):
            return
        pending = member.pending_start_json
        if pending:
            self._store.teams.update_member(team_id, label, pending_start_json=None)
            if pending.get("run_id") == team.run_id and pending.get("phase") == team.phase:
                self._start_member_now(team_id, label, str(pending.get("extra", "")))
                return
        TeamWorkflowOps(self).deliver_request(team_id)

    def team_milestone(self, team: TeamRecord, kind: str, headline: str, body: str,
                       delivery: Delivery = "wake", *, logical_id: str | None = None) -> None:
        """A team milestone for the main agent (spec v2 §8.8): a notice, delivered by the
        same paths as an agent's report (§5.2). `notify` never starts a notice turn."""
        if kind in {"paused", "ended"} and self._teams is not None:
            evidence = self._teams.partial_progress(team.team_id)
            evidence["members"] = [{**m, "report": str(m.get("report", ""))[:350]}
                                   for m in evidence["members"]]
            evidence["commands"] = [{**c, "output": str(c.get("output", ""))[-1000:]}
                                    for c in evidence["commands"][-4:]]
            active = []
            if self._subagents is not None:
                log = self._write_log_for(team.thread_id)
                for member, agent_id in self._team_agent_ids(team.team_id):
                    handle = self._subagents.registry.get(agent_id)
                    if (handle and self._subagents.is_active(agent_id)
                            and handle.team_run_id == team.run_id):
                        active.append({"member": member.label, "status": "interrupted/in flight",
                            "files_changed": log.files_changed_since(
                                {agent_id}, handle.write_start_seq) if log else [],
                            "commands": handle.loop.command_evidence()[-2:]
                                if isinstance(handle.loop, ControllerLoop) else []})
            evidence["active"] = active
            body += "\nRecorded partial progress (not completion):\n" + json.dumps(evidence)
        logical = logical_id or (
            f"team-result:{team.team_id}:{team.run_id}:{team.result_seq}"
            if kind == "recommendation_ready" and team.result_seq else uuid4().hex)
        notice = NoticeRecord(
            notice_id=logical, thread_id=team.thread_id, source_kind="team",
            source_id=team.team_id, kind=kind,
            payload={"team_name": team.name, "team_id": team.team_id, "headline": headline,
                     "body": body, "phase": team.phase,
                     "run_id": team.run_id, "result_seq": team.result_seq,
                     "activation_seq": self._store.current_checkpoint_seq(team.thread_id)},
            delivery=delivery, created_at=datetime.now(UTC))
        inserted = self._store.insert_notice(notice)
        if kind == "recommendation_ready" and team.result_seq:
            self._store.teams.update_team(team.team_id, result_notice_pending=False)
        if not inserted:
            return
        if team.thread_id in self._active_loops:
            self._main_inbox.setdefault(team.thread_id, []).append(InboxItem(
                kind="note", text=body, wakes=False, source_id=team.team_id,
                author=notice_author(notice), notice_id=notice.notice_id))
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return  # persisted notice will be folded when the thread next runs
        self._rearm_notices(team.thread_id)

    def raise_plan_gate(self, team: TeamRecord, proposal: TeamPost) -> None:
        """Spec v2 §8.5: a team's card — not the main agent's, so a user turn keeps it."""
        self._store.add_controller_gate(team.thread_id, PendingGate.new(
            "team_plan",
            {"team_id": team.team_id, "team_name": team.name,
             "proposal_id": proposal.proposal_id, "text": proposal.text, "run_id": team.run_id,
             "assignments": proposal.payload.get("assignments", []),
             "shared_files": proposal.payload.get("shared_files", [])},
            team=GateTeam(id=team.team_id, name=team.name)))

    def _team_agent_ids(self, team_id: str) -> list[tuple[TeamMember, str]]:
        return [(member, agent_id) for member in self._store.teams.members(team_id)
                for agent_id in self._store.subtree_agent_ids(member.agent_id)]

    def force_team_final(self, team_id: str) -> list[str]:
        """Budget pause (spec v2 §3.11): every running member and helper loop of the team
        reports at its next iteration top."""
        assert self._subagents is not None
        forced: list[str] = []
        for member, agent_id in self._team_agent_ids(team_id):
            handle = self._subagents.registry.get(agent_id)
            if (handle is None or not self._subagents.is_active(agent_id)
                    or not isinstance(handle.loop, ControllerLoop)):
                continue
            handle.loop.force_final()
            if agent_id == member.agent_id:
                forced.append(member.label)
        return forced

    def team_requests(self, team_id: str) -> int:
        """Persisted usage plus what running activations have used so far."""
        assert self._subagents is not None
        team = self._store.teams.get_team(team_id)
        if team is None:
            return 0
        live = sum(METER.peek(agent_id).requests for _m, agent_id in self._team_agent_ids(team_id)
                   if self._subagents.is_active(agent_id))
        return team.requests + live

    def is_busy(self, team_id: str, label: str) -> bool:
        assert self._subagents is not None
        member = self._store.teams.member(team_id, label)
        return member is not None and (self._subagents.is_active(member.agent_id)
                                       or self._subagents.has_wakes(member.agent_id))

    def has_wakes(self, team_id: str, label: str) -> bool:
        assert self._subagents is not None
        member = self._store.teams.member(team_id, label)
        return member is not None and self._subagents.has_wakes(member.agent_id)

    def team_phase_changed(self, team: TeamRecord) -> None:
        if team.phase == "DISBANDED" and team.pending_lead_request_seq:
            self._store.teams.update_team(team.team_id, pending_lead_request_seq=None,
                                          lead_exchange_status=None)
            team = TeamWorkflowOps(self).current(team.team_id)
        self._broadcaster.broadcast(team_channel(team.thread_id, team.team_id), {
            "type": "team_phase", "payload": {"phase": team.phase, "round": team.round,
                                              "paused_reason": team.paused_reason,
                                              **self._team_workflow_metadata(team)}})
        if team.phase not in LIVE_TEAM_PHASES:
            self._store.remove_team_gates(team.thread_id, team.team_id)
            coordinator = self._coordinators.pop(team.team_id, None)
            if coordinator is not None:
                coordinator.close()
        if team.pending_lead_request_seq and team.lead_exchange_status == "pending":
            asyncio.get_running_loop().call_soon(
                TeamWorkflowOps(self).deliver_request, team.team_id)

    def wake_for_post(self, team: TeamRecord, post: TeamPost) -> None:
        """Outside deliberation a post wakes whom it concerns: Phase 4's policy, which 5B's
        implementation phase keeps (spec v2 §8.6 live delivery)."""
        members = self._store.teams.members(team.team_id)
        if post.recipient is not None:
            targets = [m for m in members if m.label == post.recipient]
        elif "team" in post.mentions:
            targets = members
        else:
            targets = [m for m in members if m.label in post.mentions]
        for member in targets:
            if member.label != post.author:
                self._wake_member(team, member, cause=wake_cause(post, member.label), post=post)

    def _wake_member(self, team: TeamRecord, member: TeamMember, *, cause: str,
                     post: TeamPost | None) -> None:
        assert self._subagents is not None and self._teams is not None
        record = self._store.get_agent(member.agent_id)
        next_activation = (record.activation_count + 1) if record is not None else 1
        by = post.author if post is not None else None
        post_seq = post.seq if post is not None else None
        if self._subagents.is_active(member.agent_id):
            # Running: a marker; the next drain renders whatever is new by then (§3.6).
            self._subagents.deliver(member.agent_id, InboxItem(
                kind="team", text="", wakes=True, source_id=f"team:{team.team_id}",
                author="team board"))
            self._teams.record(team.team_id, member.label, "notified",
                               activation=next_activation - 1, cause_seq=post_seq,
                               payload={"cause": cause, "by": by, "post_seq": post_seq})
            return
        cap = team_max_wakes()
        wakes = self._store.teams.bump_wakes(team.team_id, member.label)
        if wakes > cap:
            if wakes == cap + 1:
                self._teams.record(team.team_id, member.label, "capped",
                                   cause_seq=post_seq, payload={"wakes": wakes, "cap": cap})
            return
        self._teams.record(team.team_id, member.label, "woke", activation=next_activation,
                           cause_seq=post_seq,
                           payload={"cause": cause, "by": by, "post_seq": post_seq})
        handle = self._handle_from_record(team.thread_id, member.agent_id)
        handle.activation_input = TEAM_DELTA
        handle.team_run_id = team.run_id
        handle.team_phase = team.phase
        self._subagents.enqueue(handle, self._activate)

    def _drain_member(self, agent_id: str, team_id: str, label: str) -> list[InboxItem]:
        """A member's inbox: every team marker collapses into one rendered delta, and
        delivered_seq advances to the highest seq that delta actually covers (§7.6)."""
        assert self._teams is not None
        items = self._drain_and_mark(agent_id)
        others = [i for i in items if i.kind != "team"]
        if len(others) == len(items):
            return items
        member = self._store.teams.member(team_id, label)
        delta, top, handed = self._teams.render_delta_posts(team_id, label)
        if member is None or top <= member.delivered_seq:
            return others
        self._store.teams.set_delivered_seq(team_id, label, top)
        record = self._store.get_agent(agent_id)
        self._teams.record(team_id, label, "picked_up",
                           activation=record.activation_count if record is not None else None,
                           payload={"posts": [p.seq for p in handed],
                                    "from": sorted({p.author for p in handed})})
        return [InboxItem(kind="team", text=delta, wakes=False, author="team board"), *others]

    def _team_member_reported(self, record: AgentRecord, result: ChildResult,
                              stop_reason: str | None = None) -> None:
        """A member's activation ended: its wrap-up (spec 2026-10-05 §4.2), then the
        coordinator's event (spec v2 §8.3). Written even after the team ended, so a
        disband's stopped activations close their chapters."""
        if self._teams is None or record.team_id is None:
            return
        report = result.report
        if len(report) > 20_000:
            report = report[:20_000] + "\n… (truncated)"
        stats = _activation_stats(record, self._store.teams.posts(record.team_id))
        team = self._store.teams.get_team(record.team_id)
        activation_kind = result.team_activation_kind
        current_run = team is not None and result.team_run_id in (None, team.run_id)
        in_round = ({"round": team.round}
                    if team is not None and team.phase == "DELIBERATING"
                    and activation_kind == "lifecycle" else {})
        waiting_on = self._member_waits.pop(record.agent_id, [])
        self._teams.record(record.team_id, record.label, "wrapped_up",
                           activation=record.activation_count,
                           payload={"status": result.status, "report": report,
                                    "files_changed": (result.activation_files_changed
                                        if result.activation_files_changed is not None
                                        else list(result.files_changed)),
                                    "command_evidence": result.command_evidence, **stats,
                                    "waiting_on": waiting_on, **in_round,
                                    "run_id": result.team_run_id,
                                    "activation_kind": activation_kind})
        if team is not None and team.mode is not None:
            post = self._store.teams.append_report(
                record.team_id, record.label, result.report, result.status,
                result.team_run_id or team.run_id, activation_kind, record.activation_count)
            self._broadcast_post(team, post)
        if activation_kind == "lead_reply":
            if team and current_run and team.pending_lead_request_seq == result.team_request_seq:
                self._store.teams.update_team(team.team_id, lead_exchange_status="blocked")
                self.team_phase_changed(TeamWorkflowOps(self).current(team.team_id))
            asyncio.get_running_loop().call_soon(
                self._drain_team_start, record.team_id, record.label)
            return
        if not current_run:
            return
        coordinator = self._coordinators.get(record.team_id)
        if coordinator is not None:
            coordinator.on_report(record.label, result.status, stop_reason,
                                  files=tuple(result.files_changed), report=result.report,
                                  waiting_on=waiting_on, team_fields=result.team_fields)
        if team and team.pending_lead_request_seq and record.label == team.lead:
            current = self._store.teams.get_team(team.team_id)
            if current and current.pending_lead_request_seq:
                self._store.teams.update_team(team.team_id, lead_exchange_status="blocked")
                self.team_phase_changed(TeamWorkflowOps(self).current(team.team_id))

    async def disband_team(self, thread_id: str, team_id: str) -> dict[str, object]:
        """Stop every member, close the board (spec v2 §8.9's DISBANDED)."""
        team = self._store.teams.get_team(team_id)
        if team is None or team.thread_id != thread_id:
            raise TeamInputError(f"no team {team_id!r} in this thread")
        if team.phase in LIVE_TEAM_PHASES:
            coordinator = self._coordinators.pop(team_id, None)
            if coordinator is not None:
                await coordinator.disband()
                return {"team_id": team_id, "phase": "DISBANDED"}
            # Ended first, so a member's stopped report posts no "finished" line.
            self._store.teams.update_team(team_id, phase="DISBANDED", end_reason="disbanded",
                                          ended_at=datetime.now(UTC))
            assert self._subagents is not None and self._teams is not None
            for member in self._store.teams.members(team_id):
                await self._subagents.stop(member.agent_id, "disband")
            # system_post streams it on the team channel; _team_posted wakes nobody for it.
            self._teams.system_post(team_id, "The team was disbanded.")
            self._teams.record(team_id, "team", "phase",
                               payload={"phase": "DISBANDED", "round": team.round,
                                        "reason": "disbanded"})
            self.team_phase_changed(TeamWorkflowOps(self).current(team_id))
        if team.phase not in LIVE_TEAM_PHASES and team.phase != "DISBANDED":
            self._store.teams.update_team(team_id, phase="DISBANDED",
                                          pending_lead_request_seq=None,
                                          lead_exchange_status=None, end_reason="disbanded",
                                          ended_at=datetime.now(UTC))
            assert self._subagents is not None
            for _member, agent_id in self._team_agent_ids(team_id):
                await self._subagents.stop(agent_id, "disband")
            self.team_phase_changed(TeamWorkflowOps(self).current(team_id))
        return {"team_id": team_id, "phase": "DISBANDED"}

    def _on_dispatch_start(
        self, thread_id: str, turn_id: str, dispatcher: AgentHandle | None,
        handles: list[AgentHandle],
    ) -> None:
        """Make a dispatch durable before any child runs (spec §6.1), so a mid-run reload
        shows the roster: the anchor message, one row and one agent_started per child."""
        roster = ChatMessage(
            role="agent", content="", type="agent_dispatch",
            metadata={"agent_ids": [h.agent_id for h in handles], "turn_id": turn_id})
        event = {"type": "agent_dispatch",
                 "payload": {"message": roster.model_dump(mode="json")}}
        if dispatcher is None:
            self._mark_pills_boundary(thread_id)
            self._store.append_message(thread_id, roster)
            self._broadcaster.broadcast(f"chat:{thread_id}", event)
        else:
            if isinstance(dispatcher.loop, ControllerLoop):
                dispatcher.loop.mark_pills_boundary()
            # Broadcast first: the persisted copy then records the seq of the event that
            # produced it, so backfill-then-subscribe never shows the roster twice.
            if dispatcher.broadcaster is not None:
                dispatcher.broadcaster.broadcast(
                    agent_channel(thread_id, dispatcher.agent_id), event)
            if dispatcher.transcript is not None:
                dispatcher.transcript.append(roster)
        thread_channel = f"chat:{thread_id}"
        for handle in handles:
            ctx = handle.context
            dispatcher_row = (self._store.get_agent(dispatcher.agent_id)
                              if dispatcher is not None else None)
            # Rewind stamp (spec §8.10): main-dispatched agents take the thread's current
            # checkpoint; an agent's agents inherit it, so a subtree rewinds as one unit.
            stamp = (dispatcher_row.checkpoint_seq if dispatcher_row is not None
                     else self._store.current_checkpoint_seq(thread_id))
            self._store.insert_agent(AgentRecord(
                agent_id=ctx.agent_id, thread_id=thread_id, turn_id=turn_id,
                parent_agent_id=ctx.parent_agent_id, depth=ctx.depth, name=ctx.name,
                label=ctx.label, prompt=handle.prompt, status=handle.status,
                definition=definition_to_json(handle.definition),
                dispatcher_id=dispatcher.agent_id if dispatcher is not None else "main",
                checkpoint_seq=stamp,
                inherited=handle.inherited))
            self._broadcaster.broadcast(thread_channel, {
                "type": "agent_started",
                "payload": {"agent_id": ctx.agent_id, "parent_agent_id": ctx.parent_agent_id,
                            "depth": ctx.depth, "name": ctx.name, "label": ctx.label}})
            logger.info("[subagent] start id=%s parent=%s depth=%d name=%s",
                        ctx.agent_id, ctx.parent_agent_id, ctx.depth, ctx.name)

    async def _activate(self, handle: AgentHandle) -> ChildResult:
        """One activation, traced as the root of its own trace (observability spec §6.1)."""
        agent_id = handle.context.agent_id
        membership = self._store.teams.member_for_agent(agent_id)
        team = (self._store.teams.get_team(membership.team_id)
                if membership is not None else None)
        with agent_span(
                thread_id=handle.thread_id, agent_id=agent_id, label=handle.context.label,
                kind="team_member" if membership is not None else "subagent",
                team_name=team.name if team is not None else None,
                link_turn_id=handle.turn_id,
                request_id=self.latest_user_message_id(handle.thread_id)):
            return await self._activate_body(handle)

    async def _activate_body(self, handle: AgentHandle) -> ChildResult:
        """Build and run one sub-agent (spec §5): its own context window, tool set,
        shadow, channel and transcript, on the shared workspace guarded by the thread's
        write log."""
        ctx = handle.context
        tool_permission = ctx.permission  # Finalization grants edits, not additional tools.
        # Runs inside this activation's own task: the context changes stay local to it.
        CALL_PRIORITY.set("agent")  # the user's turn is served first (spec §3.11)
        USAGE_OWNER.set(handle.context.agent_id)
        thread_id, turn_id = handle.thread_id, handle.turn_id
        log = self._write_log_for(thread_id)
        assert log is not None and self._subagents is not None
        log.ensure_agent(ctx.agent_id)
        handle.write_start_seq = log.seq
        record = self._store.get_agent(ctx.agent_id)
        assert record is not None  # rows are written before any activation runs
        activation = record.activation_count + 1
        activation_input = handle.activation_input or handle.prompt
        membership = self._store.teams.member_for_agent(ctx.agent_id)
        # A member's helpers live under its team's edit, budget and usage rules too
        # (spec v2 §3.9, §3.11).
        team_of = membership or self._team_membership_of(ctx.agent_id)
        team_counters = ActivationCounters()
        team_row = (self._store.teams.get_team(team_of.team_id)
                    if team_of is not None else None)
        deliberating = (membership is not None and team_row is not None
                        and team_row.phase == "DELIBERATING")
        coordinator = (self._coordinators.get(team_of.team_id)
                       if team_of is not None else None)
        if team_row is not None:
            if handle.team_run_id is None:
                handle.team_run_id = team_row.run_id
                handle.team_phase = team_row.phase
            if handle.team_activation_kind == "lead_reply":
                coordinator = None
        from agentd.providers.request_budget import REQUEST_ADMISSION, RequestBudgetExhausted

        def admit_team_request() -> None:
            assert team_of is not None
            current = self._store.teams.get_team(team_of.team_id)
            if (current is None or current.run_id != handle.team_run_id
                    or current.phase in {"PAUSED", "FAILED", "DISBANDED"}):
                raise RequestBudgetExhausted(
                    "Team run is stopped; no further model calls admitted.")
            if self.team_requests(current.team_id) >= current.budget:
                current_coordinator = self._coordinators.get(current.team_id)
                if current_coordinator is not None:
                    current_coordinator.check_budget()
                raise RequestBudgetExhausted(
                    "Team request limit reached; no final model call spent.")

        # Activation tasks own their context. Helpers replace this with the same
        # ancestor team's check, including recall/compaction calls through transport.
        REQUEST_ADMISSION.set(admit_team_request if team_of is not None else None)
        if team_row is not None and (team_row.phase != "IMPLEMENTING"
                                     or handle.team_activation_kind == "lead_reply"):
            reviewing = membership is not None and team_row.phase == "REVIEWING"
            # Edits only where the phase allows them (spec v2 §3.9), recomputed at each
            # activation start; deliberation activations are capped at 40 iterations and
            # review activations at 25 (§3.11).
            cap = (15 if handle.team_activation_kind == "lead_reply"
                   else 40 if deliberating or team_row.phase == "FINALIZING"
                   else 25 if reviewing
                   else ctx.max_iters)
            finalizing_lead = (
                membership is not None and membership.label == team_row.lead
                and team_row.phase == "FINALIZING"
                and handle.team_activation_kind == "finalization"
                and not handle.inherited.get("read_only"))
            allowed = tuple(t for t in ctx.allowed_types if t != "edit")
            if finalizing_lead:
                allowed = (*allowed, "edit")
            ctx = replace(ctx, allowed_types=allowed,
                          permission=("default" if finalizing_lead and ctx.permission == "plan"
                                      else ctx.permission),
                          max_iters=min(ctx.max_iters, cap))
            handle.context = ctx
        if membership is not None and activation_input.startswith(TEAM_DELTA):
            assert self._teams is not None
            # The delta is rendered now, when the input lands in the history, and the
            # cursor advances only to what it covers (spec §7.6).
            delta, top, handed = self._teams.render_delta_posts(
                membership.team_id, membership.label,
                until_seq=coordinator.delta_cutoff() if coordinator is not None else None)
            self._store.teams.set_delivered_seq(membership.team_id, membership.label, top)
            activation_input = delta + activation_input[len(TEAM_DELTA):]
            self._teams.record(membership.team_id, membership.label, "took_up",
                               activation=activation,
                               payload={"posts": [p.seq for p in handed],
                                        "from": sorted({p.author for p in handed}),
                                        "activation_kind": handle.team_activation_kind,
                                        "run_id": handle.team_run_id,
                                        **({"round": team_row.round}
                                           if deliberating and team_row is not None else {})})
        if membership and team_row and team_row.lead == membership.label:
            pending = team_row.pending_lead_request_seq
            if (pending and team_row.lead_exchange_status == "pending"
                    and team_row.phase not in {"PAUSED", "AWAITING_APPROVAL"}):
                request = self._store.teams.get_post(team_row.team_id, pending)
                if request:
                    activation_input += "\n\n" + frame(
                        "main", "direct request", request.text, seq=pending)
                    activation_input += (
                        f"\nReply with team_reply_main(text, request_seq={pending}).")
                    self._store.teams.update_member(team_row.team_id, membership.label,
                                                    private_delivered_seq=pending)
                    self._store.teams.update_team(
                        team_row.team_id, lead_exchange_status="running")
        if membership and handle.team_activation_kind == "lead_reply":
            assert self._teams is not None
            self._teams.record(membership.team_id, membership.label, "took_up",
                               activation=activation, payload={
                                   "activation_kind": "lead_reply", "run_id": handle.team_run_id,
                                   "posts": ([handle.team_request_seq]
                                             if handle.team_request_seq else [])})
        channel = agent_channel(thread_id, ctx.agent_id)
        broadcaster = SequencedBroadcaster(self._broadcaster, channel,
                                           initial_seq=record.last_seq)
        transcript = AgentTranscript(
            partial(self._store.set_agent_transcript, ctx.agent_id),
            lambda: broadcaster.last_seq, initial=record.transcript)
        handle.broadcaster, handle.transcript = broadcaster, transcript
        if activation > 1:
            transcript.append(ChatMessage(
                role="agent", content=_divider_text(activation_input),
                metadata={"divider": True, "activation": activation}))
        handle.activation_seq = self._store.current_checkpoint_seq(thread_id)
        if activation > 1:
            # Before the row changes: a rewind past this checkpoint restores it (§8.10).
            self._store.save_activation_snapshot(
                ctx.agent_id, activation=activation, checkpoint_seq=handle.activation_seq)
        self._store.update_agent(ctx.agent_id, activation_count=activation,
                                 activation_started_at=datetime.now(UTC))
        self._store.clear_report_delivered(ctx.agent_id)
        workspace = Path(self._workspace_path)
        run_id = f"{thread_id}:{ctx.agent_id}"
        ledger = TodoLedger()  # in memory only: never written to thread columns (§5.2)
        active_skills: dict[str, str] = {}
        if handle.definition.skills:
            self._preseed_child_skills(handle, active_skills)
        may_dispatch = ctx.depth < subagent_max_depth()

        def sources(render_ctx: RenderContext | None) -> list[object]:
            built: list[object] = [
                BuiltinToolSource(
                    shadow_root=workspace, real_workspace_path=workspace,
                    semantic_index=getattr(self._retrieval, "_semantic_index", None),
                    retrieval_client=self._retrieval,
                    command_approval_callback=partial(self._child_command_approval_cb, handle),
                    render_ctx=render_ctx,
                    read_observer=log.read_observer(workspace, ctx.agent_id),
                    command_guard=vcs_refusal,
                    sandbox_runtime=self._sandbox,
                    escalation_approval_callback=partial(
                        self._child_escalation_approval_cb, handle)),
                TodoToolSource(ledger, render_ctx=render_ctx),
            ]
            memory_source = self._memory_harness.memory_tool_source(
                run_id, allow_remember=False,
                **({"thread_id": thread_id}
                   if getattr(self._memory_harness, "recall_v2", False) else {}),
            )
            if memory_source is not None:
                built.append(memory_source)
            if is_skills_enabled():
                built.append(SkillToolSource(
                    SkillCatalogLoader(self._workspace_path), active_skills, additive=True))
            if self._mcp_manager is not None:
                from agentd.mcp.tool_source import McpToolSource

                built.append(McpToolSource(
                    self._mcp_manager, partial(self._child_mcp_approval_cb, handle),
                    render_ctx=render_ctx))
            from agentd.web.config import is_web_search_enabled
            from agentd.web.exa import ExaSearchClient
            from agentd.web.tool_source import WebSearchToolSource

            if is_web_search_enabled():
                built.append(WebSearchToolSource(
                    ExaSearchClient(), partial(self._child_web_approval_cb, handle),
                    enabled=is_web_search_enabled))
            from agentd.web.config import is_web_fetch_enabled
            from agentd.web.fetch import WebFetchClient
            from agentd.web.fetch_source import WebFetchToolSource

            if is_web_fetch_enabled():
                built.append(WebFetchToolSource(
                    WebFetchClient(), partial(self._child_fetch_approval_cb, handle),
                    enabled=is_web_fetch_enabled))
            if may_dispatch:
                built.append(self._dispatch_source(thread_id, turn_id, handle))
            if membership is not None and self._teams is not None:
                assert handle.team_run_id is not None
                built.append(TeamToolSource(self._teams, membership.team_id,
                                            membership.label, team_counters,
                                            reply_main=partial(
                                                TeamWorkflowOps(self).reply_main,
                                                membership.team_id,
                                                membership.label, handle.team_run_id)))
            return built

        available = [d.name for d in AggregatingToolRegistry(sources(None)).definitions()]
        names = child_tool_names(available, definition_tools=handle.definition.tools,
                                 permission=tool_permission, may_dispatch=may_dispatch,
                                 definition_disallowed=handle.definition.disallowed_tools)
        if membership is not None:
            # Members can always take part (spec §7.3): only the team tools are exempt from
            # the definition's tools/disallowedTools filter — nothing else is re-admitted.
            names = names | MEMBER_TOOL_NAMES
        if team_row and ((team_row.mode is not None and team_row.phase in {
                "DELIBERATING", "FINALIZING", "DONE"})
                or handle.team_activation_kind == "lead_reply"):
            from agentd.teams.execution_policy import investigation_tools
            names = investigation_tools(names, MEMBER_TOOL_NAMES if membership else frozenset())
        if handle.team_activation_kind == "lead_reply":
            names -= MEMBER_TOOL_NAMES - {"team_read", "team_reply_main"}
        render_ctx = RenderContext.for_agent(
            ctx, tools=names,
            shell_policy=self._policy_value_for(handle.thread_id, handle),
            team_brief=(self._teams.brief(membership.team_id, membership.label)
                        if membership is not None and self._teams is not None else ""))
        registry = AggregatingToolRegistry(
            sources(render_ctx), allowed_tools=names,
            execution_guard=partial(self._team_tool_refusal, handle) if team_of else None)
        protection = (TeamProtection(partial(self._team_edit_rule, team_of.team_id,
                                             team_of.label, expected_run_id=handle.team_run_id,
                                             activation_kind=handle.team_activation_kind,
                                             agent_id=ctx.agent_id))
                      if team_of is not None else AgentProtection())
        edit_session_factory = (
            (lambda: TurnEditSession(
                turn_id=f"{thread_id}-{ctx.agent_id}", real_path=workspace,
                workspace_manager=self._orchestrator._workspace_manager,
                patch_engine=self._orchestrator._patch_engine,
                # Children's edits land in the parent turn's checkpoint (first-seen-wins),
                # so rewinding before the turn reverts the whole tree (spec §7.5).
                checkpoint_cb=(
                    partial(self._rewind.capture, thread_id)
                    if self._rewind is not None else None),
                write_guard=WriteGuard(log, ctx.agent_id, ctx.label, ctx.name),
                protection=protection))
            if self._orchestrator is not None else None)
        if ctx.edit_review == "required":
            control = ChatTurnControl(auto_accept_edits=False)   # fixed: never auto-resolved
        elif ctx.edit_review == "auto":
            control = ChatTurnControl(auto_accept_edits=True)
        else:
            control = self._review_control
        engine = (self._reasoning if handle.definition.model == "inherit"
                  else self._reasoning.with_model(handle.definition.model))
        loop = ControllerLoop(
            engine, registry, broadcaster, channel_id=channel,
            phase_sm=ControllerPhaseSM(start="AGENT"),
            edit_session_factory=edit_session_factory, todo_ledger=ledger,
            memory_harness=self._memory_harness, active_skills=active_skills,
            progress_note_cb=partial(self._child_progress_note, handle),
            pills_seal_cb=transcript.seal_pills, render_ctx=render_ctx, agent=ctx,
            report_statuses=(TEAM_REPORT_STATUSES if membership is not None
                             else LONE_REPORT_STATUSES))
        handle.loop = loop
        if team_row is not None and team_row.phase == "PAUSED" and membership is not None \
                and coordinator is not None:
            # Queued before the pause took effect: report at once, owing its work.
            loop.force_final()
            coordinator.mark_interrupted(membership.label)
        if coordinator is not None and membership is not None:
            coordinator.on_activation_start(membership.label)
        plan_context: dict[str, object] = {
            "goal": activation_input, "workspace_path": self._workspace_path, "run_id": run_id,
            # Nests this child's controller-turn-NN / memory-recall-NN dumps under
            # chat/<thread>/<turn>/agents/<agent>/ (spec §5.2) with no engine change.
            "artifact_thread_id": thread_id,
            "artifact_turn_id": f"{turn_id}/agents/{ctx.agent_id}/a{activation}",
            "artifact_seed_len": 0, "edit_is_resume": False}
        notes = self._untrusted_project_notes()
        if notes is not None:
            plan_context["untrusted_project_notes"] = notes
        if getattr(self._memory_harness, "recall_v2", False):
            self._memory_harness.bind_memory_state(self._store)
            plan_context["memory_v2"] = True
            plan_context["memory_turn_key"] = f"{turn_id}:{ctx.agent_id}:a{activation}"
            plan_context["memory_budget_key"] = (
                self._store.turn_message_id(thread_id, turn_id) or turn_id
            )

        def subtree_files() -> list[str]:
            ids = self._store.subtree_agent_ids(ctx.agent_id)
            stored = {f for i in ids for f in (self._store.get_agent(i) or record).files_changed}
            return sorted(stored | set(log.files_changed_by(ids)))

        impl_check = (
            ImplementationReport(self._store.teams, membership.team_id, membership.label,
                                 team_counters, lambda: set(subtree_files()))
            if membership is not None and handle.team_activation_kind != "lead_reply" else None)
        report_check = (
            chain_checks(
                impl_check,
                ReportFields(self._teams, membership.team_id, membership.label, team_counters,
                             on_dropped=(partial(coordinator.trace_dropped, membership.label)
                                         if coordinator is not None
                                         else (lambda _errors: None))))
            if impl_check is not None and membership is not None and self._teams is not None
            else None)
        if membership and handle.team_activation_kind == "finalization":
            from agentd.chat.controller_loop import ReportVerdict
            from agentd.teams.finalization import validate_execution, validate_final_result

            def finalization_check(resp: dict[str, object], final: bool) -> ReportVerdict:
                if final or resp.get("status") == "partial":
                    return ReportVerdict()
                current = self._store.teams.get_team(membership.team_id)
                if current is None or current.run_id != handle.team_run_id:
                    return ReportVerdict(message="This team run ended; report partial.")
                feedback = resp.get("finalization_feedback")
                if isinstance(feedback, dict) and str(feedback.get("reason", "")).strip():
                    return ReportVerdict()
                try:
                    metadata = validate_final_result(
                        str(resp.get("summary", "")), resp.get("final_result"),
                        current.adopted_proposal_id)
                    if (current.mode == "deliberate_and_implement"
                            and metadata["outcome"] == "actionable"):
                        assert self._teams is not None
                        proposal = self._store.teams.get_post(
                            current.team_id, int(str(current.adopted_proposal_id)[1:]))
                        validate_execution(self._teams, current, proposal)
                except TeamInputError as exc:
                    return ReportVerdict(message=f"Final report refused: {exc}")
                return ReportVerdict()

            report_check = finalization_check
        if membership and handle.team_activation_kind == "lead_reply":
            from agentd.chat.controller_loop import ReportVerdict

            def reply_check(resp: dict[str, object], final: bool) -> ReportVerdict:
                current = self._store.teams.get_team(membership.team_id)
                if (not final and resp.get("status") == "completed" and current
                        and current.pending_lead_request_seq == handle.team_request_seq):
                    return ReportVerdict(
                        message="Reply with team_reply_main before reporting completed, "
                                "or report partial if blocked.")
                return ReportVerdict()

            report_check = reply_check

        from agentd.chat.batch_history import interrupted_history

        def persist_and_meter(history: list[dict[str, object]]) -> None:
            self._store.set_agent_history(ctx.agent_id, history)
            current_coordinator = (self._coordinators.get(team_of.team_id)
                                   if team_of is not None else None)
            if current_coordinator is not None:
                current_coordinator.check_budget()
            if team_of is not None:
                current = self._store.teams.get_team(team_of.team_id)
                if (current is None or current.run_id != handle.team_run_id
                        or current.phase in {"PAUSED", "FAILED", "DISBANDED"}
                        or self.team_requests(team_of.team_id) >= current.budget):
                    loop.force_final()

        status, report = "failed", ""
        try:
            # No retrieval_delta_cb: the delta references a seed children never had.
            outcome = await loop.run(
                plan_context,
                max_iters=ctx.max_iters,
                turn_control=control,
                seed_history=[
                    *interrupted_history(record.history),
                    {"role": "user", "content": activation_input},
                ],
                iteration_cb=persist_and_meter,
                history_update_cb=partial(self._store.set_agent_history, ctx.agent_id),
                inbox_drain=(
                    partial(self._drain_member, ctx.agent_id, membership.team_id, membership.label)
                    if membership is not None
                    else partial(self._drain_and_mark, ctx.agent_id)
                ),
                status_tail=(
                    partial(self._teams.status_text, membership.team_id, membership.label,
                            activation_kind=handle.team_activation_kind)
                    if membership is not None and self._teams is not None
                    else None
                ),
                report_guard=partial(self._report_guard, handle),
                final_hint=(
                    partial(self._teams.final_hint, membership.team_id, membership.label,
                            activation_kind=handle.team_activation_kind)
                    if membership is not None and self._teams is not None
                    else None
                ),
                report_check=report_check,
                edit_decision_cb=partial(self._child_edit_decision_cb, handle),
                edit_record_cb=partial(self._child_edit_record_cb, handle),
                on_pills_update=transcript.upsert_pills,
                approval_mode=partial(self._policy_value_for, handle.thread_id, handle),
                sandbox_state=self._sandbox_state,
            )
            if outcome.kind == "report":
                status = str((outcome.payload or {}).get("status", "completed"))
                if status == "awaiting_peer" and membership is None:
                    status = "partial"  # a lone agent has no peer to wait on
                if status == "awaiting_peer" and impl_check is not None:
                    self._member_waits[ctx.agent_id] = list(impl_check.waiting_on)
                report = outcome.text
                if membership is not None:
                    handle.team_fields = {
                        key: (outcome.payload or {})[key]
                        for key in ("final_result", "finalization_feedback")
                        if key in (outcome.payload or {})}
                if status == "partial":
                    # The forced-final report: stop the agents it never waited for (§4.2).
                    for child_id in self._store.child_agent_ids(ctx.agent_id):
                        await self._subagents.stop(child_id, "cascade")
            else:
                report = loop.fallback_report(
                    f"ended without a report ({outcome.text or outcome.kind})",
                    subtree_files())
        except asyncio.CancelledError:
            self._store.set_agent_history(ctx.agent_id, loop.partial_history())
            handle.result = self._close_child(handle, "stopped", loop.fallback_report(
                "stopped before reporting", subtree_files(), status="stopped"))
            if membership is not None:
                # A cancelled activation routes no report, but a member's chapter still
                # closes (spec 2026-10-05 §4.2): stop and disband show as "stopped".
                stopped = self._store.get_agent(ctx.agent_id)
                if stopped is not None:
                    self._team_member_reported(stopped, handle.result, handle.stop_reason)
            raise
        except RequestBudgetExhausted as exc:
            handle.stop_reason = "budget"
            status = "partial"
            self._store.set_agent_history(ctx.agent_id, loop.partial_history())
            report = loop.fallback_report(str(exc), subtree_files(), status=status)
            for child_id in self._store.child_agent_ids(ctx.agent_id):
                await self._subagents.stop(child_id, "budget")
        except ProviderAccessStopped as exc:
            # Account-level refusal (ChatGPT plan usage limit, ended sign-in): a team
            # pauses first, so the failed_transient report below re-queues nothing; a
            # plain child fails and its dispatcher meets the same stop on its next call.
            logger.warning("[subagent] provider access stopped id=%s: %s %s",
                           ctx.agent_id, exc.kind, exc.code)
            self._store.set_agent_history(ctx.agent_id, loop.partial_history())
            if membership is not None:
                coordinator = self._coordinators.get(membership.team_id)
                if coordinator is not None:
                    coordinator.provider_stopped(exc.kind)
                status = "failed_transient"
            else:
                status = "failed"
            report = loop.fallback_report(describe_access_stop(exc), subtree_files(),
                                          status=status)
        except ProviderUnavailable as exc:
            logger.warning("[subagent] provider unavailable id=%s: %s", ctx.agent_id, exc)
            status = "failed_transient"
            report = loop.fallback_report(f"provider unavailable: {exc}", subtree_files(),
                                          status="failed_transient")
        except ControllerLoopExhausted as exc:
            # Unparseable model output is the provider's failure, not the member's: a team
            # member is re-queued like failed_transient instead of leaving the quorum.
            status = "failed_transient" if membership is not None else "failed"
            logger.warning("[subagent] loop exhausted id=%s status=%s: %s", ctx.agent_id,
                           status, exc)
            self._store.set_agent_history(ctx.agent_id, loop.partial_history())
            report = loop.fallback_report(str(exc), subtree_files(), status=status)
        except Exception as exc:
            logger.exception("[subagent] child failed id=%s", ctx.agent_id)
            self._store.set_agent_history(ctx.agent_id, loop.partial_history())
            report = loop.fallback_report(str(exc), subtree_files())
        result = self._close_child(handle, status, report)
        self._route_report(handle, result)
        return result

    def _close_child(self, handle: AgentHandle, status: str, report: str) -> ChildResult:
        """The activation's final bookkeeping on every exit (spec §3.2, §5.5, §8)."""
        ctx = handle.context
        log = self._write_log_for(handle.thread_id)
        ids = self._store.subtree_agent_ids(ctx.agent_id)
        this_activation = log.files_changed_by(ids) if log is not None else []
        files = self._store.merge_agent_files(ctx.agent_id, this_activation)
        for other in ids - {ctx.agent_id}:
            files = sorted(set(files) | set(self._store.get_agent(other).files_changed  # type: ignore[union-attr]
                                            if self._store.get_agent(other) else []))
        result = ChildResult(
            status=status, report=report, files_changed=files,
            stale_refusals=log.stale_refusals(ctx.agent_id) if log is not None else 0,
            team_fields=handle.team_fields, team_run_id=handle.team_run_id,
            team_activation_kind=handle.team_activation_kind,
            team_request_seq=handle.team_request_seq,
            activation_files_changed=(log.files_changed_since(ids, handle.write_start_seq)
                                      if log is not None else []),
            command_evidence=(handle.loop.command_evidence()
                             if isinstance(handle.loop, ControllerLoop) else []))
        if handle.transcript is not None:
            handle.transcript.append(ChatMessage(
                role="agent", content=report, metadata={
                    "report": True, "status": status, "run_id": handle.team_run_id,
                    "activation_kind": handle.team_activation_kind}))
        if handle.loop is not None and isinstance(handle.loop, ControllerLoop):
            self._store.set_agent_history(ctx.agent_id, handle.loop.partial_history())
        if handle.broadcaster is not None:
            self._store.update_agent(ctx.agent_id, last_seq=handle.broadcaster.last_seq)
        self._store.update_agent(ctx.agent_id, activation_ended_at=datetime.now(UTC))
        usage = METER.take(ctx.agent_id)
        self._store.add_agent_usage(ctx.agent_id, usage)
        team_of = self._team_membership_of(ctx.agent_id)
        if team_of is not None:
            # A team's usage is the sum over its members and their helpers (spec §3.11).
            self._store.teams.add_usage(team_of.team_id, usage)
        # Its gates can never be answered now; its recall caches and replay buffer are
        # done — the replay map is otherwise never pruned (late viewers backfill instead).
        self._store.clear_controller_gates(handle.thread_id, agent_id=ctx.agent_id)
        self._memory_harness.release_run(f"{handle.thread_id}:{ctx.agent_id}")
        self._broadcaster.clear_replay(agent_channel(handle.thread_id, ctx.agent_id))
        return result

    def _seed_forced_skills(self, forced: list[str], active_skills: dict[str, str]) -> None:
        """`/skill` forced loads, before iteration 1. Untrusted skills are refused."""
        loader = SkillCatalogLoader(self._workspace_path)
        if not loader.is_trusted():
            logger.warning("[skills] forced load of %s refused: %s", forced, UNTRUSTED_SKILLS_TEXT)
            return
        catalog = loader.load_catalog()
        for name in forced:
            manifest = next((m for m in catalog if m.name == name), None)
            if manifest is not None:
                try:
                    active_skills.clear()
                    active_skills[name] = manifest.body_path.read_text(encoding="utf-8")
                except OSError:
                    pass

    def _preseed_child_skills(self, handle: AgentHandle, active_skills: dict[str, str]) -> None:
        """`skills:` frontmatter pre-loads every listed skill (spec §5.2), capped like
        read_skill. Unknown or unreadable names are skipped with a warning."""
        name = handle.context.name
        if not is_skills_enabled():
            logger.warning("[subagent] agent %s lists skills but CRUCIBLE_SKILLS_ENABLED is "
                           "off — none pre-loaded", name)
            return
        loader = SkillCatalogLoader(self._workspace_path)
        if not loader.is_trusted():
            logger.warning("[subagent] agent %s: skills not pre-loaded: %s", name,
                           UNTRUSTED_SKILLS_TEXT)
            return
        catalog = {m.name: m for m in loader.load_catalog()}
        for skill in handle.definition.skills:
            manifest = catalog.get(skill)
            if manifest is None:
                logger.warning("[subagent] agent %s: unknown skill %r — skipped", name, skill)
                continue
            try:
                body = manifest.body_path.read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("[subagent] agent %s: cannot read skill %r: %s", name, skill, exc)
                continue
            active_skills[skill] = cap_skill_body(skill, body)

    async def _child_edit_record_cb(
        self, child: AgentHandle, diff: list[DiffEntry], decision: str, reason: str,
        was_gated: bool,
    ) -> None:
        """The child twin of _edit_record_cb: the inert diff card and breadcrumbs go to the
        child's transcript and channel (spec §5.5). The event is broadcast first, so the
        persisted message records the seq of the event that produced it."""
        diff_payload = [
            {"path": d.path, "additions": d.additions,
             "deletions": d.deletions, "unified_diff": d.unified_diff}
            for d in diff]
        resolved = "applied" if decision == "accept" else "discarded"
        if isinstance(child.loop, ControllerLoop):
            child.loop.mark_pills_boundary()
        if child.broadcaster is not None:
            child.broadcaster.broadcast(agent_channel(child.thread_id, child.agent_id), {
                "type": "diff_ready",
                "payload": {"diff_entries": diff_payload, "resolved": resolved}})
        if child.transcript is not None:
            child.transcript.append(ChatMessage(
                role="agent", content="", type="diff_card",
                metadata={"diff_entries": diff_payload, "resolved": resolved}))
        files = ", ".join(d.path for d in diff) or "(no files)"
        if decision == "stale":
            self._child_breadcrumb(
                child, f"✗ Not applied: {reason}", edit_outcome=True)
        elif was_gated and decision == "accept":
            self._child_breadcrumb(
                child, f"✓ Edit accepted: {files}", edit_outcome=True)
        elif was_gated:
            self._child_breadcrumb(
                child, f"✗ Edit rejected: {files}" + (f" — {reason}" if reason else ""),
                edit_outcome=True)

    async def _child_progress_note(self, child: AgentHandle, note: str) -> None:
        """Persist a child's progress note to ITS transcript (the loop already broadcast
        chat_progress on the child's channel)."""
        if child.transcript is not None:
            child.transcript.append(ChatMessage(
                role="agent", content=note, metadata={"progress": True}))

    def _write_breadcrumb(
        self, thread_id: str, channel_id: str, text: str, *, edit_outcome: bool = False,
        authorization: dict[str, str] | None = None,
    ) -> None:
        """Persist a durable transcript breadcrumb AND broadcast it live (mirror
        engine.write_chat_breadcrumb). The live mode/edit gate is ephemeral; this is
        the permanent record of the user's decision so history reads as a narrative.
        `edit_outcome` marks an edit's accept/reject/not-applied record, which the
        transcript groups with that edit."""
        self._mark_pills_boundary(thread_id)
        metadata: dict[str, object] = {"breadcrumb": True}
        payload: dict[str, object] = {"text": text, "task_id": ""}
        if edit_outcome:
            metadata["edit_outcome"] = True
            payload["edit_outcome"] = True
        if authorization is not None:
            # A user decision the Auto judge counts as permission (approvals/judge_context).
            # Only server code resolving a user's own click writes this.
            metadata["authorization"] = authorization
        self._store.append_message(thread_id, ChatMessage(
            role="agent", content=text, type="text", metadata=metadata))
        self._broadcaster.broadcast(channel_id, {
            "type": "chat_breadcrumb", "payload": payload})

    async def _progress_note_cb(self, thread_id: str, note: str) -> None:
        """Persist a non-terminal `progress` note as a durable transcript message —
        the reload half. The live `chat_progress` event is already broadcast by the
        loop itself (ControllerLoop._iterate), so this must persist ONLY — broadcasting
        here too would duplicate the live signal. async to match the loop's `await
        self._progress_note_cb(note)` call site; the body is a single sync sqlite
        write (mirrors _persist_todos/_persist_active_skill), no thread pool needed.

        The note is a pills-segment boundary like any other mid-turn durable message, so
        it lands after the pills accumulated so far instead of ending up ahead of the
        eventual closing (answer/submit_changes) message, which finalizes that SAME
        in-flight message object in place. The loop marks the boundary itself at the
        `progress` dispatch (ControllerLoop.mark_pills_boundary) — nothing to do here."""
        self._store.append_message(thread_id, ChatMessage(
            role="agent", content=note, type="text", metadata={"progress": True}))

    def claim_gate_decision(self, thread_id: str, claim: GateClaim) -> dict[str, object]:
        """Validate and consume synchronously before acknowledging a detached worker.

        No await between the durable CAS and launch registration. This protects an
        exact main mode/question card, not a cross-client project execution lock.
        """
        from agentd.chat.gate_claims import GateClaimError, matches

        root = str(Path(self._workspace_path).resolve()) if self._workspace_path else ""
        if (not root or claim.workspace_path != root
                or claim.process_id != self.context_process_id()
                or not self._approval_owned or self._task_subsystem_enabled):
            raise GateClaimError("authority_changed")
        identity = claim.identity(thread_id)
        prior = self._store.gate_receipt(thread_id, claim.request_id)
        if prior is not None:
            if not matches(prior, identity):
                raise GateClaimError("request_conflict")
            return prior  # before busy/gate checks: never dispatch a duplicate
        thread = self._store.get_thread(thread_id)
        if (thread is None or not thread.workspace_path
                or str(Path(thread.workspace_path).resolve()) != root):
            raise GateClaimError("thread_project_changed")
        if thread_id in self._active_turns:
            raise GateClaimError("thread_active")
        gates = [g for g in thread.pending_controller_gates if g.gate_id == claim.gate_id]
        expected_kind = "mode" if claim.kind == "feedback" else claim.kind
        if len(gates) != 1 or gates[0].kind != expected_kind or not gates[0].is_main():
            raise GateClaimError("gate_changed")
        gate = gates[0]
        if not claim.value.strip():
            raise GateClaimError("empty_decision")
        if claim.kind == "mode":
            offered = gate.payload.get("options") or []
            if (not isinstance(offered, list)
                    or claim.value != "implement" or self._orchestrator is None
                    or not any(isinstance(o, dict) and o.get("mode") == claim.value
                               for o in offered)):
                raise GateClaimError("decision_not_offered")
        receipt, created = self._store.claim_controller_gate(thread_id, gate, identity)
        if not created:
            return receipt
        channel_id = f"chat:{thread_id}"
        goal = next((m.content for m in reversed(thread.messages)
                     if m.role == "user" and not is_voice_message(m)), "")
        if claim.kind == "mode":
            # Accepted authority, not the card's independent setPlanMode message.
            self._plan_mode = False
            coro = self.resolve_mode(thread_id, claim.value, channel_id=channel_id,
                                     goal=goal, _claimed_gate=gate)
        elif claim.kind == "clarify":
            coro = self.resolve_clarify(thread_id, claim.value, channel_id=channel_id,
                                        goal=goal, _claimed_gate=gate)
        else:
            coro = self.handle_message(thread_id, claim.value, channel_id=channel_id,
                                       _claimed_feedback=gate)
        try:
            self._broadcaster.clear_replay(channel_id)
            self.launch_turn(thread_id, coro, channel_id=channel_id)
        except Exception:
            coro.close()
            self._store.mark_gate_launch_failed(thread_id, claim.request_id)
            logger.exception("[controller] claimed decision launch failed (thread=%s)", thread_id)
            receipt = {**receipt, "status": "launch_failed"}
        return receipt

    async def resolve_mode(
        self, thread_id: str, mode: str, *, channel_id: str, goal: str,
        _claimed_gate: PendingGate | None = None,
    ) -> None:
        """Resolve the mode gate (POST /mode-decision). Clears the gate in place
        (Class-A), writes a breadcrumb, then dispatches: "implement" exits Plan Mode
        and re-enters the loop in ACTIVE (a new streamed turn); create_task/resume
        hand off to the orchestrator."""
        # Precondition + idempotency guard: only a pending `mode` gate may resolve.
        # The read→clear pair has no `await` between it (sqlite is sync), so two
        # concurrent /mode-decision posts can't both dispatch (which would double-
        # create a task). The second finds the gate already cleared and no-ops.
        gate = _claimed_gate or self._select_gate(thread_id, "mode", None)
        if gate is None:
            logger.info("[controller] resolve_mode no-op: no pending mode gate (thread=%s)",
                        thread_id)
            return
        # Backward-compat (spec edge case): a mode gate persisted BEFORE the merged-phase
        # deploy may carry a legacy mode ("edit"/"explain") the new dispatch no longer
        # knows. Rather than strand it in the graceful-degrade "not available yet" else
        # branch below, map ONLY those two known legacy values to "implement" — the
        # closest live equivalent (exit to ACTIVE and make the change). Deliberately
        # narrow: any OTHER unrecognized mode string (a genuinely invalid/garbled
        # client value, not a known legacy one) still falls through to the existing
        # graceful-degrade path below rather than being silently treated as "go ahead
        # and make a change" — this endpoint takes untrusted input, so only a known,
        # enumerated legacy value gets remapped, not "anything we don't recognize."
        if mode in ("edit", "explain"):
            logger.info("[controller] resolve_mode: legacy mode %r → implement", mode)
            mode = "implement"
        if mode in ("create_task", "resume") and not self._task_subsystem_enabled:
            raise ValueError(
                "task subsystem is disabled (CRUCIBLE_TASK_SUBSYSTEM=0) — only \"implement\" "
                "is available; the controller handles changes inline.")
        # Friendly record of the choice — read the option label from the gate BEFORE
        # clearing it so the breadcrumb reads "▸ You chose: Edit inline now" not a raw mode.
        label = mode
        for opt in (gate.payload.get("options") or []):
            if isinstance(opt, dict) and opt.get("mode") == mode:
                label = str(opt.get("label") or mode)
                break
        # The agreed plan_sketch is the concrete plan the user approved — an LLM synthesis
        # of the WHOLE conversation. Use it as the effective goal for EVERY mode re-entry
        # (read from the gate BEFORE clearing), not the vague trigger message ("let's do
        # this") the route forwards. Falls back to the raw goal if the model omitted it.
        sketch = str(gate.payload.get("plan_sketch") or "").strip()
        effective_goal = sketch or goal
        if _claimed_gate is None:
            self._store.remove_controller_gate(thread_id, gate.gate_id)
        # PERSIST + broadcast (mirror engine.write_chat_breadcrumb): a bare broadcast
        # dies on reload, leaving no record of what the user chose.
        self._write_breadcrumb(
            thread_id, channel_id, f"▸ You chose: {label}",
            authorization=({"kind": "approved_plan", "text": sketch}
                           if mode == "implement" and sketch else None))

        if mode == "implement":
            if self._orchestrator is None:
                raise RuntimeError("implement mode requires an orchestrator")
            phase = "ACTIVE"
            review = self._step_review_by_thread.get(thread_id)
            seed_history = self._seed_for(thread_id)
            # The re-entry is a full turn — give it a turn_id too so it gets incremental
            # pill persistence (finding 5) AND debug artifacts, like the handle_message path.
            turn_id = uuid4().hex
            block = self._fold_notices(thread_id, turn_id, "")
            if block:
                seed_history = [*(seed_history or []), {"role": "user", "content": block}]
            outcome = await self._run_loop(
                thread_id, channel_id, effective_goal,
                seed_history=seed_history, step_review=review, phase=phase, turn_id=turn_id,
                continuation=True)
            await self._finish(
                thread_id, channel_id, outcome, step_review=review, turn_id=turn_id)
            return

        if mode == "create_task":
            if self._orchestrator is None:
                raise RuntimeError("create_task mode requires an orchestrator")
            # Thread the "Review each step" toggle through to the task (matches the
            # edit path + the old ChatAgent large_change handoff): True → gate each
            # step, None → env default.
            review = self._step_review_by_thread.get(thread_id)
            # Forward every tool call in the thread's history as the planner's
            # pre_explored_context (parity with ChatAgent large_change) so it doesn't
            # re-explore cold. Derived from the verbatim (uncapped) conversation —
            # restart-durable via _seed_for, one source of truth with seed_history.
            explore_context = _explore_context_from_history(self._seed_for(thread_id))
            # effective_goal = the plan_sketch (LLM synthesis of the whole conversation),
            # falling back to the raw goal — see where it's computed above. A task gets no
            # chat history, so this is its ONLY intent signal.
            task_id = await self._orchestrator.create_task_from_chat(
                thread_id=thread_id, goal=effective_goal, workspace_path=self._workspace_path,
                explore_context=explore_context, store=self._store,
                step_review_auto_accept=(not review) if review is not None else None)
            self._store.append_message(thread_id, ChatMessage(
                role="agent", content=task_id, type="task_card", task_id=task_id,
                metadata={"taskId": task_id}))
            self._broadcaster.broadcast(
                channel_id, {"type": "task_card", "payload": {"task_id": task_id}})
            await self._orchestrator.await_plan_ready(task_id)
        else:
            # resume is offered only when a resumable recent task exists; that
            # plumbing isn't wired in v1, so degrade gracefully rather than guess.
            # Persist (not broadcast-only) so the note survives a reload like every
            # other decision record — no live-only crumb (the bug class we're fixing).
            logger.warning("[controller] unhandled mode %r — no dispatch", mode)
            self._write_breadcrumb(
                thread_id, channel_id, f"Mode {mode!r} is not available yet.")
        self._rearm_notices(thread_id)
        self._broadcaster.broadcast(channel_id, {"type": "chat_done", "payload": {}})

    async def resolve_clarify(
        self, thread_id: str, answer: str, *, channel_id: str, goal: str,
        _claimed_gate: PendingGate | None = None,
    ) -> None:
        """Resolve the clarify gate (POST /clarify-decision). Clears the gate in place
        (Class-A), writes ONE combined `❓ q → a` breadcrumb, then re-enters the loop with
        the answer injected as the user's reply — ACTIVE if the clarify fired mid-ACTIVE,
        PLAN if it fired mid-PLAN — a fresh streamed turn, like resolve_mode's dispatch.

        Idempotency + empty guards: the read→clear pair has no `await` between it (sqlite
        is sync), so two concurrent posts can't both re-enter; a blank answer no-ops (the
        card shouldn't submit blank, but defend)."""
        answer = (answer or "").strip()
        gate = _claimed_gate or self._select_gate(thread_id, "clarify", None)
        if gate is None:
            logger.info("[controller] resolve_clarify no-op: no pending clarify gate (thread=%s)",
                        thread_id)
            return
        if not answer:
            logger.info("[controller] resolve_clarify no-op: empty answer (thread=%s)", thread_id)
            return
        question = str(gate.payload.get("question") or "")
        resume_phase = gate.payload.get("resume_phase")
        resume_phase = resume_phase if resume_phase in ("PLAN", "ACTIVE") else None
        if _claimed_gate is None:
            self._store.remove_controller_gate(thread_id, gate.gate_id)
        # PERSIST + broadcast (mirror write_chat_breadcrumb): a bare broadcast dies on
        # reload, leaving no record of the Q the agent asked or the A the user gave.
        self._write_breadcrumb(
            thread_id, channel_id, f"❓ {question} → {answer}",
            authorization={"kind": "clarify_answer",
                           "text": f"agent asked: {question} / user answered: {answer}"})

        # Re-enter: the answer is the user's reply, seeded onto prior history. goal stays
        # the original goal (the answer rides as history, not as the goal).
        review = self._step_review_by_thread.get(thread_id)
        turn_id = uuid4().hex
        seed_history = (self._seed_for(thread_id) or []) + [
            {"role": "user", "content": self._fold_notices(thread_id, turn_id, answer)}]
        outcome = await self._run_loop(
            thread_id, channel_id, goal, seed_history=seed_history,
            step_review=review, phase=resume_phase, turn_id=turn_id,
            edit_is_resume=(resume_phase == "ACTIVE"), continuation=True)
        await self._finish(
            thread_id, channel_id, outcome, step_review=review, turn_id=turn_id)
