/** What god mode's tiles show: every loaded project's chats, read without starting anything
 *  (god mode plan 5). A paused project keeps what was last seen. */
import type { Admission, DriverProject } from "./bridge.js";
import type { FeedThread, ProjectFeed, TurnKind, TurnOutcome } from "../god-mode-protocol.js";

interface Deps {
  /** Every project the driver can see (never god mode's own). */
  projects(): DriverProject[];
  admission(project: DriverProject): Promise<Admission>;
  now(): number;
}
const OUTCOMES: readonly TurnOutcome[] = ["completed", "failed", "stopped", "provider_stopped"];
const KINDS: readonly TurnKind[] = ["user", "continuation", "notice"];
const text = (value: unknown): string => (typeof value === "string" ? value : "");
const record = (value: unknown): Record<string, unknown> =>
  (typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {});

function feedThread(raw: Record<string, unknown>): FeedThread | undefined {
  const threadId = text(raw.thread_id);
  if (!threadId) return undefined;
  const last = record(raw.last_turn), outcome = OUTCOMES.find(value => value === last.outcome);
  return {
    threadId, title: text(raw.title), turnActive: raw.turn_active === true,
    pendingGates: typeof raw.pending_gates === "number" && raw.pending_gates > 0 ? raw.pending_gates : 0,
    gateKinds: Array.isArray(raw.gate_kinds) ? raw.gate_kinds.filter((kind): kind is string => typeof kind === "string") : [],
    turnStartedAt: text(raw.turn_started_at) || null, doing: text(raw.doing),
    lastTurn: outcome && text(last.ended_at)
      ? { outcome, endedAt: text(last.ended_at), turnKind: KINDS.find(kind => kind === last.turn_kind) ?? null } : null,
    updatedAt: text(raw.updated_at), driven: raw.driven === true,
  };
}

export class GodModeFeed {
  private readonly seen = new Map<string, FeedThread[]>();
  private readonly reasons = new Map<string, string>();
  private about: string | null = null;
  constructor(private readonly deps: Deps) {}

  async poll(): Promise<ProjectFeed[]> {
    const loaded = this.deps.projects().filter(project => project.open());
    return Promise.all(loaded.map(async (project): Promise<ProjectFeed> => {
      const running = project.running();
      if (running) {
        try {
          const reply = await project.request("GET", "/v1/chat/threads", { query: { workspace: project.root, limit: 50 } });
          const listed = record(reply.body).threads;
          if (reply.status === 200 && Array.isArray(listed)) {
            this.seen.set(project.id, listed.flatMap(row => feedThread(record(row)) ?? []));
          }
        } catch { /* keep what was last seen: a tile must not blank because one read failed */ }
        try {
          const admission = await this.deps.admission(project);
          this.reasons.set(project.id, admission.drive ? "" : admission.reason);
        } catch { /* keep the last reason */ }
      }
      return { id: project.id, name: project.name, paused: !running, readOnly: this.reasons.get(project.id) ?? "",
        threads: this.seen.get(project.id) ?? null };
    }));
  }

  /** What a chat finally answered to its newest request, or undefined when it can't be read. */
  async answer(projectId: string, threadId: string): Promise<{ request: string; answer: string } | undefined> {
    const project = this.deps.projects().find(each => each.id === projectId);
    if (!project?.running()) return undefined;
    try {
      const reply = await project.request("GET", `/v1/chat/threads/${encodeURIComponent(threadId)}/summary`);
      const body = record(reply.body), answer = text(body.answer).trim();
      return reply.status === 200 && answer ? { request: text(body.request), answer } : undefined;
    } catch { return undefined; }
  }

  /** The driver did something in a project: that project is the one being discussed. */
  noteOp(_op: string, args: Record<string, unknown>): void {
    if (typeof args.project === "string" && args.project) this.about = args.project;
  }
  discussed(): string | null { return this.about; }
  reset(): void { this.about = null; }
}
