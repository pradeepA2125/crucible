import { join } from "node:path";
import { z } from "zod";
import type { OpenChannel, WorkerChannel } from "../voice/workers.js";

const stoppedSentence = "The screen helper stopped.";
const timeoutSentence = "The screen helper did not answer in time.";

// Only the envelope is checked here; each operation validates its own answer.
const envelope = z.object({ type: z.string(), id: z.string().optional(), error: z.string().optional() }).passthrough();
const helperEvent = z.enum(["user_input", "esc_twice", "secure_input", "secure_input_ended",
  "talk_down", "talk_up", "talk_cancelled"]);

const userInput = z.enum(["key", "click", "scroll", "move"]);

export type ScreenRequestType = "permissions" | "apps" | "observe" | "point" | "clear" | "act" | "drive" | "resume" | "halt" | "talk_key"
  | "view" | "picture" | "ask_for_pictures";
/** What the helper says without being asked, and `stopped` when it died. */
export type ScreenHelperEvent = z.infer<typeof helperEvent> | "stopped";

/** What kind of input `user_input` was. */
export type UserInputKind = z.infer<typeof userInput>;

/** A picture of a colourful window comes as one line of several megabytes, one of each display as more. */
export const SCREEN_LINE_MAX = 32_000_000;

/** A failed screen request; the message is one sentence. */
export class ScreenHelperError extends Error {}
/** No answer in time: what was asked may still be going on. */
export class ScreenHelperTimeout extends ScreenHelperError {}

export function screenHelperPath(resourcesDir: string): string {
  return join(resourcesDir, "screen-native", "crucible-screen");
}

interface Pending {
  line: string;
  timer: NodeJS.Timeout;
  resolve(answer: Record<string, unknown>): void;
  reject(error: ScreenHelperError): void;
}

interface Connection {
  channel: WorkerChannel;
  isReady: boolean;
}

/**
 * Talks to crucible-screen in JSON lines. The helper starts on the first request and again after
 * it stops; nothing is sent before it answers `hello` with `ready`, because `hello` tells it which
 * process tree to refuse.
 */
export class ScreenHelper {
  private connection: Connection | undefined;
  private readonly pending = new Map<string, Pending>();
  private requestCount = 0;

  constructor(
    private readonly open: OpenChannel,
    private readonly ownPid: number,
    private readonly timeoutMs = 10_000,
    private readonly onEvent?: (event: ScreenHelperEvent, input?: UserInputKind) => void,
  ) {}

  /** Whether its process is up; asking it something starts one. */
  get running(): boolean { return this.connection !== undefined; }

  request(type: ScreenRequestType, args: Record<string, unknown>, timeoutMs = this.timeoutMs): Promise<Record<string, unknown>> {
    const id = `s${++this.requestCount}`;
    const line = JSON.stringify({ ...args, type, id });
    return new Promise((resolve, reject) => {
      // The limit covers the wait for `ready` too; a forgotten request is never sent or answered.
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new ScreenHelperTimeout(timeoutSentence));
      }, timeoutMs);
      this.pending.set(id, { line, timer, resolve, reject });
      if (!this.connection) this.start();
      else if (this.connection.isReady) this.connection.channel.send(line);
    });
  }

  async close(): Promise<void> {
    const connection = this.connection;
    this.connection = undefined;
    this.rejectPending();
    await connection?.channel.close();
  }

  private start(): void {
    let connection: Connection | undefined;
    try {
      connection = {
        isReady: false,
        channel: this.open(
          line => { if (connection && this.connection === connection) this.receive(connection, line); },
          () => {
            if (!connection || this.connection !== connection) return;
            this.connection = undefined;
            this.rejectPending();
            void connection.channel.close();
            this.onEvent?.("stopped");
          },
        ),
      };
      this.connection = connection;
      connection.channel.send(JSON.stringify({ type: "hello", ownPid: this.ownPid }));
    } catch {
      this.connection = undefined;
      this.rejectPending();
      void connection?.channel.close();
    }
  }

  private receive(connection: Connection, line: string): void {
    let data: unknown;
    try { data = JSON.parse(line); } catch { return; }
    const parsed = envelope.safeParse(data);
    if (!parsed.success) return;
    const answer = parsed.data;
    if (answer.type === "ready") {
      if (connection.isReady) return;
      connection.isReady = true;
      for (const waiting of this.pending.values()) connection.channel.send(waiting.line);
      return;
    }
    if (answer.type === "event") {
      const event = helperEvent.safeParse(answer.event);
      if (event.success) this.onEvent?.(event.data, userInput.safeParse(answer.input).data);
      return;
    }
    // An error without an id is about unreadable input and belongs to no request.
    if (answer.id === undefined) return;
    const request = this.pending.get(answer.id);
    if (!request) return;
    this.pending.delete(answer.id);
    clearTimeout(request.timer);
    if (answer.type === "error") request.reject(new ScreenHelperError(answer.error ?? "The screen helper failed."));
    else request.resolve(answer);
  }

  private rejectPending(): void {
    for (const request of this.pending.values()) {
      clearTimeout(request.timer);
      request.reject(new ScreenHelperError(stoppedSentence));
    }
    this.pending.clear();
  }
}
