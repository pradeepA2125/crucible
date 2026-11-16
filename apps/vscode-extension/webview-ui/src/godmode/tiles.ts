import { pickTileThread, type ProjectFeed } from "../../../../desktop/src/god-mode-protocol";

export type TileState = "done" | "working" | "needs" | "failed" | "idle" | "empty" | "paused" | "unknown";
/** A click on a tile opens the chat its words are about; the app picks it with the same rule
 *  (`pickTileThread`), so the tile carries no chat id of its own. */
export interface Tile { id: string; name: string; state: TileState; label: string; line: string }

const GATE_WORDS: Record<string, string> = {
  command: "a command card", edit: "an edit card", mcp_tool: "a tool card", clarify: "a question",
  mode: "a plan choice", team_plan: "a team plan",
};

export function formatElapsed(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const rest = minutes % 60;
  return rest ? `${Math.floor(minutes / 60)}h ${rest}m` : `${Math.floor(minutes / 60)}h`;
}

const time = (value: string | null | undefined): number => (value ? Date.parse(value) || 0 : 0);

function computed(feed: ProjectFeed, now: number): Omit<Tile, "id" | "name"> {
  const threads = feed.threads;
  if (threads === null) return feed.paused ? { state: "paused", label: "Paused", line: "Not checked yet" } : { state: "unknown", label: "", line: "Not checked yet" };
  const pick = pickTileThread(threads);
  if (!pick) return { state: "empty", label: "", line: "No chats yet" };
  const thread = pick.thread;
  if (pick.kind === "needs") return { state: "needs", label: "Needs you", line: `Waiting on ${GATE_WORDS[thread.gateKinds[0] ?? ""] ?? "a card"}` };
  if (pick.kind === "running") {
    const started = time(thread.turnStartedAt);
    return { state: "working", label: started ? `Working · ${formatElapsed(now - started)}` : "Working", line: thread.doing || thread.title };
  }
  if (pick.kind === "finished" && thread.lastTurn) {
    const outcome = thread.lastTurn.outcome;
    if (outcome === "completed") return { state: "done", label: "Done", line: thread.title };
    if (outcome === "stopped") return { state: "idle", label: "Stopped", line: thread.title };
    return { state: "failed", label: "Failed", line: thread.title };
  }
  return { state: "idle", label: "Idle", line: thread.title };
}

export function projectTile(feed: ProjectFeed, now: number): Tile {
  const tile = computed(feed, now);
  const quiet = tile.state === "idle" || tile.state === "empty";
  return { id: feed.id, name: feed.name, ...tile, line: feed.readOnly && quiet ? feed.readOnly : tile.line };
}

/** The project a spoken line is about: the first one it names as a whole word. */
export function discussedProject(line: string, projects: Array<{ id: string; name: string }>, fallback: string | null): string | null {
  const text = line.toLowerCase();
  let found: { id: string; at: number } | undefined;
  for (const project of projects) {
    const name = project.name.toLowerCase();
    if (!name) continue;
    for (let at = text.indexOf(name); at !== -1; at = text.indexOf(name, at + 1)) {
      const before = text[at - 1], after = text[at + name.length];
      if (/[\p{L}\p{N}_]/u.test(before ?? "") || /[\p{L}\p{N}_]/u.test(after ?? "")) continue;
      if (!found || at < found.at) found = { id: project.id, at };
      break;
    }
  }
  return found?.id ?? fallback;
}
