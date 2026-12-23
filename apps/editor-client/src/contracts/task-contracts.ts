import { z } from "zod";
import type { ClaudeAccount, ClaudeSignIn, ClaudeModel } from "./claude-contracts.js";
import { DiagnosticsSchema, PlanSchema } from "../domain/schemas.js";
import type { PatchOperation, PlanDocument, TaskRecord, TaskStatus } from "../domain/types.js";

export type { PatchOperation, PlanDocument, TaskRecord, TaskStatus };

export const TaskStatusSchema = z.enum([
  "QUEUED",
  "CONTEXT_READY",
  "AWAITING_PLAN_APPROVAL",
  "PLANNED",
  "EXECUTING",
  "AWAITING_SCOPE_DECISION",
  "AWAITING_STEP_REVIEW",
  "VALIDATING",
  "REPAIRING",
  "AWAITING_VALIDATION_DECISION",
  "AWAITING_COMMAND_DECISION",
  "VALIDATED",
  "READY_FOR_REVIEW",
  "PROMOTING",
  "SUCCEEDED",
  "FAILED",
  "ABORTED"
]);

export const TaskSubmissionSchema = z.object({
  goal: z.string().min(1),
  workspacePath: z.string().min(1),
  mode: z.enum(["inline", "file_edit", "project_edit", "autonomous"])
});

// Durable lifecycle telemetry (Tier B). camelCase mirror of backend FailureSummary/
// RunSummary; lets the Error/Review cards render from state on reload.
export const FailureSummarySchema = z.object({
  stepId: z.string().nullable().optional(),
  stepIndex: z.number().int().nullable().optional(),
  errorClass: z.string(),
  message: z.string()
});
export type FailureSummary = z.infer<typeof FailureSummarySchema>;

export const RunSummarySchema = z.object({
  stepsCompleted: z.number().int(),
  stepsTotal: z.number().int(),
  deviations: z.array(z.string()).default([])
});
export type RunSummary = z.infer<typeof RunSummarySchema>;

// LLM-authored narrative of the run (headline + points), for the Review/Error cards.
export const TaskNarrativeSchema = z.object({
  outcome: z.enum(["succeeded", "failed", "aborted"]),
  headline: z.string(),
  points: z.array(z.string()).default([])
});
export type TaskNarrative = z.infer<typeof TaskNarrativeSchema>;

export const TaskViewSchema = z.object({
  taskId: z.string().min(1),
  status: TaskStatusSchema,
  goal: z.string().min(1),
  modifiedFiles: z.array(z.string()),
  diagnostics: DiagnosticsSchema,
  planMarkdown: z.string().optional(),
  resumeOfTaskId: z.string().optional(),
  failureSummary: FailureSummarySchema.nullable().optional(),
  runSummary: RunSummarySchema.nullable().optional(),
  taskNarrative: TaskNarrativeSchema.nullable().optional()
});

export const TaskResultSchema = z.object({
  taskId: z.string().min(1),
  status: TaskStatusSchema,
  plan: PlanSchema.optional(),
  planMarkdown: z.string().optional(),
  patch: z.unknown().optional(),
  modifiedFiles: z.array(z.string()),
  diagnostics: DiagnosticsSchema,
  promotedAt: z.string().nullable().optional(),
  shadowWorkspacePath: z.string().nullable().optional(),
  resumeOfTaskId: z.string().optional(),
  failureSummary: FailureSummarySchema.nullable().optional(),
  runSummary: RunSummarySchema.nullable().optional(),
  taskNarrative: TaskNarrativeSchema.nullable().optional()
});

export const ResumeTaskRequestSchema = z.object({
  stage: z.enum(["plan", "feedback", "execute", "validate"]),
  budgetOverride: z.object({
    maxIterations: z.number().int().optional(),
    maxTokens: z.number().int().optional(),
    maxFilesTouched: z.number().int().optional(),
    maxRuntimeMs: z.number().int().optional()
  }).optional()
});

export const ResumeTaskResponseSchema = z.object({
  taskId: z.string().min(1),
  resumeOfTaskId: z.string().min(1)
});

export const ScopeDecisionRequestSchema = z.object({
  decision: z.enum(["approve", "reject"]),
  files: z.array(z.string()).default([]),
  remember: z.boolean().default(false)
});

export const StepDecisionRequestSchema = z.object({
  decision: z.enum(["accept", "discard"])
});

export const ScopeDecisionResponseSchema = z.object({
  taskId: z.string().min(1),
  status: TaskStatusSchema
});

export const ValidationDecisionRequestSchema = z.object({
  decision: z.enum(["accept", "reject"])
});

export const ValidationDecisionResponseSchema = z.object({
  taskId: z.string().min(1),
  status: TaskStatusSchema
});

export const CommandDecisionSchema = z.object({
  approve: z.boolean(),
  remember: z.boolean().default(false),
  scope: z.enum(["exact", "prefix", "binary"]).default("exact"),
  // For approve+remember: the rule value the UI chose (shlex-joined leading
  // tokens for "prefix", full shlex-join for "exact"; omitted for "binary",
  // engine derives basename). Mirrors backend CommandDecision.rule_value.
  ruleValue: z.string().optional(),
});

export const CommandDecisionResponseSchema = z.object({
  taskId: z.string().min(1),
  status: TaskStatusSchema
});

export type TaskSubmission = z.infer<typeof TaskSubmissionSchema>;
export type TaskView = z.infer<typeof TaskViewSchema>;
export type TaskResult = z.infer<typeof TaskResultSchema>;
export type ResumeTaskRequest = z.infer<typeof ResumeTaskRequestSchema>;
export type ResumeTaskResponse = z.infer<typeof ResumeTaskResponseSchema>;
export type ScopeDecisionRequest = z.infer<typeof ScopeDecisionRequestSchema>;
export type ScopeDecisionResponse = z.infer<typeof ScopeDecisionResponseSchema>;
export type StepDecisionRequest = z.infer<typeof StepDecisionRequestSchema>;
export type ValidationDecisionRequest = z.infer<typeof ValidationDecisionRequestSchema>;
export type ValidationDecisionResponse = z.infer<typeof ValidationDecisionResponseSchema>;
export type CommandDecision = z.infer<typeof CommandDecisionSchema>;
export type CommandDecisionResponse = z.infer<typeof CommandDecisionResponseSchema>;

// User decision on an mcp_tool approval gate (chat controller). Remember persists
// the exact (server, tool) pair to the workspace's approved-mcp-tools.json.
export interface McpToolDecision {
  approve: boolean;
  remember: boolean;
}

export interface DiffEntry {
  path: string;
  additions: number;
  deletions: number;
  tempPath: string;
}

export type StreamEvent =
  | { type: "operation_success"; payload: { op_type: string; path: string } }
  | { type: "operation_error"; payload: { op_type: string; path: string; error: string } }
  // done carries {status} when the engine reaches a terminal/pause state (engine.py:1550) and {} on bare pause paths
  | { type: "done"; payload: { status?: string } }
  | { type: "tool_call"; payload: { tool: string; thought: string; iteration?: number; phase?: string; args?: Record<string, unknown>; call_index?: number } }
  | { type: "tool_result"; payload: { tool?: string; output: string; is_error: boolean; iteration?: number; call_index?: number; hidden_chars?: boolean } }
  | { type: "planning_tool_call"; payload: { tool: string; thought: string; iteration: number; args?: Record<string, unknown> } }
  | { type: "planning_tool_result"; payload: { tool: string; output: string; is_error: boolean; iteration: number } }
  | { type: "explore_tool_result"; payload: { tool: string; output: string; is_error: boolean } }
  | { type: "planning_thinking_chunk"; payload: { chunk: string; iteration: number } }
  | { type: "planning_complete"; payload: { files_examined: string[]; confidence: string } }
  | { type: "revision_needed"; payload: { step_id: string; reason: string; evidence: string } }
  | { type: "patch_applied"; payload: { step_id: string; phase: string; touched_files: string[] } }
  | { type: "patch_failed"; payload: { step_id: string; error: string } }
  | { type: "step_started"; payload: { step_id: string; step_title: string; step_index: number; total_steps: number } }
  | { type: "scope_extension_requested"; payload: { decision_id: string; files: string[]; reason: string; step_id: string } }
  | { type: "validation_decision_requested"; payload: { task_id: string; diagnostics: Array<{ source: string; message: string; level: string }> } }
  | { type: "command_approval_requested"; payload: { decision_id: string; command: string; args: string[]; cwd: string; step_id: string } }
  | { type: "mcp_approval_requested"; payload: { server: string; tool: string; args: Record<string, unknown> } }
  | { type: "tool_thinking_chunk"; payload: { chunk: string } }
  | { type: "chat_agent_thinking"; payload: { message: string } }
  | { type: "chat_agent_thinking_chunk"; payload: { chunk: string } }
  | { type: "explore_tool_call"; payload: { tool: string; args: Record<string, unknown>; thought?: string } }
  | { type: "intent_classified"; payload: { intent: string; rationale: string; likely_targets: string[] } }
  | { type: "chat_response"; payload: { chunk: string } }
  | { type: "chat_done"; payload: Record<string, never> }
  | { type: "task_card"; payload: { task_id: string } }
  | { type: "plan_card"; payload: { task_id: string; plan_markdown: string } }
  | { type: "task_status_changed"; payload: { task_id: string; status: string; plan_markdown?: string; message?: string } }
  | { type: "diff_ready"; payload: { task_id: string; diff_entries: DiffEntry[]; thinking_log: string[]; completed_steps: number; total_steps: number; resolved?: "applied" | "discarded" } }
  | { type: "thread_title_updated"; payload: { thread_id: string; title: string } }
  | { type: "step_review_requested"; payload: { step_id: string; step_title: string; diff_entries: DiffEntry[] } }
  | { type: "env_profile_building"; payload: { workspace_root: string } }
  | { type: "env_profile_built"; payload: { ecosystems_count: number; bootstrap_needed: boolean } }
  | { type: "env_install_running"; payload: { scope_key: string; command: string } }
  | { type: "env_install_done"; payload: { scope_key: string; exit_ok: boolean; tail: string } }
  | { type: "chat_breadcrumb"; payload: { text: string; task_id: string; edit_outcome?: boolean } }
  | { type: "chat_progress"; payload: { note: string } }
  // A saved voice exchange or narration (wire shape; parse with parseWireChatMessage).
  | { type: "chat_voice_message"; payload: { message: Record<string, unknown> } }
  | { type: "memory_compacted"; payload: { evicted: number; anchor_version: number } }
  | { type: "agent_started"; payload: { agent_id: string; parent_agent_id: string | null; depth: number; name: string; label: string } }
  | { type: "agent_status"; payload: { agent_id: string; status: string } }
  | { type: "agent_finished"; payload: { agent_id: string; status: string; files_changed: string[] } }
  | { type: "agent_dispatch"; payload: { message: Record<string, unknown> } }
  // Durable messages carried live (spec §6): a resume, a notice-turn marker, a team.
  | { type: "agent_message" | "notice" | "team_created"; payload: { message: Record<string, unknown> } }
  // Team channel (chat:{thread}:team:{team}); seq = the post's seq.
  | { type: "team_post"; payload: { post: Record<string, unknown> } }
  | { type: "team_activity"; payload: { event: Record<string, unknown> } }
  | { type: "team_phase"; payload: { phase: string; round: number; paused_reason: string | null; mode?: string | null; run_id?: number; workflow_revision?: number; history_revision?: number; resume_phase?: string | null; result_seq?: number | null; result_summary?: Record<string, unknown> | null; deliverable?: { kind: string; description: string } | null; pending_lead_request_seq?: number | null; lead_exchange_status?: string | null } }
  | { type: "retry_status"; payload: { attempt: number; max_attempts: number; reason: string; message: string } }
  // Live token counts DURING a model call, ~6/sec. `thinking` climbs during
  // reasoning, then `output` climbs — the transition that otherwise looks like
  // a hang, since content deltas are accumulated silently until the call returns.
  // `input` is the prompt size, reported before the first delta — prefill produces
  // none, so without it the counter reads zero for most of a large call's wall time
  // and a slow turn is indistinguishable from a wedged one. `exact` is false while
  // the counts are chars/4 estimates and true once the provider's own usage lands.
  | {
      type: "token_progress";
      payload: {
        thinking: number;
        output: number;
        input: number | null;
        exact: boolean;
      };
    }
  // A failed edit has its own channel rather than chat_agent_thinking: a
  // preflight/engine error is not model reasoning and must not render as a
  // numbered reasoning step (same rule as retry_status).
  | { type: "context_usage"; payload: ContextUsage }
  | { type: "edit_failed"; payload: { reason: string; ops: number } };

/** What a channel subscription yields: a sub-agent channel's events carry a seq. */
export type SequencedStreamEvent = StreamEvent & { seq?: number };

// Backward-compat alias
export type PatchStreamEvent = StreamEvent;

// ── Chat types ────────────────────────────────────────────────────────────

export const ChatMessageSchema = z.object({
  role: z.enum(["user", "agent"]),
  content: z.string(),
  // Stable rewind anchor. Absent/null on messages persisted before rewind shipped.
  id: z.string().nullable().optional(),
  type: z.enum(["text", "plan_card", "diff_card", "diff_summary", "task_card", "scope_card", "validation_card", "command_card", "agent_dispatch", "notice", "agent_message", "team_created"]).default("text"),
  taskId: z.string().nullable().optional(),
  timestamp: z.string(),
  metadata: z.record(z.unknown()).default({}),
});
export type ChatMessage = z.infer<typeof ChatMessageSchema>;

// A sub-agent of a dispatch (spec §11.1, §11.3). `now`/`toolCount` exist only on /live
// (an in-flight turn); the routes' list view omits them.
export const AgentSummarySchema = z.object({
  agentId: z.string(),
  turnId: z.string().optional(),
  parentAgentId: z.string().nullable(),
  depth: z.number(),
  name: z.string(),
  label: z.string(),
  status: z.string(),
  now: z.string().default(""),
  toolCount: z.number().default(0),
  filesChangedCount: z.number(),
  startedAt: z.string().nullable(),
  endedAt: z.string().nullable(),
  reportPreview: z.string().default(""),
  // Change only at activation boundaries (spec §6): a resume re-lights the row.
  activationCount: z.number().default(0),
  teamId: z.string().nullable().default(null),
  dispatcherId: z.string().nullable().default(null),
  onFinish: z.string().nullable().default(null),
  activationStartedAt: z.string().nullable().default(null),
  activationEndedAt: z.string().nullable().default(null),
});
export type AgentSummary = z.infer<typeof AgentSummarySchema>;

export const AgentDetailSchema = AgentSummarySchema.extend({
  prompt: z.string(),
  report: z.string(),
  filesChanged: z.array(z.string()),
  staleRefusals: z.number(),
  transcript: z.array(ChatMessageSchema),
  lastSeq: z.number(),
});
export type AgentDetail = z.infer<typeof AgentDetailSchema>;

// Agent teams (spec v2 §7, §9). A post's author and kind come from columns, never from
// its text — the UI renders them from these fields only (§3.10).
export const TeamPostSchema = z.object({
  teamId: z.string(),
  seq: z.number(),
  author: z.string(),
  kind: z.string(),
  recipient: z.string().nullable(),
  text: z.string(),
  mentions: z.array(z.string()).default([]),
  refId: z.string().nullable(),
  round: z.number().nullable(),
  payload: z.record(z.unknown()).default({}),
  closed: z.string().nullable(),
  createdAt: z.string(),
});
export type TeamPost = z.infer<typeof TeamPostSchema>;

// Spec 2026-10-05 §4: lifecycle facts for the journey view. Payload keys stay snake_case.
export const TeamActivitySchema = z.object({
  teamId: z.string(),
  aseq: z.number(),
  at: z.string(),
  label: z.string(),
  kind: z.string(),
  activation: z.number().nullable(),
  causeSeq: z.number().nullable(),
  payload: z.record(z.unknown()).default({}),
});
export type TeamActivity = z.infer<typeof TeamActivitySchema>;

const TeamMemberLastSchema = z.object({
  kind: z.string(),
  at: z.string(),
  causeSeq: z.number().nullable(),
  by: z.string().nullable(),
  status: z.string().nullable(),
  activation: z.number().nullable(),
  waitingOn: z.array(z.string()).default([]),
});

// Token usage (GET /chat/threads/{id}/usage): persisted plus in-flight counts.
export const TokenUsageSchema = z.object({
  requests: z.number().int().nonnegative(),
  input: z.number().int().nonnegative(),
  output: z.number().int().nonnegative(),
  cached: z.number().int().nonnegative(),
});
export type TokenUsage = z.infer<typeof TokenUsageSchema>;

export const ThreadUsageSchema = z.object({
  total: TokenUsageSchema.nullable(),
  main: TokenUsageSchema.nullable(),
  agents: z.record(z.string(), TokenUsageSchema),
  // Team id → its total and each member's usage (a member's includes its helpers').
  teams: z.record(z.string(), z.object({
    total: TokenUsageSchema,
    members: z.record(z.string(), TokenUsageSchema),
  })),
  // The Auto approval judge's calls in this thread (wire key auto_review); absent on
  // backends without Auto, null when the judge has not run.
  autoReview: TokenUsageSchema.nullable().optional(),
});
export type ThreadUsage = z.infer<typeof ThreadUsageSchema>;

// Additive workflow metadata. Missing legacy mode conveys no execution authorization.
export const TeamWorkflowSchema = z.object({
  mode: z.enum(["deliberate", "deliberate_and_implement", "implement"]).nullable().catch(null).default(null),
  deliverable: z.object({ kind: z.string(), description: z.string() }).nullable().default(null),
  runId: z.number().int().positive().default(1),
  workflowRevision: z.number().int().nonnegative().default(0),
  historyRevision: z.number().int().nonnegative().default(0),
  resultSeq: z.number().int().nullable().default(null),
  resultSummary: z.object({
    seq: z.number(), runId: z.number(), summary: z.string(), outcome: z.string(),
    kind: z.string().nullable().optional(),
  }).nullable().default(null),
  pendingLeadRequestSeq: z.number().int().nullable().default(null),
  leadExchangeStatus: z.string().nullable().default(null),
  resumePhase: z.string().nullable().default(null),
});
export type TeamWorkflow = z.infer<typeof TeamWorkflowSchema>;

const TeamPresentationSchema = z.object({
  latest: z.object({
    kind: z.enum(["post", "activity"]), label: z.string(), text: z.string(), at: z.string(),
    event: z.string().optional(), status: z.string().nullable().optional(),
  }).nullable().default(null),
  counts: z.object({
    posts: z.number(),
    proposals: z.array(z.object({ id: z.string(), agree: z.number(), object: z.number(),
                                  pending: z.number() })),
  }).default({ posts: 0, proposals: [] }),
  roundProgress: z.object({
    round: z.number(), members: z.array(z.string()), reported: z.array(z.string()),
  }).nullable().default(null),
});

export const TeamSummarySchema = z.object({
  ...TeamWorkflowSchema.shape,
  ...TeamPresentationSchema.shape,
  teamId: z.string(),
  name: z.string(),
  // The member who alone proposes (spec 2026-10-07 lead proposer); null for older teams.
  lead: z.string().nullable().default(null),
  goal: z.string(),
  phase: z.string(),
  round: z.number(),
  maxRounds: z.number(),
  pausedReason: z.string().nullable(),
  members: z.array(z.object({
    label: z.string(), agentId: z.string(), status: z.string(),
    name: z.string().default(""), description: z.string().default(""),
    assignment: z.object({ member: z.string(), part: z.string(), files: z.array(z.string()),
                           fix: z.array(z.string()).optional() })
      .nullable().default(null),
    assignmentDone: z.boolean().default(false),
  })),
  openProposals: z.array(z.object({
    id: z.string(), author: z.string(), text: z.string(),
    stances: z.record(z.string(), z.string()),
  })),
  usage: z.object({ requests: z.number(), budget: z.number(),
    runRequests: z.number().optional(), runBudget: z.number().optional() }),
  createdAt: z.string(),
  endReason: z.string().nullable().default(null),
  approvalGate: z.boolean().default(false),
  adoptedProposalId: z.string().nullable().default(null),
});
export type TeamSummary = z.infer<typeof TeamSummarySchema>;

export const TeamDetailSchema = TeamSummarySchema.extend({
  posts: z.array(TeamPostSchema),
  lastSeq: z.number(),
  activity: z.array(TeamActivitySchema).default([]),
  lastAseq: z.number().default(0),
});
export type TeamDetail = z.infer<typeof TeamDetailSchema>;

// /live carries only slow-changing team fields (the dedup signature must not churn).
export const TeamLiveSchema = z.object({
  ...TeamWorkflowSchema.shape,
  ...TeamPresentationSchema.shape,
  teamId: z.string(),
  name: z.string(),
  lead: z.string().nullable().default(null),
  phase: z.string(),
  round: z.number(),
  maxRounds: z.number(),
  pausedReason: z.string().nullable(),
  members: z.array(z.object({
    label: z.string(), agentId: z.string(), status: z.string(),
    last: TeamMemberLastSchema.nullable().default(null),
  })),
});
export type TeamLive = z.infer<typeof TeamLiveSchema>;

export const ChatThreadSummarySchema = z.object({
  threadId: z.string(),
  workspacePath: z.string(),
  title: z.string(),
  createdAt: z.string(),
  // Enriched list fields (chat UI v2 Tier A) -- optional so a bare summary
  // (e.g. POST /chat/threads response) still parses.
  updatedAt: z.string().optional(),
  messageCount: z.number().optional(),
  status: z.enum(["running", "review", "done", "failed"]).nullable().optional(),
  // Missing on older backends means unknown, not idle.
  turnActive: z.boolean().optional(),
  pendingGates: z.number().int().nonnegative().optional(),
  gateKinds: z.array(z.string().min(1).max(128)).max(64).optional(),
  // Queued, running or gate-parked agents (spec §6) — a count, not a status value.
  agentsRunning: z.number().default(0),
});
export type ChatThreadSummary = z.infer<typeof ChatThreadSummarySchema>;

export const ChatThreadSchema = z.object({
  threadId: z.string(),
  workspacePath: z.string(),
  title: z.string(),
  messages: z.array(ChatMessageSchema),
  touchedFiles: z.array(z.string()),
});
export type ChatThread = z.infer<typeof ChatThreadSchema>;

// ── Chat rewind ───────────────────────────────────────────────────────────
// A rewind is destructive, so preview and execute are separate calls: the confirm
// dialog cannot be built from a request that already did the work.

export const RewindPreviewSchema = z.object({
  messages: z.number(),
  files: z.number(),
  commandsRun: z.number(),
  // Non-null means the POST will 409 — a task in the span is still running.
  blockedByTask: z.string().nullable().default(null),
  // Agents still running also refuse the POST (spec §8.10); the dialog names them.
  blockedByAgents: z.array(z.string()).default([]),
  // Named, never killed: exec sessions are background shells.
  sessions: z.array(z.object({ id: z.string(), command: z.string() })).default([]),
});
export type RewindPreview = z.infer<typeof RewindPreviewSchema>;

export const RewindResultSchema = z.object({
  restoredFiles: z.array(z.string()).default([]),
  deletedFiles: z.array(z.string()).default([]),
  // Captured-as-too-large: reported as not restored rather than restored wrong.
  oversizeFiles: z.array(z.string()).default([]),
  failed: z.array(z.object({ path: z.string(), error: z.string() })).default([]),
  removedMessages: z.number(),
  prefillText: z.string().default(""),
  retiredMemories: z.number().default(0),
});
export type RewindResult = z.infer<typeof RewindResultSchema>;

// ── Review baselines (desktop Changes, "since a checkpoint") ─────────────
// Read-only views of rewind checkpoints. A baseline is exactly what a rewind to that
// checkpoint would restore (the oldest captured pre-state per path), so the Changes
// view and the rewind can never disagree. Older backends lack the routes: the methods
// are optional and a 404 means "unavailable", never "no changes".

export const CapturedFileSchema = z.object({
  path: z.string(),
  // false: the turn created it, so the baseline is "did not exist".
  existed: z.boolean(),
  // true: too large to snapshot; the baseline cannot be shown.
  oversize: z.boolean().default(false),
});
export type CapturedFile = z.infer<typeof CapturedFileSchema>;

export const CheckpointSummarySchema = z.object({
  seq: z.number().int(),
  // Continuation turns fold into the same checkpoint, so one anchor can cover several turns.
  anchorMessageId: z.string(),
  turnId: z.string(),
  createdAt: z.string(),
  files: z.array(CapturedFileSchema),
});
export type CheckpointSummary = z.infer<typeof CheckpointSummarySchema>;

export const BaselineEntrySchema = CapturedFileSchema.extend({ fromSeq: z.number().int() });
export type BaselineEntry = z.infer<typeof BaselineEntrySchema>;

// Each state carries exactly its own facts: captured has bytes whose length is `size`,
// too_large has a size and no bytes, the rest have neither. Anything else is malformed.
const baselineIdentity = { path: z.string().min(1), fromSeq: z.number().int().nonnegative() };
const noBytes = (state: "absent" | "oversize" | "missing" | "unavailable") =>
  z.object({ ...baselineIdentity, state: z.literal(state), size: z.null() }).strict();
export const BaselineFileSchema = z.discriminatedUnion("state", [
  z.object({ ...baselineIdentity, state: z.literal("captured"), size: z.number().int().nonnegative(), content: z.instanceof(Uint8Array) }).strict(),
  z.object({ ...baselineIdentity, state: z.literal("too_large"), size: z.number().int().positive() }).strict(),
  noBytes("absent"), noBytes("oversize"), noBytes("missing"),
  // The backend cannot read retained bytes safely on this platform.
  noBytes("unavailable"),
]).superRefine((file, context) => {
  if (file.state === "captured" && file.content.length !== file.size) {
    context.addIssue({ code: z.ZodIssueCode.custom, message: "Baseline size does not match its content." });
  }
});
export type BaselineFile = z.infer<typeof BaselineFileSchema>;

export const ChatEventSchema = z.object({
  type: z.string(),
  payload: z.record(z.unknown()).default({}),
  // A sub-agent channel stamps a monotonic seq (spec §5.5); other channels omit it.
  seq: z.number().optional(),
});
export type ChatEvent = z.infer<typeof ChatEventSchema>;

// Which sub-agent raised a gate (spec §4.5); null on the main agent's gates.
export const GateAgentSchema = z.object({
  id: z.string(),
  label: z.string(),
  name: z.string(),
});
export type GateAgent = z.infer<typeof GateAgentSchema>;

// One gate a thread is waiting on (mirrors backend PendingGate). A thread can hold
// several at once (spec §4.5), each addressed by gateId: a uuid for controller gates,
// "task:{taskId}:{kind}" for task-derived gates. "mode"/"edit"/"clarify"/"mcp_tool" are
// controller gates (no task) — the Zod enum is the RUNTIME gate: a kind missing here
// makes ThreadLiveStateSchema.parse() throw, which pollThreadLiveState swallows, so the
// gate silently never renders.
export const GateTeamSchema = z.object({ id: z.string(), name: z.string() });

export const PendingGateSchema = z.object({
  gateId: z.string(),
  kind: z.enum(["command", "step", "scope", "validation", "mode", "edit", "clarify", "mcp_tool",
                "team_plan"]),
  payload: z.record(z.unknown()).default({}),
  agent: GateAgentSchema.nullable().default(null),
  // A team's card (spec v2 §8.5): not the main agent's, so it never takes the composer.
  team: GateTeamSchema.nullable().default(null),
});
export type PendingGate = z.infer<typeof PendingGateSchema>;

// One item of the controller's live todo checklist (the write_todos ledger).
export const TodoItemSchema = z.object({
  title: z.string(),
  status: z.enum(["pending", "in_progress", "done", "blocked", "cancelled"]),
  note: z.string().optional().default(""),
});
export type TodoItem = z.infer<typeof TodoItemSchema>;

// One live exec session row on /live. STABLE by design (review fix #2):
// started_at instead of a ticking age_sec/unread_bytes — mutating fields here
// would flip the host's lastLiveSignature on every 1s poll and re-fire the
// whole render block at 1 Hz. The webview computes displayed age locally.
// Snake keys pass through unmapped (the memory-inspect signals convention).
export const SessionSummarySchema = z.object({
  id: z.string(),
  command: z.string(),
  status: z.enum(["running", "exited"]),
  exit_code: z.number().nullable(),
  started_at: z.number(),
});
export type SessionSummary = z.infer<typeof SessionSummarySchema>;

// The expandable PTY inspect payload (GET .../sessions/{id}/transcript).
// Served off an independent ring-buffer view — never advances the model cursor.
export const SessionTranscriptSchema = z.object({
  output_tail: z.string(),
  stdin_history: z.array(z.object({ ts: z.number(), chars: z.string() })),
  status: z.enum(["running", "exited"]),
  exit_code: z.number().nullable(),
});
export type SessionTranscript = z.infer<typeof SessionTranscriptSchema>;

// Why a thread's last turn stopped on the provider's account rules — a ChatGPT plan
// usage limit, an ineligible account, an ended sign-in (spec 2026-10-06 §5.4). Drives
// the access cards in the live slot. `kind` stays a plain string so a new backend kind
// degrades to the generic card instead of failing the whole /live parse.
export const ProviderAccessSchema = z.object({
  provider: z.string().optional(),
  kind: z.string(),
  message: z.string(),
  code: z.string().nullable().default(null),
  status: z.number().nullable().default(null),
  requestId: z.string().nullable().default(null),
});
export type ProviderAccess = z.infer<typeof ProviderAccessSchema>;

// ── Sign in with ChatGPT (spec 2026-10-06 §5.5). Never carries a token.
export const ChatGPTAccountSchema = z.object({
  registrationId: z.string(),
  label: z.string(),
  email: z.string().nullable(),
  name: z.string().nullable(),
  planEnabled: z.boolean(),
  signedIn: z.boolean(),
});
export type ChatGPTAccount = z.infer<typeof ChatGPTAccountSchema>;

export const ChatGPTSignInSchema = z.object({
  attemptId: z.string(),
  state: z.enum(["pending", "succeeded", "failed"]),
  registrationId: z.string().nullable(),
  planEnabled: z.boolean().nullable(),
  firstPlanSignIn: z.boolean(),
  reason: z.string().nullable(),
  message: z.string().nullable(),
});
export type ChatGPTSignIn = z.infer<typeof ChatGPTSignInSchema>;

export const ChatGPTModelSchema = z.object({
  slug: z.string(),
  displayName: z.string(),
  // The catalog's own window for the model; null when it doesn't say.
  contextWindow: z.number().nullable().default(null),
});
export type ChatGPTModel = z.infer<typeof ChatGPTModelSchema>;

// Dedicated MAIN request input, never ThreadUsage or plan quota. Preserve wire keys
// so SSE and /live pass through the same validation/acceptance path.
export const ContextUsageSchema = z.object({
  thread_id: z.string().min(1), process_id: z.string().min(1),
  provider: z.string(), model: z.string(), scope: z.literal("main"),
  generation: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
  revision: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
  turn_id: z.string().nullable(), request_id: z.string().nullable(),
  status: z.enum(["awaiting_request", "in_flight", "last_request", "invalidated", "unavailable"]),
  input_tokens: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER).nullable(),
  input_quality: z.enum(["estimated", "provider_reported", "unavailable"]),
  context_window: z.number().int().positive().max(Number.MAX_SAFE_INTEGER).nullable(),
  capacity_source: z.enum(["chatgpt_catalog", "claude_catalog", "configured", "unknown"]),
  observed_at: z.string().datetime({ offset: true }).nullable(),
}).superRefine((v, ctx) => {
  if ((v.input_tokens === null) !== (v.input_quality === "unavailable")
      || (v.context_window === null) !== (v.capacity_source === "unknown")
      || (["awaiting_request", "invalidated", "unavailable"].includes(v.status) && v.input_tokens !== null)
      || (v.input_tokens === null && v.observed_at !== null)
      || (v.input_tokens !== null && v.observed_at === null)
      || (v.provider === "chatgpt" && v.capacity_source === "configured")
      || (v.provider !== "chatgpt" && v.capacity_source === "chatgpt_catalog")
      || (v.provider === "claude_subscription" && v.capacity_source === "configured")
      || (v.provider !== "claude_subscription" && v.capacity_source === "claude_catalog")) {
    ctx.addIssue({ code: z.ZodIssueCode.custom, message: "Inconsistent context provenance" });
  }
});
export type ContextUsage = z.infer<typeof ContextUsageSchema>;
export function parseContextUsage(raw: unknown): ContextUsage | null {
  const parsed = ContextUsageSchema.safeParse(raw);
  return parsed.success ? parsed.data : null;
}

// A thread's current actionable state — what the UI polls and renders from.
// Resolved server-side from the thread's active task (GET /chat/threads/{id}/live),
// so reloads and resume task-id churn self-heal on the next poll.
export const ShellPolicySchema = z.enum(["ask", "allow_all", "auto"]);
export type ShellPolicy = z.infer<typeof ShellPolicySchema>;
// available=false with no reason means the startup check has not finished yet.
export const SandboxStatusSchema = z.object({
  enabled: z.boolean(), available: z.boolean(), reason: z.string().nullable(),
});
export type SandboxStatus = z.infer<typeof SandboxStatusSchema>;
export const SandboxConfigSchema = z.object({
  status: SandboxStatusSchema, defaultHosts: z.array(z.string()),
  hosts: z.array(z.string()), folders: z.array(z.string()),
});
export type SandboxConfig = z.infer<typeof SandboxConfigSchema>;
export const ApprovalStateSchema = z.discriminatedUnion("supported", [
  z.object({ supported: z.literal(true), autoAccept: z.boolean(), shellPolicy: ShellPolicySchema,
    // Policies this backend accepts; absent on backends that predate Auto.
    shellPolicies: z.array(z.string()).optional(),
    // Absent on backends that have no sandbox.
    sandbox: SandboxStatusSchema.optional(),
    version: z.number().int().nonnegative(), owned: z.boolean(), processId: z.string().min(1) }),
  z.object({ supported: z.literal(false) }),
]);
export type ApprovalState = z.infer<typeof ApprovalStateSchema>;
export type ApprovalSnapshot = Extract<ApprovalState, { supported: true }>;
export type ApprovalModeResult = ApprovalSnapshot & { autoResolvedEdits: number; background: number };
export interface SetApprovalModeOptions {
  autoAccept: boolean; shellPolicy: ShellPolicy; resolveWaiting: boolean;
  expectedProcessId: string; expectedVersion: number;
  /** Omitted = leave the sandbox switch as it is. */
  sandbox?: boolean;
}

/** Wire state and conflict details use the same authoritative policy shape. */
export function approvalFromWire(raw: unknown): ApprovalState | undefined {
  if (raw == null) return undefined;
  const v = raw as Record<string, unknown>;
  return ApprovalStateSchema.parse(v.supported === false ? { supported: false } : {
    supported: v.supported, autoAccept: v.auto_accept, shellPolicy: v.shell_policy,
    ...(v.shell_policies !== undefined ? { shellPolicies: v.shell_policies } : {}),
    ...(v.sandbox != null ? { sandbox: v.sandbox } : {}),
    version: v.version, owned: v.owned, processId: v.process_id,
  });
}

/** New admission authority. Existing list/live display defaults are not evidence. */
const activityIdentity = { version: z.literal(1), request_id: z.string().min(1).max(128),
  requested_workspace: z.string().min(1).max(8192) };
export const ProjectChatActivitySchema = z.discriminatedUnion("supported", [
  z.object({ ...activityIdentity, supported: z.literal(false), reason: z.string().min(1).max(128) }).strict(),
  z.object({ ...activityIdentity, supported: z.literal(true), process_id: z.string().min(1).max(128),
    workspace_path: z.string().min(1).max(8192), threads: z.array(z.object({
      thread_id: z.string().min(1).max(1024), turn_active: z.boolean(),
      agents_running: z.number().int().nonnegative().max(1000000), sessions_running: z.number().int().nonnegative().max(1024),
    }).strict()).max(1000) }).strict(),
]).refine(value => !value.supported || new Set(value.threads.map(thread => thread.thread_id)).size === value.threads.length,
  "Duplicate activity thread identity").transform(value => value.supported ? {
    version: value.version, supported: true as const, requestId: value.request_id, requestedWorkspace: value.requested_workspace,
    processId: value.process_id, workspacePath: value.workspace_path, threads: value.threads.map(thread => ({
      threadId: thread.thread_id, turnActive: thread.turn_active, agentsRunning: thread.agents_running, sessionsRunning: thread.sessions_running,
    })),
  } : { version: value.version, supported: false as const, requestId: value.request_id,
    requestedWorkspace: value.requested_workspace, reason: value.reason });
export type ProjectChatActivity = z.infer<typeof ProjectChatActivitySchema>;

/** Exact acceptance protocol; original values have one cross-runtime hash encoding. */
export const GateDecisionClaimSchema = z.object({
  version: z.literal(1), requestId: z.string().min(1).max(128).regex(/^[A-Za-z0-9-]+$/),
  processId: z.string().min(1).max(128), workspacePath: z.string().min(1).max(8192),
  gateId: z.string().min(1).max(1024), kind: z.enum(["mode", "clarify", "feedback"]),
  value: z.string().min(1).max(65536),
}).strict();
export type GateDecisionClaim = z.infer<typeof GateDecisionClaimSchema>;
export const GateDecisionIdentitySchema = GateDecisionClaimSchema.omit({ value: true }).extend({
  threadId: z.string().min(1).max(1024), payloadSha256: z.string().regex(/^[0-9a-f]{64}$/),
}).strict();
export type GateDecisionIdentity = z.infer<typeof GateDecisionIdentitySchema>;
export async function gateDecisionIdentity(threadId: string, input: GateDecisionClaim): Promise<GateDecisionIdentity> {
  const claim = GateDecisionClaimSchema.parse(input);
  // Python json.dumps([kind,value], ensure_ascii=True, separators=(",",":")):
  // escape every non-ASCII UTF-16 code unit, including astral surrogate pairs.
  const canonical = JSON.stringify([claim.kind, claim.value]).replace(/[\u007f-\uffff]/g,
    unit => `\\u${unit.charCodeAt(0).toString(16).padStart(4, "0")}`);
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonical));
  const { value: _value, ...identity } = claim;
  return GateDecisionIdentitySchema.parse({ ...identity, threadId,
    payloadSha256: Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("") });
}
export const GateDecisionReceiptWireSchema = z.object({
  version: z.literal(1), request_id: z.string().min(1).max(128).regex(/^[A-Za-z0-9-]+$/),
  process_id: z.string().min(1).max(128), workspace_path: z.string().min(1).max(8192),
  thread_id: z.string().min(1).max(1024), gate_id: z.string().min(1).max(1024),
  kind: z.enum(["mode", "clarify", "feedback"]), payload_sha256: z.string().regex(/^[0-9a-f]{64}$/),
  status: z.enum(["accepted", "launch_failed"]),
}).strict().transform(v => ({ version: v.version, requestId: v.request_id, processId: v.process_id,
  workspacePath: v.workspace_path, threadId: v.thread_id, gateId: v.gate_id, kind: v.kind,
  payloadSha256: v.payload_sha256, status: v.status }));
export type GateDecisionReceipt = z.infer<typeof GateDecisionReceiptWireSchema>;
export const GateDecisionLookupWireSchema = z.discriminatedUnion("found", [
  z.object({ version: z.literal(1), nonce: z.string().min(1).max(128), found: z.literal(false), receipt: z.null() }).strict(),
  z.object({ version: z.literal(1), nonce: z.string().min(1).max(128), found: z.literal(true), receipt: GateDecisionReceiptWireSchema }).strict(),
]);
export type GateDecisionLookup = z.infer<typeof GateDecisionLookupWireSchema>;

export const ConversationIntentSchema = z.enum(["auto", "question", "steer"]);
export type ConversationIntent = z.infer<typeof ConversationIntentSchema>;

export const ConversationReceiptSchema = z.object({
  message_id: z.string().min(1).max(128),
  turn_id: z.string().min(1).max(128),
  kind: z.enum(["reply", "steer", "clarify"]),
  text: z.string().max(8192),
  status: z.enum(["answered", "queued", "incorporated", "expired"]),
});
export type ConversationReceipt = z.infer<typeof ConversationReceiptSchema>;

/** What words mean for the approval card they were said to. It has no effect by itself: the desktop
 *  app carries it out. */
export const VoiceMeaningSchema = z.enum(["approve", "reject", "change", "stop", "unsure", "other"]);
export type VoiceMeaning = z.infer<typeof VoiceMeaningSchema>;

// The voice agent's decision for an utterance at a pause (side-effect free until committed).
export const VoiceDecisionSchema = z.object({
  decisionId: z.string().min(1).max(64),
  turn: z.enum(["complete", "cut_off", "thinking"]),
  action: z.enum(["listen", "reply", "clarify", "start_task", "steer"]),
  say: z.string().max(400),
  request: z.string().max(4000),
  turnId: z.string().min(1).max(128).nullable(),
  // Only for words said to a card; null when nobody could tell what they meant.
  meaning: VoiceMeaningSchema.nullable().optional(),
});
export type VoiceDecision = z.infer<typeof VoiceDecisionSchema>;

export const VoiceCommitResultSchema = z.discriminatedUnion("action", [
  // `say` replaces the decision's: only the commit knows whether a card was still open.
  z.object({ action: z.enum(["listen", "reply", "clarify"]), say: z.string().max(400).optional() }),
  z.object({ action: z.literal("steer"), receipt: ConversationReceiptSchema }),
  z.object({ action: z.literal("start_task"), message: z.string().min(1).max(4000), voiceRequest: z.string().max(4000) }),
]);
export type VoiceCommitResult = z.infer<typeof VoiceCommitResultSchema>;

export interface VoiceDecideRequest {
  utterance: string;
  silenceMs: number;
  finalCall: boolean;
  expectedProcessId: string;
  /** The user's voice model for the current provider; absent = automatic. */
  voiceModel?: string;
  /** God mode's approval card that these words were said to; absent = none. */
  cardId?: string;
}

export interface VoiceNarrateRequest {
  heard: string;
  answer: string;
  expectedProcessId: string;
  voiceModel?: string;
}

export interface ConversationRequest {
  message_id: string;
  text: string;
  intent: ConversationIntent;
  expected_turn_id: string;
  expected_process_id: string;
}

export const ThreadLiveStateSchema = z.object({
  approval: ApprovalStateSchema.optional(),
  gateClaimVersion: z.literal(1).nullable().optional(),
  processId: z.string().min(1).nullable().optional(),
  contextUsage: ContextUsageSchema.nullable().optional(),
  activeTaskId: z.string().nullable(),
  status: z.string().nullable(),
  // Every pending gate, controller gates first (spec §4.5).
  pendingGates: z.array(PendingGateSchema).default([]),
  plan: z.record(z.unknown()).nullable(),
  // True while a controller turn / held-open controller gate is in flight (durable
  // input-disable signal that survives a webview reload). Absent on legacy payloads → false.
  turnActive: z.boolean().default(false),
  activeTurnId: z.string().min(1).nullable().optional(),
  // Durable lifecycle telemetry (Tier B): drives the Error/Review cards from poll state.
  failureSummary: FailureSummarySchema.nullable().optional(),
  runSummary: RunSummarySchema.nullable().optional(),
  taskNarrative: TaskNarrativeSchema.nullable().optional(),
  todos: z.array(TodoItemSchema).nullable().optional(),
  sessions: z.array(SessionSummarySchema).nullable().optional(),
  agents: z.array(AgentSummarySchema).nullable().optional(),
  agentsRunning: z.number().default(0),
  // Live teams (spec v2 §9). Null when there are none.
  teams: z.array(TeamLiveSchema).nullable().default(null),
  // A notice turn keeps the composer usable (spec §5.3).
  turnKind: z.enum(["user", "notice"]).nullable().default(null),
  // A change the host did not stream triggers a transcript reconcile (spec §6).
  messageCount: z.number().default(0),
  providerAccess: ProviderAccessSchema.nullable().default(null),
});
export type ThreadLiveState = z.infer<typeof ThreadLiveStateSchema>;

export const ReasoningEffortSchema = z.enum(["off", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]);
export type ReasoningEffort = z.infer<typeof ReasoningEffortSchema>;

// Tri-state by omission: a rung in neither collection is UNKNOWN — the endpoint's
// capability is unverified, which the chip renders differently from "unsupported".
export const EffortSupportSchema = z.object({
  supported: z.array(ReasoningEffortSchema),
  unsupported: z.record(z.string(), z.string()),
  control: z.object({
    options: z.array(z.object({
      value: ReasoningEffortSchema,
      label: z.string(),
      description: z.string(),
      state: z.enum(["supported", "unsupported", "unknown"]),
    })),
    source: z.enum(["catalog", "transport", "fallback"]),
    default: ReasoningEffortSchema.nullable(),
    reason: z.string().nullable(),
  }).optional(),
});
export type EffortSupport = z.infer<typeof EffortSupportSchema>;

// Backend feature-flag capabilities (GET /v1/config) — drives task-path UI gating.
export const BackendConfigSchema = z.object({
  localModels: z.object({
    embedder: z.object({
      state: z.enum(["disabled", "loading", "ready", "unavailable"]),
      error: z.string().nullable().optional(),
    }),
    reranker: z.object({
      state: z.enum(["disabled", "loading", "ready", "unavailable"]),
      error: z.string().nullable().optional(),
    }),
  }).optional(),
  approval: ApprovalStateSchema.optional(),
  shellPolicy: ShellPolicySchema.optional(),
  taskSubsystemEnabled: z.boolean(),
  chatControllerEnabled: z.boolean(),
  memoryEnabled: z.boolean(),
  skillsEnabled: z.boolean(),
  mcpEnabled: z.boolean(),
  subagentsEnabled: z.boolean().default(false),
  teamsEnabled: z.boolean().default(false),
  // Repository files that change Crucible's behavior need trust (prompt-injection Phase 1).
  injectionDefense: z.boolean().default(false),
  // Current reasoning provider (null when the backend runs scripted / pre-P4).
  // contextWindow is the window compaction is actually using right now — seeded
  // from CRUCIBLE_MEMORY_WINDOW_TOKENS at startup, overwritten by a settings save.
  provider: z.object({
    backend: z.string(),
    model: z.string(),
    // The composer shows "Using ChatGPT plan · Manage usage" when true.
    usesChatgptPlan: z.boolean().default(false),
    contextWindow: z.number().nullable().optional(),
    reasoningEffort: ReasoningEffortSchema.nullable().optional(),
    reasoningEffortNote: z.string().nullable().optional(),
    reasoningEffortSupport: EffortSupportSchema.optional(),
  }).nullable().optional(),
});
export type BackendConfig = z.infer<typeof BackendConfigSchema>;

export const SkillSummarySchema = z.object({
  name: z.string(),
  description: z.string(),
  // False while the project's skills aren't trusted; older backends omit it.
  trusted: z.boolean().default(true),
});
export type SkillSummary = z.infer<typeof SkillSummarySchema>;

// ── Trust for repository files that change Crucible's behavior (prompt-injection Phase 1).
export const TrustKindSchema = z.enum([
  "agents_md", "skills", "mcp", "approved_commands", "approved_mcp_tools",
  "approved_web_fetch", "approved_web_search",
]);
export type TrustKind = z.infer<typeof TrustKindSchema>;
export const ProjectTrustFileSchema = z.object({
  kind: TrustKindSchema,
  state: z.enum(["absent", "trusted", "untrusted"]),
  sha256: z.string().nullable(),
  // Invisible characters arrive as visible ⟦U+XXXX⟧ markers.
  content: z.string().nullable(),
  diffBase: z.string().nullable(),
});
export type ProjectTrustFile = z.infer<typeof ProjectTrustFileSchema>;
export const ProjectTrustSchema = z.object({ files: z.array(ProjectTrustFileSchema) });
export type ProjectTrust = z.infer<typeof ProjectTrustSchema>;

// ── Settings › Agents (sub-agents v2 §10). tools: null = all tools, distinct from [].
export const AgentDefinitionViewSchema = z.object({
  name: z.string(),
  description: z.string(),
  tools: z.array(z.string()).nullable(),
  disallowedTools: z.array(z.string()),
  permission: z.string(),
  declaredPermission: z.string(),
  model: z.string(),
  maxTurns: z.number().nullable(),
  skills: z.array(z.string()),
  source: z.enum(["crucible", "claude", "user_claude", "builtin"]),
  path: z.string().nullable(),
  sha256: z.string().nullable(),
  trust: z.enum(["trusted", "capped"]),
  active: z.boolean(),
  warnings: z.array(z.string()),
  shadowedBy: z.string().nullable(),
  persona: z.string(),
  content: z.string().nullable(),
});
export type AgentDefinitionView = z.infer<typeof AgentDefinitionViewSchema>;

export const AgentCatalogSchema = z.object({
  agents: z.array(AgentDefinitionViewSchema),
  skipped: z.array(z.object({ path: z.string(), reason: z.string() })),
  availableTools: z.array(z.string()),
});
export type AgentCatalog = z.infer<typeof AgentCatalogSchema>;

export interface AgentDefinitionInput {
  description: string;
  persona: string;
  tools: string[] | null;
  disallowedTools: string[];
  permission: string;
  model: string;
  maxTurns: number | null;
  skills: string[];
  renameFrom?: string;
}

// ── Settings surfaces (P4): provider validation + MCP server management.
// jsonMode/warning (Task 4, openai_compatible probe): jsonMode is undefined both
// when the backend was never probed (a known provider) and when the probe was
// inconclusive; `warning` disambiguates — see ProviderPingResult in validate.py.
export const ProviderValidateResultSchema = z.object({
  ok: z.boolean(),
  model: z.string().optional(),
  error: z.string().optional(),
  jsonMode: z.string().optional(),
  warning: z.string().optional(),
});
export type ProviderValidateResult = z.infer<typeof ProviderValidateResultSchema>;

// The context-window Test button's verdict. `ok` and `recalled` are separate on
// purpose: a provider can return HTTP 200 with an empty answer for an over-long
// prompt, so ok=true/recalled=false is the "your window is too big" case, not an
// error. `exact` says whether promptTokens came from the provider or from the
// backend's chars-per-token estimate.
export const ContextTestResultSchema = z.object({
  ok: z.boolean(),
  recalled: z.boolean(),
  promptTokens: z.number().optional(),
  exact: z.boolean().optional(),
  error: z.string().optional(),
});
export type ContextTestResult = z.infer<typeof ContextTestResultSchema>;

export const McpToolViewSchema = z.object({
  name: z.string(),
  description: z.string(),
  enabled: z.boolean(),
});
export const McpSecretViewSchema = z.object({
  name: z.string(),
  source: z.enum(["saved", "environment"]).nullable(),
});
export const McpServerViewSchema = z.object({
  name: z.string(),
  transport: z.string(),
  enabledInFile: z.boolean(),
  state: z.string(),
  detail: z.string().nullable(),
  // Visible tools only; `tools` lists every tool the server offers.
  toolCount: z.number(),
  tools: z.array(McpToolViewSchema),
  enabledTools: z.array(z.string()).nullable(),
  disabledTools: z.array(z.string()),
  // The ${VAR} names this server's env/headers use, and where each value comes from:
  // saved in Settings, the backend's environment, or nowhere. Never a value.
  secrets: z.array(McpSecretViewSchema).default([]),
});
export const McpServerListSchema = z.object({
  enabled: z.boolean(),
  // False while .crucible/mcp.json isn't trusted: nothing connects and servers read
  // state "untrusted". Older backends omit it.
  trusted: z.boolean().default(true),
  servers: z.array(McpServerViewSchema),
});
export type McpToolView = z.infer<typeof McpToolViewSchema>;
export type McpServerView = z.infer<typeof McpServerViewSchema>;
export type McpSecretView = z.infer<typeof McpSecretViewSchema>;
export type McpServerList = z.infer<typeof McpServerListSchema>;

// ── Memory inspector (Phase 3-B). Read-only views of the recall trace + memory store.
// camelCase; the HttpBackendClient maps the snake_case route payloads into these.
export const RecallSignalsSchema = z.object({
  semantic: z.number(),
  lexical: z.number(),
  structural: z.number(),
  importance: z.number(),
  recency: z.number(),
});
export type RecallSignals = z.infer<typeof RecallSignalsSchema>;

export const RecallTraceEntrySchema = z.object({
  memoryId: z.string(),
  kind: z.string(),
  content: z.string(),
  importance: z.number(),
  signals: RecallSignalsSchema,
  fusedScore: z.number(),
  rerankScore: z.number().nullable(),
  finalRank: z.number(),
  injected: z.boolean(),
});
export type RecallTraceEntry = z.infer<typeof RecallTraceEntrySchema>;

export const LegacyRecallTraceSchema = z.object({
  query: z.string(),
  scopeKind: z.string(),
  scopeId: z.string(),
  k: z.number(),
  floor: z.number(),
  reranked: z.boolean(),
  entries: z.array(RecallTraceEntrySchema),
});
export const RecallTraceV2Schema = z.object({
  version: z.literal(2),
  trigger: z.enum(["turn_start", "working_set", "compaction"]),
  signals: z.object({ Q: z.string(), C: z.string(), R: z.string() }),
  candidates: z.array(z.object({
    id: z.string(), catalog: z.string(), sources: z.array(z.string()),
  })),
  scores: z.record(z.record(z.number())),
  reasons: z.record(z.string()),
  verdicts: z.record(z.boolean()),
  delivered: z.array(z.string()),
  judge: z.string(),
  status: z.enum(["injected", "empty", "no_candidates", "judge_failed", "search_failed", "disabled"]),
  selectionMethod: z.string().optional(),
  invalidIds: z.array(z.string()).default([]),
  invalidatedIds: z.array(z.string()).default([]),
  error: z.string().nullable().optional(),
  rule: z.string().optional(),
  rerankInput: z.object({
    query: z.string(),
    truncatedSignals: z.array(z.string()),
    truncatedMemoryIds: z.array(z.string()),
    maxPairTokens: z.number(),
  }).optional(),
  activation: z.string().optional(),
  truncation: z.number().optional(),
});
export const RecallTraceSchema = z.union([RecallTraceV2Schema, LegacyRecallTraceSchema]);
export type RecallTrace = z.infer<typeof RecallTraceSchema>;

export const MemoryViewSchema = z.object({
  id: z.string(),
  scopeKind: z.string(),
  scopeId: z.string(),
  kind: z.string(),
  content: z.string(),
  entities: z.array(z.string()),
  importance: z.number(),
  validFrom: z.string(),
  validTo: z.string().nullable(),
  supersededBy: z.string().nullable(),
  sourceKind: z.string(),
  sourceRef: z.string(),
  sourceSeqLo: z.number().nullable(),
  sourceSeqHi: z.number().nullable(),
  createdAt: z.string(),
});
export type MemoryView = z.infer<typeof MemoryViewSchema>;

export const MemorySnapshotSchema = z.object({
  pipeline: z.enum(["durable", "legacy", "disabled", "unavailable"]),
  status: z.enum(["ready", "disabled", "unavailable"]),
  memories: z.array(z.object({
    id: z.string(), scope_kind: z.string(), scope_id: z.string(), kind: z.string(),
    content: z.string(), topic: z.string(), applies_when: z.string(), detail: z.string(),
    entities: z.array(z.string()), provenance: z.string(), source_thread_id: z.string(),
    source_message_id: z.number(), revision: z.number(), valid_from: z.string(),
    valid_to: z.string().nullable(), superseded_by: z.string().nullable(), created_at: z.string(),
  })),
});
export type MemorySnapshot = z.infer<typeof MemorySnapshotSchema>;

export const CurationStatusSchema = z.object({
  enabled: z.boolean(), status: z.string(), lastMseq: z.number(),
  failures: z.number(), saved: z.number(), dropped: z.number(), chunks: z.number(),
  retryAt: z.string().nullable(), error: z.string().nullable(), updatedAt: z.string().nullable(),
});
export type CurationStatus = z.infer<typeof CurationStatusSchema>;

export interface BackendTaskClient {
  submitTask(input: TaskSubmission): Promise<{ taskId: string }>;
  getTask(taskId: string): Promise<TaskView>;
  getTaskResult(taskId: string): Promise<TaskResult>;
  cancelTask(taskId: string): Promise<{ taskId: string; status: TaskStatus }>;
  // Cooperative Stop for a running task: revert rolls the workspace back, otherwise keeps
  // the changes applied so far (Tier B).
  abortTask(taskId: string, options: { revert: boolean }): Promise<TaskView>;
  // Live-mutable "Review each step" preference for a running task (Tier B).
  setReviewPref(taskId: string, options: { autoAccept: boolean }): Promise<TaskView>;
  // The same preference for an in-flight CHAT turn, where edits (not steps) are what
  // gets gated. Separate from setReviewPref because a controller turn has no task.
  // One "Review each edit" value for the whole backend (spec §5.4).
  setApprovalMode(options: SetApprovalModeOptions): Promise<ApprovalModeResult>;
  setGlobalReviewPref(options: { autoAccept: boolean }): Promise<{ autoResolved: number; background: number }>;
  setPlanMode(planMode: boolean): Promise<void>;
  acceptPatch(taskId: string): Promise<TaskResult>;
  rejectPatch(taskId: string, reason: string): Promise<TaskResult>;
  providePlanFeedback(taskId: string, feedback: string | null): Promise<TaskView>;
  resumeTask(taskId: string, options?: ResumeTaskRequest): Promise<ResumeTaskResponse>;
  sendScopeDecision(taskId: string, decision: ScopeDecisionRequest): Promise<ScopeDecisionResponse>;
  sendValidationDecision(taskId: string, decision: "accept" | "reject"): Promise<ValidationDecisionResponse>;
  sendCommandDecision(taskId: string, decision: CommandDecision): Promise<CommandDecisionResponse>;
  sendStepDecision(taskId: string, decision: "accept" | "discard"): Promise<void>;
  streamPatch(taskId: string, onEvent: (event: StreamEvent) => void, signal?: AbortSignal): Promise<void>;
  streamPatchEvents(taskId: string): AsyncIterable<StreamEvent>;
  listChatThreads(workspacePath: string): Promise<ChatThreadSummary[]>;
  getChatActivity?(workspacePath: string, signal?: AbortSignal): Promise<ProjectChatActivity>;
  createChatThread(workspacePath: string, title?: string): Promise<ChatThreadSummary>;
  getChatThread(threadId: string, signal?: AbortSignal): Promise<ChatThread>;
  previewRewind(threadId: string, messageId: string): Promise<RewindPreview>;
  rewindThread(threadId: string, messageId: string): Promise<RewindResult>;
  listCheckpoints?(threadId: string, signal?: AbortSignal): Promise<CheckpointSummary[]>;
  getCheckpointBaseline?(threadId: string, seq: number, signal?: AbortSignal): Promise<BaselineEntry[]>;
  getCheckpointBaselineFile?(threadId: string, seq: number, path: string, signal?: AbortSignal): Promise<BaselineFile>;
  getThreadLiveState(threadId: string, signal?: AbortSignal): Promise<ThreadLiveState>;
  getSessionTranscript(threadId: string, sessionId: string): Promise<SessionTranscript>;
  getConfig(): Promise<BackendConfig>;
  getMemoryInspect(threadId: string): Promise<RecallTrace | null>;
  getMemoryCuration?(threadId: string): Promise<CurationStatus>;
  getMemorySnapshot?(threadId: string): Promise<MemorySnapshot>;
  listMemories(filter: {
    scopeKind: string;
    scopeId: string;
    kind?: string;
    includeRetired?: boolean;
  }): Promise<MemoryView[]>;
  getSupersedeChain(memoryId: string): Promise<MemoryView[]>;
  listSkills(workspace: string): Promise<SkillSummary[]>;
  getSandbox(): Promise<SandboxConfig>;
  getProjectTrust(): Promise<ProjectTrust>;
  trustProjectFile(kind: TrustKind, sha256: string): Promise<void>;
  reportProjectFileSaved(kind: TrustKind, beforeSha256: string | null): Promise<boolean>;
  setSandboxHosts(hosts: string[]): Promise<SandboxConfig>;
  setSandboxFolders(folders: string[]): Promise<SandboxConfig>;
  listAgentDefinitions(): Promise<AgentCatalog>;
  saveAgentDefinition(name: string, input: AgentDefinitionInput): Promise<AgentDefinitionView>;
  deleteAgentDefinition(name: string): Promise<void>;
  trustAgentDefinition(path: string, sha256: string): Promise<void>;
  // Settings surfaces (P4): provider validation/hot-swap + MCP server management.
  validateProvider(req: { backend: string; model?: string; credentials?: Record<string, string> }): Promise<ProviderValidateResult>;
  setProvider(req: { backend: string; model?: string; credentials?: Record<string, string>; contextWindow?: number; reasoningEffort?: ReasoningEffort | null }): Promise<{ backend: string; model: string; contextWindow?: number; reasoningEffort?: ReasoningEffort | null; reasoningEffortNote?: string | null; reasoningEffortSupport?: EffortSupport }>;
  testContextWindow(req: { backend: string; model?: string; credentials?: Record<string, string>; contextWindow: number }): Promise<ContextTestResult>;
  listMcpServers(): Promise<McpServerList>;
  // Sign in with ChatGPT. startChatGPTSignIn's authorizeUrl may carry an ID-token hint:
  // open it in the system browser, never log it.
  startClaudeSignIn(): Promise<ClaudeSignIn & { authorizeUrl: string }>;
  getClaudeSignIn(attemptId: string): Promise<ClaudeSignIn>;
  cancelClaudeSignIn(attemptId: string): Promise<ClaudeSignIn>;
  listClaudeAccounts(): Promise<ClaudeAccount[]>;
  listClaudeModels(registrationId: string, refresh?: boolean): Promise<ClaudeModel[]>;
  signOutClaude(registrationId: string): Promise<{ remoteRevoked: boolean }>;
  startChatGPTSignIn(req?: { registrationId?: string; reconsent?: boolean }): Promise<ChatGPTSignIn & { authorizeUrl: string }>;
  getChatGPTSignIn(attemptId: string): Promise<ChatGPTSignIn>;
  cancelChatGPTSignIn(attemptId: string): Promise<ChatGPTSignIn>;
  listChatGPTAccounts(): Promise<ChatGPTAccount[]>;
  signOutChatGPT(registrationId: string): Promise<{ remoteRevoked: boolean }>;
  listChatGPTModels(registrationId: string): Promise<ChatGPTModel[]>;
  upsertMcpServer(name: string, entry: Record<string, unknown>, disabled: string[]): Promise<McpServerList>;
  deleteMcpServer(name: string, disabled: string[]): Promise<McpServerList>;
  reconnectMcpServer(name: string, disabled: string[]): Promise<McpServerList>;
  /** Saves values for ${VAR} references (null clears one); servers using them reconnect. */
  setMcpSecrets(values: Record<string, string | null>, disabled: string[]): Promise<McpServerList>;
  setMcpServerTools(
    name: string, enabledTools: string[] | null, disabledTools: string[], disabled: string[],
  ): Promise<McpServerList>;
  sendChatMessage(threadId: string, message: string, signal?: AbortSignal, options?: SendChatOptions): Promise<SendChatResult>;
  getAttention(workspacePath: string): Promise<ThreadAttention[]>;
  stopAllAgents(threadId: string): Promise<number>;
  // Controller gates (Phase F): the mode gate is a STREAMED dispatch (edit/create_task
  // produce live events); the per-edit gate is a plain JSON ack (its continuation rides
  // the already-open message stream).
  claimChatGate?(threadId: string, claim: GateDecisionClaim, options?: ChatStreamOptions): Promise<GateDecisionReceipt>;
  getGateDecisionReceipt?(identity: GateDecisionIdentity, signal?: AbortSignal): Promise<GateDecisionLookup>;
  postModeDecision(threadId: string, mode: string, expectedProcessId?: string, options?: ChatStreamOptions): AsyncIterable<StreamEvent>;
  // Controller clarify gate: a STREAMED dispatch (the answer re-enters the loop).
  postClarifyDecision(threadId: string, answer: string, expectedProcessId?: string, options?: ChatStreamOptions): AsyncIterable<StreamEvent>;
  postEditDecision(threadId: string, decision: "accept" | "reject", reason?: string, gateId?: string): Promise<void>;
  // Controller run_command gate: a plain JSON ack (continuation rides the open message stream).
  // gateId addresses one of several pending gates; omitted = the single pending one.
  postChatCommandDecision(threadId: string, decision: CommandDecision, gateId?: string): Promise<void>;
  // Controller mcp_tool gate: a plain JSON ack (continuation rides the open message stream).
  postChatMcpDecision(threadId: string, decision: McpToolDecision, gateId?: string): Promise<void>;
  // Stop a detached controller turn (POST /chat/threads/{id}/stop). ok=false is benign.
  stopChatTurn(threadId: string): Promise<{ ok: boolean }>;
  // Sub-agents (spec §11.3).
  listAgents(threadId: string, turnId?: string): Promise<AgentSummary[]>;
  getAgent(threadId: string, agentId: string): Promise<AgentDetail>;
  stopAgent(threadId: string, agentId: string): Promise<{ ok: boolean }>;
  // Agent teams (spec v2 §9).
  getThreadUsage(threadId: string): Promise<ThreadUsage>;
  listTeams(threadId: string): Promise<TeamSummary[]>;
  getTeam(threadId: string, teamId: string): Promise<TeamDetail>;
  disbandTeam(threadId: string, teamId: string): Promise<{ phase: string | null }>;
  decideTeamPlan(threadId: string, gateId: string, decision: "approve" | "feedback" | "reject",
                 feedback?: string, expectedProcessId?: string): Promise<{ teamId: string; phase: string | null }>;
  // Subscribe-only SSE to any broadcaster channel (GET /v1/channels/{id}/stream). Used
  // to resume the live overlay for a controller turn after a webview reload (chat:{id}).
  streamChannel(channelId: string, signal?: AbortSignal): AsyncIterable<SequencedStreamEvent>;
  applyInlineChange(inlineTaskId: string): Promise<void>;
  discardInlineChange(inlineTaskId: string): Promise<void>;
}

export interface ChatImageAttachment {
  name: string;
  mediaType: string;
  dataUrl: string;
  bytes: number;
}

/** Transport attachment controls; admission is observed before any body is consumed. */
export interface ChatStreamOptions {
  signal?: AbortSignal;
  onAdmitted?: () => void;
}

export interface SendChatOptions {
  onAdmitted?: () => void;
  expectedProcessId?: string;
  stepReview?: boolean;
  forcedSkills?: string[];
  mentionedFiles?: { path: string; content: string }[];
  imageAttachments?: ChatImageAttachment[];
  planMode?: boolean;
  messageId?: string;
  /** Voice captured while idle may not join a turn that began in the meantime. */
  voiceRequiresIdle?: boolean;
  /** The voice agent's advisory reading of a spoken request (the goal, not the transcript). */
  voiceRequest?: string;
}

// A message sent during a notice turn is queued, not streamed (spec §5.3).
export type SendChatResult =
  | { kind: "stream"; events: AsyncIterable<StreamEvent> }
  | { kind: "queued"; messageId: string };

// Cross-thread attention (spec §6): ids and counts only, never gate payloads.
export interface ThreadAttention {
  threadId: string;
  pendingGates: number;
  agentsRunning: number;
}
