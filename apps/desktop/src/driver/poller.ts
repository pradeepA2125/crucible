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
  delay(ms: number, signal: AbortSignal): Promise<void>;
}

/** Under the driver backend's 30 s "app is connected" window, so one poll renews it. */
export const TAKE_WAIT_SEC = 25;
export const RETRY_DELAYS_MS = [1000, 2000, 5000];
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

  constructor(private readonly ports: PollerPorts) {}

  get running(): boolean { return this.abort !== undefined; }

  start(): void {
    if (this.abort) return;
    const abort = this.abort = new AbortController();
    this.loop = this.run(abort.signal).catch(error => this.ports.log(`[god mode] poller stopped unexpectedly: ${String(error)}\n`));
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

  private async run(signal: AbortSignal): Promise<void> {
    let failures = 0;
    while (!signal.aborted) {
      let taken: Taken[];
      try {
        const reply = await this.ports.request("POST", "/v1/driver/requests/take", { wait: TAKE_WAIT_SEC }, signal);
        if (reply.status !== 200) throw new Error(`status ${reply.status}`);
        const body = reply.body as { requests?: unknown } | null;
        taken = Array.isArray(body?.requests) ? body.requests.filter(wellFormed) : [];
        failures = 0;
      } catch (error) {
        if (signal.aborted) return;
        // One line per run of failures: a driver backend that is restarting fails every poll.
        if (failures === 0) this.ports.log(`[god mode] cannot reach the driver backend: ${String(error)}\n`);
        const wait = RETRY_DELAYS_MS[Math.min(failures, RETRY_DELAYS_MS.length - 1)]!;
        failures++;
        try { await this.ports.delay(wait, signal); } catch { return; }
        continue;
      }
      for (const request of taken) {
        const answer = await this.ports.handle(request.op, request.args);
        if (signal.aborted) return;
        try { await this.ports.request("POST", `/v1/driver/requests/${request.id}/result`, answer, signal); }
        // Not retried: the driver times the request out and tells the user so.
        catch (error) { if (!signal.aborted) this.ports.log(`[god mode] could not answer request ${request.id}: ${String(error)}\n`); }
      }
    }
  }
}
