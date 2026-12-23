/** Connects god mode's bridge to the app's projects (god mode plan 4), without Electron. */
import type { ScreenControl } from "../screen/control.js";
import type { TalkPhase } from "../screen/talk-key.js";
import type { VoiceCard } from "../voice/host.js";
import type { VoiceScope } from "../voice/owner.js";
import type { Answer, DriverProject } from "./bridge.js";

type Port = Omit<DriverProject, "id" | "name" | "open">;
export interface WiringInput {
  recents: Array<{ id: string; name: string; root: string }>;
  hostOf(id: string): { driverPort(): Port } | undefined;
  isDriver(root: string): boolean;
  /** God mode started this project's backend: the app must stop treating it as paused. */
  woken?(id: string): void;
}

/** Every project in Recents except god mode's own, as the bridge sees them. The host is
 * looked up on each call: a project can be removed or reopened between two requests, and a
 * request must never reach the host that was there a moment ago. */
export function driverProjects(input: WiringInput): DriverProject[] {
  return input.recents.filter(entry => !input.isDriver(entry.root)).map(entry => {
    const port = (): Port => {
      const host = input.hostOf(entry.id);
      if (!host) throw new Error(`${entry.name} is not open; open it in the app first.`);
      return host.driverPort();
    };
    return {
      id: entry.id, name: entry.name, root: entry.root,
      open: () => input.hostOf(entry.id) !== undefined,
      running: () => input.hostOf(entry.id)?.driverPort().running() ?? false,
      facts: async () => port().facts(),
      wake: async () => { await port().wake(); input.woken?.(entry.id); },
      request: async (method, path, options) => port().request(method, path, options),
      processId: async () => port().processId(),
      refreshed: () => { input.hostOf(entry.id)?.driverPort().refreshed(); },
    };
  });
}

/** The approval card for a voice session that is starting. A conversation's own session gets
 *  none, so nothing said there can answer it. */
export function voiceCardFor(scope: VoiceScope | undefined,
  control: Pick<ScreenControl, "cardShown" | "openCard" | "reading" | "hear" | "speechBegan" | "listeningStarted" | "listeningEnded"> | undefined): VoiceCard | undefined {
  if (scope !== "godMode" || !control) return undefined;
  return { shown: () => control.cardShown(), open: () => control.openCard(), reading: (id, text) => control.reading(id, text),
    hear: (id, text) => control.hear(id, text), speechBegan: () => control.speechBegan(),
    listeningStarted: () => control.listeningStarted(), listeningEnded: () => control.listeningEnded() };
}

interface DriverHost { watchTalkKey(on: boolean): Promise<void>; screenControl: Pick<ScreenControl, "talkKeyDown"> }

/** What the talk key reaches: the helper and the countdown of god mode's own project, and `page`,
 *  god mode's document. The project is looked up each time, as it can be reopened. */
export function talkKeyPorts(driver: () => DriverHost | undefined, page: (phase: TalkPhase) => void):
{ watch(on: boolean): Promise<void>; post(phase: TalkPhase): void } {
  return {
    watch: async on => {
      const host = driver();
      if (host) await host.watchTalkKey(on);
      // Told as a failure, or the key would count as watched and nobody would ask again.
      else if (on) throw new Error("God mode’s project is not open.");
    },
    post: phase => {
      // Here too, though the page says it as well: the last second may be running.
      if (phase === "down") driver()?.screenControl.talkKeyDown();
      page(phase);
    },
  };
}

interface GodMode {
  isDriver(root: string): boolean;
  handle(op: string, args: Record<string, unknown>): Promise<Answer>;
  /** Told after each request: the Stage follows what the driver is doing. */
  observe?(op: string, args: Record<string, unknown>, ok: boolean): void;
}
let godMode: GodMode | undefined;

/** Set once at startup when god mode is enabled; undefined turns it off (tests). */
export function enableGodMode(value: GodMode | undefined): void { godMode = value; }

/** The driver handler for a project host, when that host is god mode's own project. The
 * host asks instead of being told, so opening a project is the same code for every project. */
export function driverHandlerFor(root: string): { handle: GodMode["handle"] } | undefined {
  const current = godMode;
  if (!current?.isDriver(root)) return undefined;
  return { handle: async (op, args) => {
    const answer = await current.handle(op, args);
    try { current.observe?.(op, args, answer.ok); } catch { /* watching must never cost the driver its answer */ }
    return answer;
  } };
}
