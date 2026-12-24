import { z } from "zod";

/** God mode's overlay document talks to the main process with these messages only.
 *  The overlay never receives a project's token: it asks, the main process acts. */
const id = z.string().min(1).max(1024);
const projectId = z.string().regex(/^[a-f0-9]{64}$/);
export const rect = z.object({
  x: z.number().int().min(0).max(100_000), y: z.number().int().min(0).max(100_000),
  width: z.number().int().min(0).max(100_000), height: z.number().int().min(0).max(100_000),
}).strict();
export type Rect = z.infer<typeof rect>;
/** Where the main window's main area and composer are, in window coordinates. `floating`: a
 *  menu or dialog is open in the main window, and the Bar steps aside so it covers none of it. */
export interface GodModeFrame { main: Rect; composerTop: number | null; floating?: boolean }

export type TurnOutcome = "completed" | "failed" | "stopped" | "provider_stopped";
/** Which kind of turn ended: the user's own request, its continuation after a card, or a
 *  chat agent's turn for a team or sub-agent update. Null when the backend did not say. */
export type TurnKind = "user" | "continuation" | "notice";
export interface FeedThread {
  threadId: string; title: string; turnActive: boolean; pendingGates: number; gateKinds: string[];
  turnStartedAt: string | null; doing: string;
  lastTurn: { outcome: TurnOutcome; endedAt: string; turnKind: TurnKind | null } | null; updatedAt: string;
}
/** `threads: null` means the project has never been looked at (a paused project, usually). */
export interface ProjectFeed { id: string; name: string; paused: boolean; readOnly: string; threads: FeedThread[] | null }
export type GodModeMode = "off" | "stage" | "bar";
export interface GodModeState {
  /** `projects: null` until the first read of the projects has finished. */
  mode: "stage" | "bar"; driverThreadId: string | null; unavailable: string; projects: ProjectFeed[] | null;
  discussed: string | null;
  /** Why the last tile the user clicked did not open. Kept until the user's next action. */
  notice: string;
  /** The driver is working on a request (the pill says Thinking). */
  busy: boolean;
  /** What it is doing, in words ("Listing chats in atlas…"), or how a screen task stands
   *  ("Waiting for you", "Paused"); "" when nothing is going on. */
  step: string;
  /** A screen task has not ended yet, so its result is still to come. */
  screenTask: boolean;
  /** God mode speaks up when chats finish or wait; false after "be quiet" (plan 6). */
  announcements: boolean;
  /** Always listening, or only while the talk key or the button is held. */
  microphone: GodModeChoices["microphone"];
}
/** The talk key. Sent only while `microphone` is "hold". */
export interface GodModeTalk { phase: "down" | "up" | "cancelled" }
export interface GodModeHistoryMessage { id: string; role: "user" | "agent"; text: string }
/** `newest` and `older` answer the overlay's requests for the saved exchange (`nextBefore` is
 *  the cursor for the page before it, null at the start); `live` is a typed request and its
 *  answer as it streams, which moves no cursor. */
export type GodModeHistoryPage =
  | { page: "newest" | "older"; messages: GodModeHistoryMessage[]; nextBefore: number | null }
  | { page: "live"; messages: GodModeHistoryMessage[] };

/** How a waiting card is named in words: on the tiles and in announcements. */
export const GATE_WORDS: Record<string, string> = {
  command: "a command card", edit: "an edit card", mcp_tool: "a tool card", clarify: "a question",
  mode: "a plan choice", team_plan: "a team plan",
};

const stamp = (value: string | null | undefined): number => (value ? Date.parse(value) || 0 : 0);
const newest = (threads: FeedThread[], key: (thread: FeedThread) => number): FeedThread | undefined =>
  threads.reduce<FeedThread | undefined>((best, thread) => (!best || key(thread) > key(best) ? thread : best), undefined);
export type TilePick = { kind: "needs" | "running" | "finished" | "latest"; thread: FeedThread };
/** The chat a tile is about, and so the one a click on it opens: the one that needs the
 *  user, else the running one, else the one that finished last, else the newest. The tile's
 *  words and the click both come from here, so "Done: A" never opens chat B. */
export function pickTileThread(threads: FeedThread[]): TilePick | undefined {
  const updated = (thread: FeedThread) => stamp(thread.updatedAt);
  const gated = newest(threads.filter(thread => thread.pendingGates > 0), updated);
  if (gated) return { kind: "needs", thread: gated };
  const running = newest(threads.filter(thread => thread.turnActive), thread => stamp(thread.turnStartedAt) || updated(thread));
  if (running) return { kind: "running", thread: running };
  const finished = newest(threads.filter(thread => thread.lastTurn), thread => stamp(thread.lastTurn?.endedAt));
  if (finished) return { kind: "finished", thread: finished };
  const latest = newest(threads, updated);
  return latest ? { kind: "latest", thread: latest } : undefined;
}

/** Overlay → main. */
export const godModeCommands: Record<string, z.ZodRawShape> = {
  "godMode/ready": {}, "godMode/expand": {}, "godMode/leave": {}, "godMode/openProjectPicker": {},
  "godMode/openTile": { projectId },
  "godMode/history": { before: z.number().int().min(0).nullable() },
  /** The overlay's quiet: the user is not speaking and no typed request is waiting. */
  "godMode/quiet": { quiet: z.boolean() },
  "godMode/type": { requestId: id, text: z.string().min(1).max(20_000) },
};
/** Main window → main. */
export const godModeWindowCommands: Record<string, z.ZodRawShape> = {
  "desktop/godModeEnter": {}, "desktop/godModeSettingsRead": {}, "desktop/godModeOpenSetup": {},
  "desktop/godModeOpenScreenAccess": {}, "desktop/godModeOpenPicturesAccess": {},
  "desktop/godModeCopySetup": { projectId },
  "desktop/godModeSettingsChange": { approvals: z.enum(["click", "voice", "never"]).optional(), microphone: z.enum(["open", "hold"]).optional(), pictures: z.enum(["off", "on"]).optional() },
  "desktop/godModeFrame": { main: rect, composerTop: z.number().int().min(0).max(100_000).nullable(), floating: z.boolean().optional() },
};

const BAR = { width: 560, share: 0.84, height: 54, gap: 16, fromBottom: 104 };
/** Where the overlay sits in the window: the Stage covers the main area; the Bar is the
 *  mockup's island, centred on the main area and 16px above the composer. */
export function godModeBounds(mode: "stage" | "bar", frame: GodModeFrame, window: { width: number; height: number }): Rect {
  const main = frame.main;
  let rect: Rect;
  if (mode === "stage") rect = { ...main };
  // A WebContentsView is drawn over the window's content: the Bar would hide part of an open
  // menu or dialog (live run 2026-11-16: the approval menu's Auto row), so it takes no space.
  else if (frame.floating) return { x: 0, y: 0, width: 0, height: 0 };
  else {
    const width = Math.round(Math.min(BAR.width, main.width * BAR.share));
    const bottom = frame.composerTop !== null ? frame.composerTop - BAR.gap : main.y + main.height - BAR.fromBottom;
    rect = { x: main.x + Math.round((main.width - width) / 2), y: bottom - BAR.height, width, height: BAR.height };
  }
  const width = Math.max(0, Math.min(rect.width, window.width)), height = Math.max(0, Math.min(rect.height, window.height));
  return { x: Math.max(0, Math.min(rect.x, window.width - width)), y: Math.max(0, Math.min(rect.y, window.height - height)), width, height };
}

/** The macOS Accessibility permission screen control needs; `unavailable` when it can't be read,
 *  as in a build without the screen helper. */
export type ScreenAccess = "granted" | "missing" | "unavailable";
/** How a step that sends, deletes or shares gets the user's approval: a click on its card, also a
 *  spoken yes, or none when the user asked for that very step. What Crucible takes for paying needs a click. */
export type Approvals = "click" | "voice" | "never";
/** `microphone`: always listening, or only while
 *  the talk key is held. `pictures`: whether god mode's model sees pictures of the windows it works
 *  in. The errors: why the last change of each will not last; else empty.
 *  Also sent by itself as `desktop/godModeChoices`, the answer to a change. */
export interface GodModeChoices { approvals: Approvals; microphone: "open" | "hold"; pictures: "off" | "on"; approvalsError: string; microphoneError: string; picturesError: string }
/** Settings › God mode. `copyFrom` is the open project whose provider god mode may use. */
export interface GodModeSettings extends GodModeChoices {
  enabled: boolean; runtime: boolean; provider: { backend: string; model: string } | null;
  copyFrom: { projectId: string; name: string; backend: string; model: string } | null; error: string;
  screenAccess: ScreenAccess;
  /** The Screen Recording permission, which pictures need. */
  picturesAccess: ScreenAccess;
}
