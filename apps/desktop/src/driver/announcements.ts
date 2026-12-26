/** God mode's announcements (god mode plan 6): which chat events are worth saying, and the
 *  sentence the app says for them. Pure: the session feeds it reads and decides when to speak.
 *  No model writes these words, so they carry no chat content beyond a quoted title. */
import { GATE_WORDS, type FeedThread, type ProjectFeed, type TurnOutcome } from "../god-mode-protocol.js";

export const ANNOUNCE_BATCH_MS = 3000;
export const ANNOUNCE_MAX_AGE_MS = 300_000;
export const ANNOUNCE_MAX_PROJECTS = 3;
const TITLE_MAX = 60;

export type AnnouncementKind = "completed" | "failed" | "provider_stopped" | "card";
export interface AnnouncementEvent {
  projectId: string; projectName: string; threadId: string; title: string;
  kind: AnnouncementKind; gateKind: string | null; endedAt: string | null; seenAt: number;
  /** God mode sent this chat its newest request: the user is waiting to hear from god mode. */
  driven: boolean;
}

/** A finished turn is news only when it carried out the user's own request; the user stopping
 *  it themselves is not news. */
const ANNOUNCED_OUTCOMES: ReadonlySet<TurnOutcome> = new Set(["completed", "failed", "provider_stopped"]);
const announceable = (thread: FeedThread): boolean => !!thread.lastTurn && ANNOUNCED_OUTCOMES.has(thread.lastTurn.outcome) &&
  (thread.lastTurn.turnKind === "user" || thread.lastTurn.turnKind === "continuation");

interface Seen { endedAt: string | null; waiting: boolean }

export class AnnouncementDetector {
  /** Per running project, what each chat looked like at the last read. A project absent here
   *  (never read, or paused since) is read as baseline next time. */
  private readonly projects = new Map<string, Map<string, Seen>>();

  observe(feeds: ProjectFeed[], now: number): AnnouncementEvent[] {
    const events: AnnouncementEvent[] = [], present = new Set<string>();
    for (const feed of feeds) {
      // A paused project's feed is what was last seen, not news; its next live read is baseline.
      if (feed.paused || feed.threads === null) continue;
      present.add(feed.id);
      const known = this.projects.get(feed.id), next = new Map<string, Seen>();
      for (const thread of feed.threads) {
        const seen: Seen = { endedAt: thread.lastTurn?.endedAt ?? null, waiting: thread.pendingGates > 0 };
        const before = known?.get(thread.threadId);
        const base = { projectId: feed.id, projectName: feed.name, threadId: thread.threadId, title: thread.title, seenAt: now, driven: thread.driven };
        if (before && seen.endedAt && seen.endedAt !== before.endedAt && announceable(thread)) {
          events.push({ ...base, kind: thread.lastTurn!.outcome as AnnouncementKind, gateKind: null, endedAt: seen.endedAt });
        }
        if (before && seen.waiting && !before.waiting) {
          events.push({ ...base, kind: "card", gateKind: thread.gateKinds[0] ?? null, endedAt: null });
        }
        next.set(thread.threadId, seen);
      }
      this.projects.set(feed.id, next);
    }
    for (const id of [...this.projects.keys()]) if (!present.has(id)) this.projects.delete(id);
    return events;
  }

  reset(): void { this.projects.clear(); }
}

/** Whether an event still holds in the latest read: a card not yet answered, an outcome not
 *  yet followed by another turn's. */
export function stillTrue(event: AnnouncementEvent, feeds: ProjectFeed[]): boolean {
  const thread = feeds.find(feed => feed.id === event.projectId)?.threads?.find(item => item.threadId === event.threadId);
  if (!thread) return false;
  return event.kind === "card" ? thread.pendingGates > 0 : thread.lastTurn?.endedAt === event.endedAt;
}

export interface ChatStatus {
  project: string; title: string; state: "working" | "waiting" | TurnOutcome; since?: string;
}
const CHATS_MAX = 8;
/** How the chats god mode sent work to stand, newest first, for its voice: asked "is it done?" it
 *  must not go by what it said earlier. */
export function drivenChats(feeds: ProjectFeed[]): ChatStatus[] {
  const chats = feeds.flatMap(feed => (feed.threads ?? []).filter(thread => thread.driven).map(thread => ({ feed, thread })));
  chats.sort((left, right) => right.thread.updatedAt.localeCompare(left.thread.updatedAt));
  return chats.slice(0, CHATS_MAX).flatMap(({ feed, thread }): ChatStatus[] => {
    const named = { project: feed.name.slice(0, 200), title: thread.title.slice(0, 300) };
    if (thread.pendingGates > 0) return [{ ...named, state: "waiting" }];
    if (thread.turnActive) return [{ ...named, state: "working", ...(thread.turnStartedAt ? { since: thread.turnStartedAt } : {}) }];
    return thread.lastTurn ? [{ ...named, state: thread.lastTurn.outcome, since: thread.lastTurn.endedAt }] : [];
  });
}

/** A title as a name: one line, at most 60 characters, its own double quotes made single so
 *  it can never close the quotes around it. */
function quoted(title: string): string | null {
  const line = title.replace(/\s+/g, " ").trim().replaceAll('"', "'");
  if (!line) return null;
  return `"${line.length > TITLE_MAX ? `${line.slice(0, TITLE_MAX)}…` : line}"`;
}

function oneEvent(event: AnnouncementEvent): string {
  const name = quoted(event.title), project = event.projectName;
  switch (event.kind) {
    case "completed": return `${project} finished ${name ?? "a chat"}.`;
    case "failed": return name ? `${project}: ${name} failed.` : `${project}: a chat failed.`;
    case "provider_stopped": return name ? `${project}: ${name} was stopped by its provider.` : `${project}: a chat was stopped by its provider.`;
    case "card": {
      const card = GATE_WORDS[event.gateKind ?? ""] ?? "a card";
      return name ? `${project} is waiting on ${card} in ${name}.` : `${project} is waiting on ${card}.`;
    }
  }
}

function counted(project: string, events: AnnouncementEvent[]): string {
  const count = (kind: AnnouncementKind) => events.filter(event => event.kind === kind).length;
  const finished = count("completed"), failed = count("failed"), stopped = count("provider_stopped"), cards = events.filter(event => event.kind === "card");
  const parts: string[] = [];
  if (finished) parts.push(finished === 1 ? "1 chat finished" : `${finished} chats finished`);
  if (failed) parts.push(`${failed} failed`);
  if (stopped) parts.push(`${stopped} stopped by the provider`);
  if (cards.length === 1) parts.push(`1 is waiting on ${GATE_WORDS[cards[0]!.gateKind ?? ""] ?? "a card"}`);
  else if (cards.length) parts.push(`${cards.length} are waiting on cards`);
  return `${project}: ${parts.join(", ")}.`;
}

/** One sentence per project, in the order their first event came, at most three projects. */
export function announcementText(events: AnnouncementEvent[]): string {
  const byProject = new Map<string, AnnouncementEvent[]>();
  for (const event of events) byProject.set(event.projectId, [...(byProject.get(event.projectId) ?? []), event]);
  const groups = [...byProject.values()];
  const said = groups.slice(0, ANNOUNCE_MAX_PROJECTS).map(group => group.length === 1 ? oneEvent(group[0]!) : counted(group[0]!.projectName, group));
  const more = groups.length - ANNOUNCE_MAX_PROJECTS;
  if (more > 0) said.push(`And ${more} more ${more === 1 ? "project" : "projects"} updated.`);
  return said.join(" ");
}
