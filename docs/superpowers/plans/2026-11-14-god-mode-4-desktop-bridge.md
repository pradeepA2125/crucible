# God Mode 4: Desktop Bridge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The desktop app runs the driver backend and carries out its requests against the open projects, so god mode can be used by typing, before any new screen exists.

**Architecture:** The driver backend is opened as a special project whose folder lives in the app's profile, so the existing project host gives it a runtime, Setup (its own provider), a chat view and a composer with no new UI. Its backend is spawned with `CRUCIBLE_DRIVER_MODE=1`. A new, Electron-free `DriverBridge` implements the nine operations of plan 3's host contract over a small port each project host exposes (authenticated requests to that project's backend, admission facts, wake). A `DriverPoller` long-polls the driver backend, hands each request to the bridge and posts the answer. The main process wires the bridge to the project pool and registry.

**Tech Stack:** TypeScript, Electron main process, vitest (`apps/desktop`), the shared host code under `apps/vscode-extension/src`.

**Spec:** `docs/superpowers/specs/2026-11-13-god-mode-design.md` ("Decisions I made": the desktop host carries out the driver's tool calls; "Trust" rule 6; "Constraints"; "Starting from nothing").

**Builds on:** plan 3's host contract (`docs/superpowers/plans/2026-11-14-god-mode-3-driver-backend.md`, section "The host contract") and plan 2's `driver: {reading, marked}` field.

## Global Constraints

- God mode is off unless the app is started with `CRUCIBLE_DESKTOP_GOD_MODE=1`. With it off, nothing in this plan runs and nothing is listed. This plan is the typed, pre-UI stage; plan 5 replaces the entry point with the Stage.
- The driver project's folder is `<profile>/driver/God mode`. It is created by the app, never chosen by the user, and never offered as a target to the driver itself (it is left out of every list).
- The driver backend's spawn environment has `CRUCIBLE_DRIVER_MODE=1`, and never carries `CRUCIBLE_INJECTION_DEFENSE` set to an off value.
- Backends never talk to each other and no backend receives another's token: every request to a project goes through that project host's own gate (spec decision).
- Admission (spec Trust rule 6), in this order, with these exact sentences as `reason`:
  1. not open in the app → no reading, no driving: `<name> is not open; open it in the app first.`
  2. not set up (no runtime or no provider) → no reading, no driving: `<name> is not set up yet.`
  3. open in another Crucible client (this app is an observer) → reading only: `<name> is open in another Crucible client; I can read it but not drive it.`
  4. not trusted → reading only: `<name> is not trusted yet; trust it in the app before I can drive it.`
  5. otherwise reading and driving, `reason` is `""`.
- A project in Recents that is not open is never opened by god mode. This narrows the spec, which said such a project "is searched only when the user names it": opening a project switches what is on screen and starts its backend, so here the user opens it first and god mode says so. Revisit when the Stage exists (plan 5).
- A paused project is woken for a read or an action that names it. Listing and searching across all projects never wake anything; a paused project's chats are listed from the last listing the bridge saw.
- A `stop_chat` with `marked: true` is carried out only when the user's own words (`utterance`) contain a stop word (`stop`, `cancel`, `halt`, `abort`, `kill`, `pause`, case-insensitive, whole word). Otherwise it is refused: `I can only stop a chat when you ask me to stop it.` Sends need no such check: the receiving chat applies the trust rules.
- A send is never repeated by the bridge. A request that fails after the project's backend may have received it is answered `ok: false` with a sentence saying it may have been delivered.
- Every refusal is one plain sentence a person can be told, with the project's name, never its id or a status code.
- No new React component in this plan. If a visual change turns out to be needed, stop and follow `docs/design/desktop-2026-10-21/react-ui-guidelines.md` (reuse existing components and tokens; check Dark and Light, wide and narrow).
- Tests: `npm run -w @crucible/desktop test` and `npm run -w @crucible/desktop typecheck`. After changing `apps/editor-client`, build it first (`npm run -w @crucible/editor-client build`).
- Each task ends with a commit step. Commit only if Pradeep has said to commit as you go for this plan.

## The project backend routes the bridge uses

| Purpose | Request | Answer used |
|---|---|---|
| chats of a project | `GET /v1/chat/threads?workspace=<root>` | `threads[]`: `thread_id, title, message_count, turn_active, pending_gates, gate_kinds, updated_at, last_turn` |
| search | `GET /v1/chat/history/search?workspace=&query=&limit=` | `hits[]` |
| summary | `GET /v1/chat/threads/{id}/summary` | `{title, state_label, text}`; 404 → the chat no longer exists |
| page | `GET /v1/chat/threads/{id}/page?before=&limit=` | `{title, messages, next_before, tool_calls_omitted}`; 404 as above |
| new chat | `POST /v1/chat/threads {workspace, title: "New Chat"}` | `thread_id` |
| send | `POST /v1/chat/threads/{id}/message {content, driver: {reading, marked}, expected_process_id}` | 200 (an event stream: cancel the body, the turn is detached); 409 `detail.code == "turn_active"` with `detail.active_turn_id` |
| correction | `POST /v1/chat/threads/{id}/conversation {message_id, text, intent: "steer", expected_turn_id, expected_process_id, driver}` | 200; 409 `turn_not_active` → the turn ended meanwhile |
| stop | `POST /v1/chat/threads/{id}/stop` | `{ok: bool}` |

Driver backend: `POST /v1/driver/requests/take {wait: 25}` → `{requests: [{id, op, args}]}`; `POST /v1/driver/requests/{id}/result {ok, result | error}`.

## Review Focus

1. **The target project changes under a request**: it is removed, paused by the idle timer, or its backend restarts between admission and the send. The request is refused or reports "may have been delivered"; it never reaches a different backend and never silently succeeds.
2. **A send that starts no turn**: the `/message` call answers 409 `turn_active` and the correction then answers 409 `turn_not_active` (the turn ended in between). The bridge tries the send once more and only once.
3. **The driver asks about itself or a project it must not touch**: the driver project's id, an observer project, an untrusted project. Reads follow the admission table; no action reaches the backend.
4. **The app quits, or the driver project is paused, while a request is in flight**: the poller stops without throwing and without answering a request for a driver backend that is gone.
5. **Chat ids and project ids from the model that are not ids at all** (`../../v1/tasks`, an id with a slash or a query string): never interpolated raw into a URL; refused as an unknown chat or project.

Tests for these are in Task 3 (1, 2), Task 1 (3, 5), Task 4 (4).

## File Structure

- Create `apps/desktop/src/driver/bridge.ts`: `DriverBridge`, the nine operations, admission. No Electron, no `fetch`: everything goes through ports.
- Create `apps/desktop/src/driver/poller.ts`: `DriverPoller`, the take → handle → answer loop.
- Create `apps/desktop/src/driver/project.ts`: `driverRoot(profile)`, `isDriverRoot`, `godModeEnabled(env)`.
- Modify `apps/desktop/src/runtime.ts`: a `driver` option that adds the spawn environment.
- Modify `apps/desktop/src/host.ts`: `HostPorts.driver`, `driverPort()`, starting and stopping the poller with the backend.
- Modify `apps/desktop/src/main.ts`: the God mode project entry, bridge ports over the pool and registry, opening a chat.
- Tests: `apps/desktop/test/driver-bridge.test.ts`, `driver-poller.test.ts`, `driver-project.test.ts`, additions to `runtime.test.ts` and `project-host.test.ts`.
- Modify repo `CLAUDE.md`.

---

### Task 1: The bridge's ports, admission, and listing projects

**Files:**
- Create: `apps/desktop/src/driver/bridge.ts`
- Test: `apps/desktop/test/driver-bridge.test.ts`

**Interfaces:**
- Produces:

```ts
export type Answer = { ok: true; result: Record<string, unknown> } | { ok: false; error: string };

export interface ProjectFacts {
  setUp: boolean;                         // runtime installed and a provider configured
  role: "owner" | "observer" | "unknown"; // from the project's /v1/project/session
  trusted: boolean;
}
export interface BackendReply { status: number; body: unknown }
export interface DriverProject {
  readonly id: string;
  readonly name: string;
  readonly root: string;
  open(): boolean;                        // has a host in the app (loaded)
  running(): boolean;                     // its backend is up
  facts(): Promise<ProjectFacts>;
  wake(): Promise<void>;                  // start a paused backend; throws Error(sentence)
  request(method: "GET" | "POST", path: string,
          options?: { query?: Record<string, string | number | undefined>; body?: unknown;
                      detach?: boolean }): Promise<BackendReply>;
  processId(): Promise<string>;           // the owned approval process id
  refreshed(): void;                      // tell the host its thread list changed
}
export interface BridgePorts {
  projects(): DriverProject[];            // every project in Recents except the driver's own
  openChat(projectId: string, chatId: string): Promise<boolean>;
  log(text: string): void;
}
export interface Admission { read: boolean; drive: boolean; reason: string }

export class DriverBridge {
  constructor(ports: BridgePorts);
  handle(op: string, args: Record<string, unknown>): Promise<Answer>;
  admission(project: DriverProject): Promise<Admission>;
}
export const CHAT_ID = /^chat-[0-9a-f]{12}$/;   // the backend's thread id shape
```

Rules:
- `handle` never throws. An unknown `op` answers `{ok: false, error: "God mode cannot do that."}`. An exception inside an operation is logged through `ports.log` and answered `{ok: false, error: "Something went wrong in the app while doing that."}`.
- A `project` argument must equal the `id` of a project in `ports.projects()`; anything else answers `I don't know that project.` A `chat_id` must match `CHAT_ID`; anything else answers `I don't know that chat.` Both checks happen before any request (Review Focus 5).
- `admission` implements the Global Constraints table, with `<name>` the project's `name`. `facts()` is asked only for an open project.
- `list_projects` answers `{projects: [{id, name, state, drivable, reason}]}` where `state` is `"not_loaded"` (not open), `"paused"` (open, not running) or `"loaded"`, `drivable` is the admission's `drive`, in the order of `ports.projects()`.
- `request` paths passed by the bridge are built only from constants and validated ids, each id through `encodeURIComponent`.

- [ ] **Step 1: Write the failing tests**

```ts
function project(over: Partial<FakeProject> = {}): FakeProject   // records requests; scripted replies
function bridge(projects: FakeProject[], openChat = vi.fn(async () => true)) { ... }

it("lists projects with state and why one cannot be driven", async () => {
  const b = bridge([
    project({ id: "a", name: "crucible" }),
    project({ id: "b", name: "docs", running: false }),
    project({ id: "c", name: "site", open: false }),
    project({ id: "d", name: "api", facts: { setUp: true, role: "observer", trusted: true } }),
    project({ id: "e", name: "lab", facts: { setUp: true, role: "owner", trusted: false } }),
    project({ id: "f", name: "new", facts: { setUp: false, role: "unknown", trusted: false } }),
  ]);
  expect(await b.handle("list_projects", {})).toEqual({ ok: true, result: { projects: [
    { id: "a", name: "crucible", state: "loaded", drivable: true, reason: "" },
    { id: "b", name: "docs", state: "paused", drivable: true, reason: "" },
    { id: "c", name: "site", state: "not_loaded", drivable: false, reason: "site is not open; open it in the app first." },
    { id: "d", name: "api", state: "loaded", drivable: false, reason: "api is open in another Crucible client; I can read it but not drive it." },
    { id: "e", name: "lab", state: "loaded", drivable: false, reason: "lab is not trusted yet; trust it in the app before I can drive it." },
    { id: "f", name: "new", state: "loaded", drivable: false, reason: "new is not set up yet." },
  ] } });
});

it("admission: read and drive per situation", async () => { /* the five rows of the table */ });

it("refuses ids that are not ids before any request", async () => {
  const p = project({ id: "a" }); const b = bridge([p]);
  for (const chat_id of ["../../v1/tasks", "chat-1/stop", "chat-0123456789ab?x=1", "", 7])
    expect(await b.handle("chat_summary", { project: "a", chat_id })).toEqual({ ok: false, error: "I don't know that chat." });
  expect(await b.handle("chat_summary", { project: "nope", chat_id: "chat-0123456789ab" }))
    .toEqual({ ok: false, error: "I don't know that project." });
  expect(p.requests).toEqual([]);
});

it("never throws: unknown op and an internal error are sentences", async () => { ... });
```

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-bridge`
Expected: `Cannot find module '../src/driver/bridge.js'`.

- [ ] **Step 3: Implement the types, `admission`, id validation, `handle`'s dispatch and `list_projects`.**

- [ ] **Step 4: Run and see them pass**

Run: `npm run -w @crucible/desktop test -- driver-bridge && npm run -w @crucible/desktop typecheck`
Expected: all pass, no type errors.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/driver/bridge.ts apps/desktop/test/driver-bridge.test.ts
git commit -m "feat(desktop): god mode bridge ports, admission and project listing"
```

---

### Task 2: Reading chats across projects

**Files:**
- Modify: `apps/desktop/src/driver/bridge.ts`
- Test: `apps/desktop/test/driver-bridge.test.ts`

**Interfaces:**
- Consumes: Task 1's `DriverProject.request`, `admission`.
- Produces the operations `list_chats`, `search_chats`, `chat_summary`, `read_chat` with the result shapes of plan 3's host contract.

Rules:
- `list_chats {project, limit, offset}`: for one named project, wake it if paused, then list. With `project` null, list every open project the bridge may read: running ones are asked now; paused ones contribute the chats from the bridge's last successful listing of that project (nothing when there is none). Rows from all projects are merged, newest `updated_at` first, then `offset` and `limit` applied; `remaining` is what is left after the page.
- A row's `state` is `"waiting"` when `pending_gates > 0`, else `"working"` when `turn_active`, else `"idle"`; `last_outcome` is `last_turn.outcome` or null; `project` is the project id and `project_name` its name.
- `search_chats {query, project, limit}`: named project → wake if paused and search it; null → search every running readable project (no waking), merge hits newest first, cut to `limit`. Each hit gains `project` and `project_name`.
- `chat_summary` and `read_chat`: admission `read`, wake if paused, one request; a 404 answers `That chat no longer exists.`
- A project that fails to answer (network error, non-200) is skipped in the all-projects forms and logged; in the named forms it answers `<name> did not answer.`
- A named project the bridge may not read answers its admission `reason`.

- [ ] **Step 1: Write the failing tests**

```ts
it("lists chats across running projects, newest first, with paging", async () => { ... });
  // two projects with interleaved updated_at → merged order; offset/limit; remaining
  // states: waiting (command) / working / idle with last_outcome "failed"

it("a paused project's chats come from the last listing and it is not woken", async () => { ... });
  // list once while running, then running=false → second list still has its rows; wake not called

it("naming a paused project wakes it for a list, a search, a summary and a page", async () => { ... });

it("search merges hits from running projects only and adds the project", async () => { ... });

it("summary and page pass through, and a 404 is a plain sentence", async () => { ... });

it("a project that is not readable answers its reason; one that fails is skipped or named", async () => { ... });
```

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-bridge`
Expected: the new tests fail with `God mode cannot do that.`

- [ ] **Step 3: Implement the four read operations and the per-project listing cache.**

- [ ] **Step 4: Run and see them pass**

Run: `npm run -w @crucible/desktop test -- driver-bridge && npm run -w @crucible/desktop typecheck`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/driver/bridge.ts apps/desktop/test/driver-bridge.test.ts
git commit -m "feat(desktop): god mode reads chats across open projects"
```

---

### Task 3: Starting, sending, stopping and opening

**Files:**
- Modify: `apps/desktop/src/driver/bridge.ts`
- Test: `apps/desktop/test/driver-bridge.test.ts`

**Interfaces:**
- Consumes: Tasks 1 and 2; `BridgePorts.openChat`; `DriverProject.processId`, `refreshed`.
- Produces the operations `start_chat`, `send_to_chat`, `stop_chat`, `open_chat`.

Rules:
- Every action requires admission `drive`; otherwise it answers the admission `reason` and makes no request. The project is woken first if paused.
- `send_to_chat {project, chat_id, utterance, reading, marked}`:
  1. `POST …/message` with `{content: utterance, driver: {reading, marked}, expected_process_id}` and `detach: true`. 200 → `{delivered: "started"}`.
  2. 409 with `detail.code == "turn_active"` → `POST …/conversation` with a fresh uuid `message_id`, `text: utterance`, `intent: "steer"`, `expected_turn_id: detail.active_turn_id`, `expected_process_id`, `driver`. 200 → `{delivered: "correction"}`.
  3. That correction answering 409 `turn_not_active` (the turn ended in between) → step 1 once more, and only once. A second 409 answers `<name> is busy; try again in a moment.`
  4. 404 → `That chat no longer exists.` Any other status, or a thrown request on step 1 or 2, answers `I couldn't confirm that <name> got it. It may have been delivered: check the chat before sending again.`
- `start_chat {project, utterance, reading, marked}`: `POST /v1/chat/threads {workspace: root, title: "New Chat"}`, then the send above to the new id. Answer `{chat_id, title}` where `title` is the reading on one line, first 50 characters. If the thread was created but the send failed, the answer is the send's error.
- `stop_chat {project, chat_id, utterance, marked}`: the marked rule from Global Constraints, then `POST …/stop`; answer `{stopped: body.ok === true}`.
- `open_chat {project, chat_id, utterance, marked}`: `ports.openChat(project, chat_id)`; answer `{opened}`. Opening needs admission `read` only (looking is not driving).
- After a successful start, send or stop, call the project's `refreshed()`.
- `utterance`, `reading` must be non-empty strings and `marked` a boolean, else `That request was not complete.` with no request made.

- [ ] **Step 1: Write the failing tests**

```ts
it("a send starts a turn with the user's words and the reading as advice", async () => {
  // → POST /v1/chat/threads/chat-…/message body {content: "tell it to run tests",
  //     driver: {reading: "Run pytest", marked: true}, expected_process_id: "proc-1"}, detach true
  // → {ok: true, result: {delivered: "started"}}; refreshed called
});
it("a send to a running chat becomes a correction for exactly that turn", async () => { ... });
it("a turn that ended in between gets one more send, not a loop", async () => { ... });
  // 409 turn_active → 409 turn_not_active → 200  ⇒ started (3 requests)
  // 409 turn_active → 409 turn_not_active → 409 turn_active ⇒ "<name> is busy; try again in a moment." (3 requests)
it("an unclear outcome says it may have been delivered and is not retried", async () => { ... });
  // request throws / status 500 on the message call → the sentence; exactly 1 request
it("starting a chat creates it, sends to it, and titles it from the reading", async () => { ... });
it("actions on a project that cannot be driven make no request", async () => { ... });
  // observer, untrusted, not set up, not open → the reason; requests == []
it("an action wakes a paused project first", async () => { ... });
it("a marked stop needs the user's own stop word", async () => {
  // marked true, utterance "what's going on?" → refused, no request
  // marked true, utterance "please STOP the crucible one" → POST …/stop
  // marked false, utterance "what's going on?" → POST …/stop
});
it("open asks the app and needs only read access", async () => { ... });
it("the project changing under a request never reaches another backend", async () => {
  // wake() rejects with "docs was removed." → that sentence; no request
  // running() flips false after admission → woken again, same project object, never another
});
```

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-bridge`
Expected: the new tests fail with `God mode cannot do that.`

- [ ] **Step 3: Implement the four actions.**

- [ ] **Step 4: Run and see them pass**

Run: `npm run -w @crucible/desktop test -- driver-bridge && npm run -w @crucible/desktop typecheck`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/driver/bridge.ts apps/desktop/test/driver-bridge.test.ts
git commit -m "feat(desktop): god mode starts, sends to, stops and opens chats"
```

---

### Task 4: The poller

**Files:**
- Create: `apps/desktop/src/driver/poller.ts`
- Test: `apps/desktop/test/driver-poller.test.ts`

**Interfaces:**
- Consumes: `DriverBridge.handle`, `Answer`.
- Produces:

```ts
export interface PollerPorts {
  request(method: "POST", path: string, body: unknown, signal: AbortSignal): Promise<BackendReply>;
  handle(op: string, args: Record<string, unknown>): Promise<Answer>;
  log(text: string): void;
  delay(ms: number, signal: AbortSignal): Promise<void>;
}
export class DriverPoller {
  constructor(ports: PollerPorts);
  start(): void;          // idempotent
  stop(): Promise<void>;  // aborts the open poll, waits for the loop to end
  get running(): boolean;
}
export const TAKE_WAIT_SEC = 25;
export const RETRY_DELAYS_MS = [1000, 2000, 5000];   // then 5000 repeatedly
```

Rules:
- The loop: `POST /v1/driver/requests/take {wait: TAKE_WAIT_SEC}`; for each request, in order, `handle(op, args)` then `POST /v1/driver/requests/{id}/result` with the answer. Requests of one take are handled one at a time: the driver's turn issues them in order and two sends must not race.
- A failed take (thrown, or non-200) waits the next delay in `RETRY_DELAYS_MS` and tries again; a successful take resets the delays. Failures are logged once per run of failures, not once per attempt.
- A failed result post is logged and not retried (the driver times the request out and says so).
- `stop()` aborts the in-flight take through its signal. A request being handled when `stop()` is called is allowed to finish, but its answer is not posted. Nothing is thrown out of the loop.

- [ ] **Step 1: Write the failing tests**

```ts
it("takes, handles in order, and answers each request", async () => { ... });
it("backs off on failures and recovers", async () => { ... });      // delays 1000, 2000, 5000, 5000; reset after success
it("a failed answer is logged and the loop goes on", async () => { ... });
it("stop aborts the open poll and posts nothing for work in flight", async () => { ... });
it("start is idempotent and stop on a stopped poller is a no-op", async () => { ... });
```

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-poller`
Expected: `Cannot find module '../src/driver/poller.js'`.

- [ ] **Step 3: Implement `DriverPoller`.**

- [ ] **Step 4: Run and see them pass**

Run: `npm run -w @crucible/desktop test -- driver-poller && npm run -w @crucible/desktop typecheck`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add apps/desktop/src/driver/poller.ts apps/desktop/test/driver-poller.test.ts
git commit -m "feat(desktop): poll the god mode driver for requests and answer them"
```

---

### Task 5: The driver project and a project's driver port

**Files:**
- Create: `apps/desktop/src/driver/project.ts`
- Modify: `apps/desktop/src/runtime.ts` (`createDesktopRuntime`), `apps/desktop/src/host.ts` (`HostPorts`, the returned object)
- Test: `apps/desktop/test/driver-project.test.ts`, additions to `apps/desktop/test/runtime.test.ts` and `apps/desktop/test/project-host.test.ts`

**Interfaces:**
- Consumes: `DriverProject`, `ProjectFacts`, `BackendReply` (Task 1); `DriverPoller` (Task 4).
- Produces:

```ts
// driver/project.ts
export const DRIVER_FOLDER_NAME = "God mode";
export function driverRoot(profile: string): string;                 // <profile>/driver/God mode, created 0700
export function isDriverRoot(profile: string, root: string): boolean;
export function godModeEnabled(env: NodeJS.ProcessEnv): boolean;     // CRUCIBLE_DESKTOP_GOD_MODE in 1/true/yes/on

// runtime.ts
createDesktopRuntime(ports, install?, canStart?, options?: { driver?: boolean })

// host.ts
interface HostPorts { ...; driver?: { handle(op: string, args: Record<string, unknown>): Promise<Answer> } }
// on the object createProjectHost returns:
driverPort(): Omit<DriverProject, "id" | "name" | "open">
```

Rules:
- With `options.driver`, `DesktopRuntime.getProviderSettings()` adds `CRUCIBLE_DRIVER_MODE: "1"` to `extraEnv` and deletes `CRUCIBLE_INJECTION_DEFENSE` from it.
- A host created with `ports.driver` is the driver project's host: it creates its runtime with `{driver: true}`; when its backend becomes ready it starts a `DriverPoller` whose `request` uses the host's own gate against its own backend and whose `handle` is `ports.driver.handle`; it stops the poller before its backend is paused and on dispose. `pause()` first awaits `poller.stop()`.
- `driverPort()` on any host:
  - `root`, `running()` (`backendRunning()`).
  - `facts()`: `setUp` is "runtime installed, no runtime update needed, and provider settings exist"; `role` and `trusted` come from the same `/v1/project/session` read the host already does (`readAccess(false)`), `"unknown"` and `false` when it cannot be read or the backend is not running.
  - `wake()`: starts the backend when it is not running (the same call `start()` makes, without touching the view), and throws `Error("<folder name> could not be started.")` when it is still not running afterwards.
  - `request(method, path, {query, body, detach})`: an authenticated fetch to this host's backend through its gate with a 15 second timeout; `detach` cancels the response body after the status is read (as `requestProjectIndex` does). It throws when the backend is not running.
  - `processId()`: the `process_id` from `readAccess(false)`; throws when the host is not the owner.
  - `refreshed()`: `refreshThreadList()`.

- [ ] **Step 1: Write the failing tests**

```ts
// driver-project.test.ts
it("the driver folder is inside the profile and recognised", () => { ... });
it("god mode is off unless the flag is set", () => { ... });

// runtime.test.ts
it("a driver runtime spawns in driver mode and cannot switch the injection defence off", async () => {
  // settings with extraEnv {CRUCIBLE_INJECTION_DEFENSE: "0"} → result has CRUCIBLE_DRIVER_MODE "1" and no CRUCIBLE_INJECTION_DEFENSE
  // without the option → neither key is touched
});

// project-host.test.ts (fixture style already in the file)
it("a project's driver port reports facts and refuses requests when its backend is down", async () => { ... });
it("the driver project's host starts the poller with its backend and stops it on pause and dispose", async () => { ... });
```

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-project runtime project-host`
Expected: failures for the missing module, option and method.

- [ ] **Step 3: Implement `driver/project.ts` and the runtime option.**

- [ ] **Step 4: Implement `driverPort()` and the poller lifecycle in `host.ts`.**

- [ ] **Step 5: Run and see them pass**

Run: `npm run -w @crucible/desktop test && npm run -w @crucible/desktop typecheck`
Expected: the whole desktop suite passes.

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/driver/project.ts apps/desktop/src/runtime.ts apps/desktop/src/host.ts apps/desktop/test
git commit -m "feat(desktop): the god mode project and each project's driver port"
```

---

### Task 6: Wire it into the app

**Files:**
- Modify: `apps/desktop/src/main.ts`
- Test: `apps/desktop/test/driver-wiring.test.ts` (for the pure helper below)

**Interfaces:**
- Consumes: `DriverBridge`, `driverRoot`, `isDriverRoot`, `godModeEnabled`, each host's `driverPort()`.
- Produces, in a new `apps/desktop/src/driver/wiring.ts` so it can be tested without Electron:

```ts
export function driverProjects(input: {
  recents: Array<{ id: string; name: string; root: string }>;
  hostOf(id: string): { driverPort(): Omit<DriverProject, "id" | "name" | "open"> } | undefined;
  isDriver(root: string): boolean;
}): DriverProject[];
```

Rules:
- `driverProjects` maps every Recents entry except the driver's own to a `DriverProject`. For an entry with no host: `open()` false, `running()` false, and `facts`/`wake`/`request`/`processId` throw `Error("<name> is not open; open it in the app first.")`.
- In `main.ts`, when `godModeEnabled(process.env)`:
  - at startup, after the registry is read, ensure the driver folder exists and is in Recents (so it is listed as "God mode" and opens like any project);
  - `openProject` passes `driver: { handle: (op, args) => bridge.handle(op, args) }` to `createProjectHost` when the root is the driver's;
  - the bridge's ports are `projects: () => driverProjects({recents: registry.list(), hostOf: id => pool.get(id), isDriver: root => isDriverRoot(profile, root)})`, `openChat: (projectId, chatId) => selectRecent(projectId, chatId).then(() => true, () => false)`, and `log`.
- The driver project cannot be removed from Recents while god mode is enabled (the existing remove path answers `God mode's own project cannot be removed while god mode is on.`).
- With the flag off, the driver folder is not created, not listed, and `openProject` never passes `driver`.

- [ ] **Step 1: Write the failing tests** for `driverProjects`: the driver entry is left out; an entry with a host delegates every method; an entry without a host is not open and its methods throw the sentence.

- [ ] **Step 2: Run and see them fail**

Run: `npm run -w @crucible/desktop test -- driver-wiring`
Expected: `Cannot find module '../src/driver/wiring.js'`.

- [ ] **Step 3: Implement `driver/wiring.ts`.**

- [ ] **Step 4: Wire `main.ts`** per the rules above.

- [ ] **Step 5: Run the desktop suite, typecheck and build**

Run: `npm run -w @crucible/desktop test && npm run -w @crucible/desktop typecheck && npm run -w @crucible/desktop build`
Expected: all pass and the build succeeds. `test/boundary.test.ts` and `test/package.test.ts` still pass (no new Electron import outside `main.ts`, no new packaged dependency).

- [ ] **Step 6: Commit**

```bash
git add apps/desktop/src/driver/wiring.ts apps/desktop/src/main.ts apps/desktop/test/driver-wiring.test.ts
git commit -m "feat(desktop): open god mode as a project and bridge it to the open projects"
```

---

### Task 7: Try it in the app, then the project guide

**Files:**
- Modify: `CLAUDE.md` (repo root)

- [ ] **Step 1: Run every TypeScript suite**

Run: `npm run test && npm run typecheck`
Expected: all workspaces pass.

- [ ] **Step 2: Try it by typing in the built app.** Start the desktop app with `CRUCIBLE_DESKTOP_GOD_MODE=1` and a runtime that includes plans 1 to 3 (an editable dev install of `services/agentd-py` from this branch; see `scripts/dev/install-local.sh`). With two trusted projects open that each have a chat:
  1. Open "God mode" from Projects, finish Setup for it (its own provider), and ask: `what's going on?` Expect one or two sentences per project and, in the transcript, pills for `list_chats` only.
  2. Ask: `start a chat in <project> that adds a hello function to util.py`. Expect the project to show a new chat whose user message is your sentence and whose title is the reading; in Full access that project must run it under Auto.
  3. While it runs, ask: `tell it to also add a test`. Expect a correction to reach the running turn.
  4. Ask: `stop it`. Expect the turn to stop.
  5. Ask: `open that chat`. Expect the app to switch to the project and chat.
  6. Mark one project untrusted and ask god mode to change something there. Expect the "not trusted yet" sentence and no new message in that project.
  Record what happened for each. Check the chat view in Dark and Light at wide and narrow widths, since the driver's transcript is new content in an existing view. If the app or runtime cannot be started in this environment, say so plainly instead of claiming the check.

- [ ] **Step 3: Document it in `CLAUDE.md`**: a "Desktop bridge (god mode plan 4)" subsection covering the flag, the driver project folder and why it is a project, `DriverBridge` and its ports, the admission table, the marked-stop rule, the send → correction → one retry sequence, the poller's lifecycle with the driver backend, and what is still missing (the Stage, voice, announcements).

- [ ] **Step 4: Commit**

```bash
git add CLAUDE.md
git commit -m "docs(god-mode): document the desktop bridge"
```
