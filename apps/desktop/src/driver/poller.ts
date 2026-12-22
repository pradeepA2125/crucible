/** Takes the god mode driver's requests and posts the answers (god mode plan 4).
 *
 * The driver backend cannot reach the app, so the app asks: one long poll at a time while
 * the driver backend is up. Requests are handled one at a time and in order, because the
 * driver's turn issues them in order and two sends must not race. */
import type { Answer, BackendReply } from "./bridge.js";

export interface PollerPorts {
  request(method: "POST", path: string, body: unknown, signal: AbortSignal): Promise<BackendReply>;
  handle(op: string, args: Record<string, unknown>): Promise<Answer>;
  log(text: string): void;
  /** Told once when the driver backend stops answering, until it answers again. */
  unreachable?(): void;
  /** Told of each poll that worked. */
  polled?(): void;
  /** With this, requests are also taken while one is being handled. One that overtakes is handled
   *  at once, and those still waiting then are given up; the others wait their turn. */
  overtakes?(op: string, args: Record<string, unknown>): boolean;
  delay(ms: number, signal: AbortSignal): Promise<void>;
}

/** Under the driver backend's 30 s "app is connected" window, so one poll renews it. */
export const TAKE_WAIT_SEC = 25;
export const RETRY_DELAYS_MS = [1000, 2000, 5000];
/** How long one request may take in the app. Under the driver backend's 90 s limit, so the
 * driver hears from the app first; a wake or a project switch that hangs must not block
 * every later request, or keep the app from pausing or quitting. */
export const HANDLE_TIMEOUT_MS = 80_000;
/** The driver backend's two lanes: each is taken and answered on its own routes. */
export interface PollerPaths { take: string; result(id: string): string }
export const DRIVER_PATHS: PollerPaths = {
  take: "/v1/driver/requests/take", result: id => `/v1/driver/requests/${id}/result` };
export const SCREEN_PATHS: PollerPaths = {
  take: "/v1/driver/screen/requests/take", result: id => `/v1/driver/screen/requests/${id}/result` };
const FAILED: Answer = { ok: false, error: "Something went wrong in the app while doing that." };
const GIVEN_UP: Answer = { ok: false, error: "The task was stopped." };
const TOO_LONG: Answer = { ok: false, error: "That took too long in the app. It may still have been done: check before trying again." };
/** Request ids are the backend's own uuid hex; nothing else is put into a URL. */
const REQUEST_ID = /^[0-9a-f]{1,64}$/;

interface Taken { id: string; op: string; args: Record<string, unknown> }

function wellFormed(value: unknown): value is Taken {
  if (typeof value !== "object" || value === null) return false;
  const { id, op, args } = value as Record<string, unknown>;
  return typeof id === "string" && REQUEST_ID.test(id) && typeof op === "string"
    && typeof args === "object" && args !== null && !Array.isArray(args);
}

export class DriverPoller {
  private abort: AbortController | undefined;
  private loop: Promise<void> | undefined;

  constructor(private readonly ports: PollerPorts, private readonly handleTimeoutMs = HANDLE_TIMEOUT_MS,
    private readonly paths: PollerPaths = DRIVER_PATHS) {}

  /** Logging must never end the loop: the log is a file and can fail. */
  private note(text: string): void {
    try { this.ports.log(`[god mode] ${text}\n`); } catch { /* keep polling */ }
  }

  /** One request, answered whatever happens: a handler that throws or never finishes
   * still gets the driver an answer, and the next request its turn. */
  private async answerFor(request: Taken): Promise<Answer> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tooLong = new Promise<Answer>(resolve => { timer = setTimeout(() => resolve(TOO_LONG), this.handleTimeoutMs); });
    try {
      return await Promise.race([this.ports.handle(request.op, request.args), tooLong]);
    } catch (error) {
      this.note(`${request.op} threw: ${error instanceof Error ? error.stack ?? error.message : String(error)}`);
      return FAILED;
    } finally { clearTimeout(timer); }
  }

  get running(): boolean { return this.abort !== undefined; }

  start(): void {
    if (this.abort) return;
    const abort = this.abort = new AbortController();
    this.loop = this.run(abort.signal)
      .catch(error => this.note(`poller stopped unexpectedly: ${String(error)}`))
      // A loop that ended on its own must not look alive, or start() would do nothing.
      .finally(() => { if (this.abort === abort) { this.abort = undefined; this.loop = undefined; } });
  }

  /** Ends the open poll and waits for the loop. Work already being handled finishes, but
   * its answer is not posted: the driver backend it was for is going away. */
  async stop(): Promise<void> {
    const abort = this.abort, loop = this.loop;
    if (!abort) return;
    this.abort = undefined; this.loop = undefined;
    abort.abort();
    await loop;
  }

  /** Handles one request and posts its answer. Never rejects. */
  private async serve(request: Taken, signal: AbortSignal, isGivenUp = false): Promise<void> {
    if (signal.aborted) return;
    const answer = isGivenUp ? GIVEN_UP : await this.answerFor(request);
    if (signal.aborted) return;
    // Not retried: the driver times the request out and tells the user so.
    try {
      const posted = await this.ports.request("POST", this.paths.result(request.id), answer, signal);
      if (posted.status !== 200) this.note(`the driver backend refused the answer to request ${request.id} (${posted.status})`);
    } catch (error) { if (!signal.aborted) this.note(`could not answer request ${request.id}: ${String(error)}`); }
  }

  private async run(signal: AbortSignal): Promise<void> {
    let turn: Promise<void> = Promise.resolve(), overtakings = 0;
    const accept = async (request: Taken): Promise<void> => {
      if (this.ports.overtakes?.(request.op, request.args)) {
        overtakings++;
        await this.serve(request, signal);
        return;
      }
      const before = overtakings;
      turn = turn.then(() => this.serve(request, signal, before !== overtakings));
      if (!this.ports.overtakes) await turn;
    };
    try { await this.take(signal, accept); } finally { await turn; }
  }

  private async take(signal: AbortSignal, accept: (request: Taken) => Promise<void>): Promise<void> {
    let failures = 0;
    while (!signal.aborted) {
      let taken: Taken[];
      try {
        const reply = await this.ports.request("POST", this.paths.take, { wait: TAKE_WAIT_SEC }, signal);
        if (reply.status !== 200) throw new Error(`status ${reply.status}`);
        const body = reply.body as { requests?: unknown } | null;
        taken = Array.isArray(body?.requests) ? body.requests.filter(wellFormed) : [];
        failures = 0;
        this.ports.polled?.();
      } catch (error) {
        if (signal.aborted) return;
        // One line per run of failures: a driver backend that is restarting fails every poll.
        if (failures === 0) {
          this.note(`cannot reach the driver backend: ${String(error)}`);
          this.ports.unreachable?.();
        }
        const wait = RETRY_DELAYS_MS[Math.min(failures, RETRY_DELAYS_MS.length - 1)]!;
        failures++;
        try { await this.ports.delay(wait, signal); } catch { return; }
        continue;
      }
      for (const request of taken) await accept(request);
    }
  }
}
