/** God mode's bridge: carries out the driver backend's requests against the open projects
 * (god mode spec, "The desktop host carries out the driver's tool calls").
 *
 * The driver backend belongs to no project and holds no other backend's credentials. It
 * asks; this answers, through a small port each project host provides. Nothing here
 * imports Electron or calls fetch, so every rule below is tested directly. */

export type Answer = { ok: true; result: Record<string, unknown> } | { ok: false; error: string };

export interface ProjectFacts {
  /** The runtime is installed and a provider is configured. */
  setUp: boolean;
  /** From the project's own session: only the owner may start or change work. */
  role: "owner" | "observer" | "unknown";
  trusted: boolean;
}
export interface BackendReply { status: number; body: unknown }
export interface RequestOptions {
  query?: Record<string, string | number | undefined>;
  body?: unknown;
  /** The answer is an event stream for a detached turn: read the status, drop the body. */
  detach?: boolean;
}
export interface DriverProject {
  readonly id: string;
  readonly name: string;
  readonly root: string;
  /** Has a host in the app. */
  open(): boolean;
  /** Its backend is up. */
  running(): boolean;
  facts(): Promise<ProjectFacts>;
  /** Start a paused backend. Throws an Error whose message is a sentence for the user. */
  wake(): Promise<void>;
  request(method: "GET" | "POST", path: string, options?: RequestOptions): Promise<BackendReply>;
  /** The approval process id this app owns for the project. */
  processId(): Promise<string>;
  /** The project's chat list changed. */
  refreshed(): void;
}
export interface BridgePorts {
  /** Every project in Recents except the driver's own. */
  projects(): DriverProject[];
  openChat(projectId: string, chatId: string): Promise<boolean>;
  log(text: string): void;
  /** God mode's own updates on or off ("be quiet"). False when god mode is not on. */
  setAnnouncements(on: boolean): boolean;
}
export interface Admission { read: boolean; drive: boolean; reason: string }

/** The backend's thread id shape. Ids come from a model: nothing else reaches a URL. */
export const CHAT_ID = /^chat-[0-9a-f]{12}$/;

/** A refusal: its message is the one sentence the driver passes on. */
class Refusal extends Error {}

type Args = Record<string, unknown>;
type Operation = (args: Args) => Promise<Record<string, unknown>>;
type ChatRow = Record<string, unknown> & { updated_at: string };

const INCOMPLETE = "That request was not complete.";
/** What the user must have said themself before a stop that follows a read of chat content
 * is carried out. Nothing downstream checks a stop, so text the driver read must not be able
 * to cause one (plan 3 review). A plain word match: it assumes English. */
const STOP_WORD = /\b(stop|cancel|halt|abort|kill|pause)\b/i;

/** What a routed request carries (plan 3's host contract), validated. */
interface Routed { utterance: string; reading: string; marked: boolean }
function routed(args: Args): Routed {
  const { utterance, reading, marked } = args;
  if (typeof utterance !== "string" || !utterance.trim() || typeof reading !== "string" || !reading.trim() || typeof marked !== "boolean")
    throw new Refusal(INCOMPLETE);
  return { utterance, reading, marked };
}
function detailOf(reply: BackendReply): Record<string, unknown> { return record(record(reply.body).detail); }

const LIST_DEFAULT = 20, LIST_MAX = 50, SEARCH_DEFAULT = 8, SEARCH_MAX = 20;
/** The backend's page route refuses a limit outside 1..20 with a 422. */
const PAGE_DEFAULT = 10, PAGE_MAX = 20;

function wholeNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : undefined;
}
function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
function rows(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.filter(item => typeof item === "object" && item !== null) as Array<Record<string, unknown>> : [];
}
/** Newest first; ISO timestamps from one backend family compare as strings. */
function newestFirst<T>(items: T[], stamp: (item: T) => string): T[] {
  return [...items].sort((left, right) => stamp(right).localeCompare(stamp(left)));
}

export class DriverBridge {
  private readonly operations: Record<string, Operation>;
  /** A project's chats as last listed, so a paused project still shows what it was doing
   * without being started just to be looked at. */
  private readonly lastListing = new Map<string, ChatRow[]>();

  constructor(private readonly ports: BridgePorts) {
    this.operations = {
      list_projects: () => this.listProjects(),
      list_chats: args => this.listChats(args),
      search_chats: args => this.searchChats(args),
      chat_summary: args => this.oneChat(args, "summary"),
      read_chat: args => this.oneChat(args, "page", { before: wholeNumber(args.before),
        limit: Math.min(Math.max(wholeNumber(args.limit) ?? PAGE_DEFAULT, 1), PAGE_MAX) }),
      start_chat: args => this.startChat(args),
      send_to_chat: args => this.sendToChat(args),
      stop_chat: args => this.stopChat(args),
      open_chat: args => this.openChat(args),
      set_announcements: async args => {
        if (typeof args.on !== "boolean") throw new Refusal("on must be true or false.");
        if (!this.ports.setAnnouncements(args.on)) throw new Refusal("God mode is not on.");
        return { on: args.on };
      },
    };
  }

  /** Never throws: the driver gets an answer it can say, whatever happened here. */
  async handle(op: string, args: Args): Promise<Answer> {
    const operation = Object.hasOwn(this.operations, op) ? this.operations[op] : undefined;
    if (!operation) return { ok: false, error: "God mode cannot do that." };
    try {
      return { ok: true, result: await operation(args) };
    } catch (error) {
      if (error instanceof Refusal) return { ok: false, error: error.message };
      this.note(`${op} failed: ${error instanceof Error ? error.stack ?? error.message : String(error)}`);
      return { ok: false, error: "Something went wrong in the app while doing that." };
    }
  }

  /** Logging must never be why an answer is lost: the log is a file and can fail. */
  private note(text: string): void {
    try { this.ports.log(`[god mode] ${text}\n`); } catch { /* the answer matters more than the log line */ }
  }

  /** What god mode may do in a project (spec Trust rule 6). Reading needs an open, set-up
   * project; driving also needs this app to own it and the user to have trusted it. */
  async admission(project: DriverProject): Promise<Admission> {
    const no = (reason: string, read = false): Admission => ({ read, drive: false, reason });
    if (!project.open()) return no(`${project.name} is not open; open it in the app first.`);
    const facts = await project.facts();
    if (!facts.setUp) return no(`${project.name} is not set up yet.`);
    if (facts.role !== "owner") return no(`${project.name} is open in another Crucible client; I can read it but not drive it.`, true);
    if (!facts.trusted) return no(`${project.name} is not trusted yet; trust it in the app before I can drive it.`, true);
    return { read: true, drive: true, reason: "" };
  }

  /** A project by id or, since chat listings show the driver names, by one exact
   *  (case-insensitive) name. Anything else is refused with the open projects listed. */
  protected project(args: Args): DriverProject {
    const projects = this.ports.projects(), wanted = typeof args.project === "string" ? args.project : "";
    const byId = projects.find(p => p.id === wanted);
    if (byId) return byId;
    const byName = projects.filter(p => p.name.toLowerCase() === wanted.toLowerCase());
    if (wanted && byName.length === 1) return byName[0]!;
    const open = projects.map(p => `${p.name} (${p.id})`).join(", ");
    throw new Refusal(`I don't know that project.${open ? ` Open projects: ${open}.` : ""}`);
  }

  protected chatId(args: Args): string {
    if (typeof args.chat_id !== "string" || !CHAT_ID.test(args.chat_id)) throw new Refusal("I don't know that chat.");
    return args.chat_id;
  }

  /** A project named in a request, checked for reading and started if it was paused. */
  private async readable(args: Args): Promise<DriverProject> {
    const project = this.project(args);
    const admission = await this.admission(project);
    if (!admission.read) throw new Refusal(admission.reason);
    await this.awake(project);
    return project;
  }

  private async awake(project: DriverProject): Promise<void> {
    if (project.running()) return;
    try { await project.wake(); }
    catch (error) { throw new Refusal(error instanceof Error && error.message ? error.message : `${project.name} could not be started.`); }
  }

  /** One request to a project's own backend. A project that cannot be reached is named. */
  private async ask(project: DriverProject, method: "GET" | "POST", path: string, options?: RequestOptions): Promise<BackendReply> {
    try { return await project.request(method, path, options); }
    catch (error) {
      this.note(`${project.name} did not answer ${path}: ${error instanceof Error ? error.message : String(error)}`);
      throw new Refusal(`${project.name} did not answer.`);
    }
  }

  private async chatsOf(project: DriverProject): Promise<ChatRow[]> {
    const reply = await this.ask(project, "GET", "/v1/chat/threads", { query: { workspace: project.root } });
    if (reply.status !== 200) throw new Refusal(`${project.name} did not answer.`);
    const listed = rows(record(reply.body).threads).map((thread): ChatRow => ({
      project: project.id, project_name: project.name, chat_id: thread.thread_id, title: thread.title,
      state: Number(thread.pending_gates) > 0 ? "waiting" : thread.turn_active === true ? "working" : "idle",
      gate_kinds: Array.isArray(thread.gate_kinds) ? thread.gate_kinds : [],
      last_outcome: record(thread.last_turn).outcome ?? null,
      updated_at: String(thread.updated_at ?? ""), message_count: thread.message_count }));
    this.lastListing.set(project.id, listed);
    return listed;
  }

  private async listChats(args: Args): Promise<Record<string, unknown>> {
    const offset = wholeNumber(args.offset) ?? 0;
    const limit = Math.min(Math.max(wholeNumber(args.limit) ?? LIST_DEFAULT, 1), LIST_MAX);
    let all: ChatRow[];
    const unchecked: Array<{ project: string; project_name: string }> = [];
    if (args.project != null) {
      all = await this.chatsOf(await this.readable(args));
    } else {
      all = [];
      for (const project of this.ports.projects()) {
        if (!(await this.admission(project)).read) continue;
        // Looking across everything starts nothing: a paused project shows its last listing.
        // One never listed is named, so "no chats" is never claimed for chats nobody looked at.
        if (!project.running()) {
          const last = this.lastListing.get(project.id);
          if (last) all.push(...last); else unchecked.push({ project: project.id, project_name: project.name });
          continue;
        }
        try { all.push(...await this.chatsOf(project)); }
        catch (error) { if (!(error instanceof Refusal)) throw error; }
      }
    }
    const ordered = newestFirst(all, chat => chat.updated_at);
    const chats = ordered.slice(offset, offset + limit);
    const remaining = Math.max(0, ordered.length - offset - chats.length);
    return args.project != null ? { chats, remaining } : { chats, remaining, unchecked };
  }

  private async searchChats(args: Args): Promise<Record<string, unknown>> {
    const query = typeof args.query === "string" ? args.query.trim() : "";
    if (!query) throw new Refusal(INCOMPLETE);
    const limit = Math.min(Math.max(wholeNumber(args.limit) ?? SEARCH_DEFAULT, 1), SEARCH_MAX);
    const searchIn = async (project: DriverProject) => {
      const reply = await this.ask(project, "GET", "/v1/chat/history/search", { query: { workspace: project.root, query, limit } });
      if (reply.status !== 200) throw new Refusal(`${project.name} did not answer.`);
      return rows(record(reply.body).hits).map(hit => ({ ...hit, project: project.id, project_name: project.name }));
    };
    let hits: Array<Record<string, unknown>>;
    if (args.project != null) {
      hits = await searchIn(await this.readable(args));
    } else {
      hits = [];
      for (const project of this.ports.projects()) {
        if (!project.running() || !(await this.admission(project)).read) continue;
        try { hits.push(...await searchIn(project)); }
        catch (error) { if (!(error instanceof Refusal)) throw error; }
      }
    }
    return { hits: newestFirst(hits, hit => String(hit.timestamp ?? "")).slice(0, limit) };
  }

  private async oneChat(args: Args, view: "summary" | "page", query?: RequestOptions["query"]): Promise<Record<string, unknown>> {
    const chat = this.chatId(args);
    const project = await this.readable(args);
    const reply = await this.ask(project, "GET", `/v1/chat/threads/${encodeURIComponent(chat)}/${view}`, query ? { query } : undefined);
    if (reply.status === 404) throw new Refusal("That chat no longer exists.");
    if (reply.status !== 200) throw new Refusal(`${project.name} did not answer.`);
    return record(reply.body);
  }

  /** A project named in a request, checked for driving and started if it was paused. */
  private async drivable(args: Args): Promise<DriverProject> {
    const project = this.project(args);
    const admission = await this.admission(project);
    if (!admission.drive) throw new Refusal(admission.reason);
    if (!project.running()) {
      await this.awake(project);
      // A paused project's ownership and trust were remembered from when it last ran.
      // Now that it is running they can be read again, and they are what counts.
      const fresh = await this.admission(project);
      if (!fresh.drive) throw new Refusal(fresh.reason);
    }
    return project;
  }

  /** The approval process id this app has confirmed for the project. A send carries it so
   * the backend refuses one from an app that has not claimed the project's approval mode.
   * It is NOT the id in the project's session: that names the owner, this names the policy. */
  private async confirmed(project: DriverProject): Promise<string> {
    try { return await project.processId(); }
    catch (error) {
      this.note(`${project.name} has no confirmed approval mode: ${error instanceof Error ? error.message : String(error)}`);
      throw new Refusal(`${project.name} is not ready for god mode yet; open it in the app once, then try again.`);
    }
  }

  /** One request that starts or changes work, sorted by what is known about its outcome.
   * Only an unknown outcome says "may have been delivered": a refusal the backend stated,
   * or a failure before anything was sent, is a plain "not sent". */
  private async attempt(project: DriverProject, path: string, options: RequestOptions): Promise<BackendReply> {
    const notSent = new Refusal(`${project.name} did not accept that request; it was not sent.`);
    let reply: BackendReply;
    try { reply = await project.request("POST", path, options); }
    catch (error) {
      this.note(`request to ${project.name} ${path} failed: ${String(error)}`);
      // The gate refuses before a byte leaves; anything else may have reached the backend.
      if (error instanceof Error && error.name === "BackendAuthError") throw notSent;
      throw new Refusal(`I couldn't confirm that ${project.name} got it. It may have been delivered: check the chat before sending again.`);
    }
    if (reply.status === 200 || reply.status === 409) return reply;
    if (reply.status === 404) throw new Refusal("That chat no longer exists.");
    if (reply.status >= 500) throw new Refusal(`I couldn't confirm that ${project.name} got it. It may have been delivered: check the chat before sending again.`);
    throw notSent;
  }

  /** Pass the user's request to a chat. The bridge never repeats a send whose outcome it
   * cannot confirm: a second copy of a request is worse than being told to check. */
  private async deliver(project: DriverProject, chat: string, sent: Routed, expected_process_id: string): Promise<"started" | "correction"> {
    const driver = { reading: sent.reading, marked: sent.marked };
    const base = `/v1/chat/threads/${encodeURIComponent(chat)}`;
    const busy = new Refusal(`${project.name} is busy; try again in a moment.`);
    const notSent = new Refusal(`${project.name} did not accept that request; it was not sent.`);
    const send = () => this.attempt(project, `${base}/message`, { detach: true, body: { content: sent.utterance, driver, expected_process_id } });
    let reply = await send();
    // The chat is working: the request becomes a correction to exactly the turn that is
    // running. If that turn ended meanwhile, the chat is idle again and one more send
    // starts a turn; a second conflict is left to the user.
    for (let attempt = 0; reply.status === 409; attempt++) {
      const detail = detailOf(reply);
      if (detail.code === "approval_not_confirmed") throw new Refusal(`${project.name} is not ready for god mode yet; open it in the app once, then try again.`);
      if (detail.code !== "turn_active") throw notSent;
      if (attempt === 1 || typeof detail.active_turn_id !== "string") throw busy;
      const correction = await this.attempt(project, `${base}/conversation`, { body: {
        message_id: crypto.randomUUID(), text: sent.utterance, intent: "steer",
        expected_turn_id: detail.active_turn_id, expected_process_id, driver } });
      if (correction.status === 200) return "correction";
      if (detailOf(correction).code !== "turn_not_active") throw notSent;
      reply = await send();
    }
    return "started";
  }

  private async sendToChat(args: Args): Promise<Record<string, unknown>> {
    const chat = this.chatId(args), sent = routed(args);
    const project = await this.drivable(args);
    const delivered = await this.deliver(project, chat, sent, await this.confirmed(project));
    project.refreshed();
    return { delivered };
  }

  private async startChat(args: Args): Promise<Record<string, unknown>> {
    const sent = routed(args);
    const project = await this.drivable(args);
    // Before the chat exists: a project that would refuse the send must not be left with
    // an empty chat for every attempt.
    const expected = await this.confirmed(project);
    const created = await this.ask(project, "POST", "/v1/chat/threads", { body: { workspace: project.root, title: "New Chat" } });
    const chat = record(created.body).thread_id;
    if (created.status !== 200 || typeof chat !== "string" || !CHAT_ID.test(chat)) throw new Refusal(`${project.name} could not start a chat.`);
    await this.deliver(project, chat, sent, expected);
    project.refreshed();
    return { chat_id: chat, title: sent.reading.split(/\s+/).filter(Boolean).join(" ").slice(0, 50) };
  }

  private async stopChat(args: Args): Promise<Record<string, unknown>> {
    const chat = this.chatId(args);
    const { utterance, marked } = args;
    if (typeof utterance !== "string" || !utterance.trim() || typeof marked !== "boolean") throw new Refusal(INCOMPLETE);
    if (marked && !STOP_WORD.test(utterance)) throw new Refusal("I can only stop a chat when you ask me to stop it.");
    const project = await this.drivable(args);
    const reply = await this.ask(project, "POST", `/v1/chat/threads/${encodeURIComponent(chat)}/stop`);
    if (reply.status !== 200) throw new Refusal(`${project.name} did not answer.`);
    project.refreshed();
    return { stopped: record(reply.body).ok === true };
  }

  /** Looking is not driving: opening needs read access only. */
  private async openChat(args: Args): Promise<Record<string, unknown>> {
    const chat = this.chatId(args);
    const project = this.project(args);
    const admission = await this.admission(project);
    if (!admission.read) throw new Refusal(admission.reason);
    return { opened: await this.ports.openChat(project.id, chat) };
  }

  private async listProjects(): Promise<Record<string, unknown>> {
    const projects = [];
    for (const project of this.ports.projects()) {
      const admission = await this.admission(project);
      projects.push({ id: project.id, name: project.name,
        state: !project.open() ? "not_loaded" : project.running() ? "loaded" : "paused",
        drivable: admission.drive, reason: admission.reason });
    }
    return { projects };
  }
}
