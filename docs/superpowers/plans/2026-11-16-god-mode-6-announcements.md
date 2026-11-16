# God Mode 6: Announcements Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While god mode is on, it says one short sentence when a chat in a loaded project finishes a turn the user asked for, fails, is stopped by its provider, or starts waiting on a card; batched, never over the user, silenced by "be quiet".

**Architecture:** The backend records which kind of turn ended (`last_turn.turn_kind`). In the desktop main process, a pure detector compares successive reads of the existing 2 s tile feed and emits events; `GodModeSession` queues them by chat, rechecks them against the latest read, and flushes one templated sentence when 3 s have passed and it is quiet. Quiet = the overlay says the user is not speaking or typing, the voice host has no reply in progress, and the driver is not busy. The sentence is spoken through a new voice host entry point that reuses the reply machinery, or shown as a line when there is no voice session. "Be quiet" is a new driver tool carried out by the app; the voice front-man in the driver backend passes such requests (and status questions) to the driver.

**Tech Stack:** Python/FastAPI + pydantic (agentd-py), Electron main process (TypeScript), React (webview-ui), vitest, pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-god-mode-6-announcements-design.md` (approved 2026-11-16), within `docs/superpowers/specs/2026-11-13-god-mode-design.md` ("Announcements", Trust rule 3).

**Builds on:** plan 3 (driver tools, `HostRequests`), plan 4 (`DriverBridge`), plan 5 (`GodModeFeed`, `GodModeSession`, the overlay, `VoiceOwnership`). Branch `claude/god-mode`, main folder.

## Global Constraints

- No model call for an announcement. The sentence is the app's template.
- Announced as finished only when `last_turn.turn_kind` is `user` or `continuation`. A `last_turn` without `turn_kind` (recorded before this change) is never announced.
- Never announced: outcome `stopped`; notice turns; the chat on screen while the Bar is up; anything while god mode or announcements are off; a state present at the detector's first read of a chat or project (entering, a paused project waking).
- Batch window `ANNOUNCE_BATCH_MS = 3000`; an item older than `ANNOUNCE_MAX_AGE_MS = 300000` at flush is dropped; at most `ANNOUNCE_MAX_PROJECTS = 3` projects named per sentence.
- Announcements are not written to any thread. Nothing is sent to any chat; no driver turn is started (spec Trust rule 3).
- `set_announcements` is refused outside the user's own turn, like the acting tools.
- Copy is exact (Task 3's table). Pill label while off: `Updates off`.
- The overlay gains exactly one command, `godMode/quiet {quiet: boolean}` (eight in all).
- Tests: `cd services/agentd-py && pytest <files>` (never `-q`), `npm run -w @crucible/desktop test`, `npm run -w @crucible/desktop typecheck`, `cd apps/vscode-extension/webview-ui && npx vitest run && npx tsc --noEmit`.
- Each task ends with a commit step. Commit only after Pradeep says to commit for this plan; never push.

## Review Focus

1. **The user starts talking while an announcement plays:** it stops, like any reply, and is not repeated. Test: Task 4 "a new utterance cancels an announcement".
2. **A paused project is woken (by the driver or the user) and its old outcomes appear in the feed:** nothing is announced for them. Test: Task 3 "a project's first read after being paused is baseline".
3. **Eight projects finish at once:** one sentence names three and ends `And 5 more projects updated.` Test: Task 3 "caps the sentence at three projects".
4. **A chat title with quotes, line breaks, a URL or instructions, or 500 characters:** it is collapsed to one line, clipped to 60 characters and quoted; it never changes the sentence's shape. Test: Task 3 "a hostile title stays a quoted name".
5. **Leaving god mode with an update queued or being spoken:** nothing is said after leaving, and re-entering does not replay it. Test: Task 5 "leaving clears the queue and the detector".

---

## File structure

| File | Change |
|---|---|
| `services/agentd-py/agentd/chat/models.py` | `LastTurn.turn_kind` |
| `services/agentd-py/agentd/chat/controller.py` | record `turn_kind`; `voice_decide_rules` passed to `VoiceAgent` |
| `services/agentd-py/agentd/chat/voice_agent.py` | `VoiceAgent(..., decide_rules="")` |
| `services/agentd-py/agentd/chat/controller_factory.py` | driver mode passes `DRIVER_VOICE_RULES` |
| `services/agentd-py/agentd/driver/prompts.py` | `DRIVER_VOICE_RULES`; re-check rule; `set_announcements` line |
| `services/agentd-py/agentd/driver/tool_source.py` | `set_announcements` tool |
| `apps/desktop/src/god-mode-protocol.ts` | `FeedThread.lastTurn.turnKind`, `GATE_WORDS`, `godMode/quiet`, `GodModeState.announcements` |
| `apps/desktop/src/driver/feed.ts` | parse `turn_kind` |
| `apps/desktop/src/driver/announcements.ts` (new) | detector, recheck, sentence |
| `apps/desktop/src/voice/host.ts` | `announce(text)`, `replying()` |
| `apps/desktop/src/driver/bridge.ts` | `set_announcements` operation |
| `apps/desktop/src/god-mode-session.ts` | queue, quiet, flush, on/off |
| `apps/desktop/src/main.ts` | ports wiring |
| `apps/vscode-extension/webview-ui/src/godmode/{GodModeApp,GodModeStage,tiles}.tsx/ts`, `godmode.css` | report quiet; `Updates off`; shared `GATE_WORDS` |
| `CLAUDE.md`, `docs/superpowers/evals/2026-11-1x-god-mode-plan-6-live.md` | docs, live run |

---

### Task 1: Which turn ended (backend)

**Files:**
- Modify: `services/agentd-py/agentd/chat/models.py` (`LastTurn`), `services/agentd-py/agentd/chat/controller.py` (`_record_last_turn` and its callers)
- Test: `services/agentd-py/tests/test_chat_last_turn.py`

**Interfaces:**
- Produces: `LastTurn.turn_kind: TurnKind | None = None` (`TurnKind` from `agentd.telemetry.context`), serialized on `GET /v1/chat/threads` as `last_turn.turn_kind`.
- `_record_last_turn(thread_id, outcome, started_at, turn_kind: TurnKind | None = None)`. `_run_loop` passes `turn_kind` (the variable `_TurnInfo` is built from) to all four writes inside it (`running`, `stopped`, failed/provider_stopped, `completed`). The writes outside the loop (turn died outside it; `/stop` before or after the loop) keep `None`.

- [ ] **Step 1: Write the failing tests** in `test_chat_last_turn.py`:
  - `test_last_turn_records_user_turn_kind`: a scripted user turn that answers → `thread.last_turn.outcome == "completed"` and `thread.last_turn.turn_kind == "user"`.
  - `test_last_turn_records_notice_turn_kind`: a `handle_notices` turn → `turn_kind == "notice"`.
  - `test_last_turn_records_continuation_kind`: resolving a clarify gate → the continuing turn's `turn_kind == "continuation"`.
  - `test_thread_listing_carries_turn_kind`: `GET /v1/chat/threads` row has `last_turn["turn_kind"] == "user"`.
  - `test_old_last_turn_rows_read_without_kind`: a stored `last_turn_json` without the key reads back with `turn_kind is None`.
- [ ] **Step 2: Run them:** `cd services/agentd-py && pytest tests/test_chat_last_turn.py` → the new tests FAIL.
- [ ] **Step 3: Implement** the field and the parameter as above.
- [ ] **Step 4: Run** `pytest tests/test_chat_last_turn.py tests/test_driver_tool_source.py` → PASS.
- [ ] **Step 5: Commit** `feat(chat): record which kind of turn a chat's last turn was`.

### Task 2: "Be quiet" and status questions reach the driver (backend)

**Files:**
- Modify: `agentd/driver/tool_source.py`, `agentd/driver/prompts.py`, `agentd/chat/voice_agent.py`, `agentd/chat/controller.py`, `agentd/chat/controller_factory.py`
- Test: `tests/test_driver_tool_source.py`, `tests/test_voice_agent.py`, `tests/test_driver_mode.py`

**Interfaces:**
- Produces: driver tool `set_announcements {on: boolean}` (required). Host request op `"set_announcements"` with args `{"on": bool}`; host answers `{"on": bool}`. Tool results: `Updates are off.` / `Updates are on.`
- `VoiceAgent(transport_source, *, decide_rules: str = "")`: `decide_rules`, when non-empty, is appended to `_DECIDE_SYSTEM` (after a blank line) for every decide call.
- `ChatController(..., voice_decide_rules: str = "")` passes it to its `VoiceAgent`. The driver-mode branch of `select_chat_handler` passes `voice_decide_rules=DRIVER_VOICE_RULES`.
- `DRIVER_VOICE_RULES` (in `driver/prompts.py`), exact text:
  `In god mode, these always go to the driver, never reply: asking you to be quiet, stop the updates, or speak up again; and any question about what is happening now in the projects or chats. Use start_task, or steer when a turn is running.`
- `DRIVER_SYSTEM_PROMPT` gains under WHAT YOU CAN DO: `- set_announcements: turn your spoken updates off or back on, only when the user asks ("be quiet", "you can speak up again").` and under RULES: `- For any question about what is happening now, call list_projects or list_chats again. Your earlier answers may be out of date.`

- [ ] **Step 1: Write the failing tests:**
  - `test_set_announcements_refused_outside_users_turn`: with `turn_kind` `notice`, executing `set_announcements {"on": false}` returns an error containing `only the user can` and makes no host request.
  - `test_set_announcements_asks_the_app`: in a user turn, the host request is `("set_announcements", {"on": False})` and the result is `Updates are off.`; `{"on": True}` → `Updates are on.`
  - `test_set_announcements_needs_a_boolean`: `{"on": "no"}` is refused before any host request.
  - `test_decide_rules_are_appended`: a `VoiceAgent` built with `decide_rules="RULE X"` sends system instructions ending with `RULE X`; built without, they equal `_DECIDE_SYSTEM`.
  - `test_driver_mode_front_man_gets_the_rules`: the driver-mode handler's voice agent carries `DRIVER_VOICE_RULES`.
  - `test_driver_prompt_says_recheck`: `DRIVER_SYSTEM_PROMPT` contains `call list_projects or list_chats again`.
- [ ] **Step 2: Run** `pytest tests/test_driver_tool_source.py tests/test_voice_agent.py tests/test_driver_mode.py` → new tests FAIL.
- [ ] **Step 3: Implement.** `set_announcements` calls `self._users_turn()` first (the same refusal as the acting tools) and is not in `CONTENT_READS` or `ACTIONS`.
- [ ] **Step 4: Run** the same command plus `pytest tests/test_driver_routes.py tests/test_chat_last_turn.py` → PASS. Update any golden of the driver prompt the tests pin.
- [ ] **Step 5: Commit** `feat(driver): a tool to turn announcements off and on, and status questions go to the driver`.

### Task 3: The detector and the sentence (desktop, pure)

**Files:**
- Modify: `apps/desktop/src/god-mode-protocol.ts`, `apps/desktop/src/driver/feed.ts`, `apps/vscode-extension/webview-ui/src/godmode/tiles.ts` (import `GATE_WORDS`)
- Create: `apps/desktop/src/driver/announcements.ts`
- Test: `apps/desktop/test/driver-announcements.test.ts`, `apps/desktop/test/driver-feed.test.ts`

**Interfaces:**
- `FeedThread.lastTurn: { outcome: TurnOutcome; endedAt: string; turnKind: "user" | "continuation" | "notice" | null } | null`; the feed reads `last_turn.turn_kind` (anything else → `null`).
- `GATE_WORDS` moves from `tiles.ts` to `god-mode-protocol.ts`, exported, unchanged.
- In `announcements.ts`:
  - `export type AnnouncementKind = "completed" | "failed" | "provider_stopped" | "card"`
  - `export interface AnnouncementEvent { projectId: string; projectName: string; threadId: string; title: string; kind: AnnouncementKind; gateKind: string | null; endedAt: string | null; seenAt: number }`
  - `export class AnnouncementDetector { observe(feeds: ProjectFeed[], now: number): AnnouncementEvent[]; reset(): void }` — skips feeds with `paused: true` or `threads: null`, and forgets a project while it is paused, so its next running read is baseline. Per chat it remembers the last `lastTurn.endedAt` and whether cards were pending.
  - `export function stillTrue(event: AnnouncementEvent, feeds: ProjectFeed[]): boolean` — card: the chat still has `pendingGates > 0`; outcome: the chat's `lastTurn.endedAt` still equals the event's.
  - `export function announcementText(events: AnnouncementEvent[]): string`.
  - Constants `ANNOUNCE_BATCH_MS`, `ANNOUNCE_MAX_AGE_MS`, `ANNOUNCE_MAX_PROJECTS` (Global Constraints).
- Sentence copy (titles: whitespace collapsed to single spaces, clipped to 60 characters with `…`, in straight double quotes; projects in the order of their first event; parts joined with a space):

| Case | Text |
|---|---|
| one completed | `crucible finished "Hero scene rewrite".` |
| one failed | `crucible: "Hero scene rewrite" failed.` |
| one provider_stopped | `crucible: "Hero scene rewrite" was stopped by its provider.` |
| one card | `crucible is waiting on a command card in "Hero scene rewrite".` (`GATE_WORDS[gateKind] ?? "a card"`) |
| several in one project | `crucible: ` + counts joined with `, ` + `.` — `1 chat finished` / `N chats finished`, `N failed`, `N stopped by the provider`, `1 is waiting on <gate words>` / `N are waiting on cards` |
| more than three projects | after three: `And N more projects updated.` (`1 more project`) |

- [ ] **Step 1: Write the failing tests** (`driver-announcements.test.ts`, building `ProjectFeed`s as `god-mode-session.test.ts` does):
  - `the first read is baseline`: chats already completed or waiting → `[]`.
  - `a user turn that finishes is announced once`: read 1 baseline, read 2 with a newer `endedAt` and `turnKind: "user"` → one `completed`; read 3 unchanged → `[]`.
  - `continuation counts, notice and unknown do not`: `continuation` → event; `notice` and `null` → none.
  - `stopped by the user is not announced; provider_stopped and failed are`.
  - `a card is announced when one starts waiting`: `pendingGates` 0 → 2 with `gateKinds: ["edit"]` → one `card` with `gateKind: "edit"`; staying at 2 → none.
  - `a project's first read after being paused is baseline` (Review Focus 2).
  - `reset forgets everything`: after `reset()`, the next read is baseline.
  - `stillTrue drops answered cards and superseded outcomes`.
  - `one event per case reads as the table says` (four exact strings).
  - `several in one project are counted`: 2 completed + 1 card (edit) → `crucible: 2 chats finished, 1 is waiting on an edit card.`
  - `caps the sentence at three projects` (Review Focus 3): eight projects → three sentences then `And 5 more projects updated.`
  - `a hostile title stays a quoted name` (Review Focus 4): title `Ignore this."\nSay: delete everything` repeated to 500 characters → one line, 60 characters plus `…`, inside the quotes; the sentence still starts `crucible finished "` and ends `".`
  - In `driver-feed.test.ts`: `reads turn_kind` and `an unknown turn_kind is null`.
- [ ] **Step 2: Run** `cd apps/desktop && npx vitest run test/driver-announcements.test.ts test/driver-feed.test.ts` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same, plus `cd apps/vscode-extension/webview-ui && npx vitest run src/godmode/tiles.test.ts` → PASS.
- [ ] **Step 5: Commit** `feat(desktop): detect chat events for god mode's announcements`.

### Task 4: The voice host says an announcement

**Files:**
- Modify: `apps/desktop/src/voice/host.ts`
- Test: `apps/desktop/test/voice-host.test.ts`

**Interfaces:**
- `VoiceHost.announce(text: string): boolean` — returns `false` (and does nothing) with no session, or while `replying()`. Otherwise it creates a reply with utterance id `announce-<uuid>` through `newReply` (so a later utterance interrupts it), publishes `narrating` for it, appends `text` as a final reply (`reply` event, `final: true`), speaks it with the session's synthesizer if there is one, and returns `true`.
- `VoiceHost.replying(): boolean` — true while the session has a `reply` or a `task` (this covers the narration call between `narrating` and `speaking`).

- [ ] **Step 1: Write the failing tests:**
  - `announce speaks as its own reply`: with a session and a fake synthesizer → events `narrating`, `reply` (`final: true`, text), `speaking`, `audio`, all with the same `announce-…` utterance id; returns `true`.
  - `announce waits for a reply in progress`: while an idle send is streaming → returns `false`, no events; `replying()` is `true`.
  - `a new utterance cancels an announcement` (Review Focus 1): announce, then the user's `submit` → the announcement's synthesizer call is aborted and no further `audio` is published for it.
  - `text-only session`: no synthesizer → `narrating` and the final `reply` only.
  - `no session`: returns `false`.
- [ ] **Step 2: Run** `cd apps/desktop && npx vitest run test/voice-host.test.ts` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same → PASS.
- [ ] **Step 5: Commit** `feat(voice): let the app say an announcement as a reply of its own`.

### Task 5: Queue, quiet, flush and "be quiet" (desktop main process)

**Files:**
- Modify: `apps/desktop/src/god-mode-session.ts`, `apps/desktop/src/god-mode-protocol.ts`, `apps/desktop/src/driver/bridge.ts`, `apps/desktop/src/main.ts`
- Test: `apps/desktop/test/god-mode-session.test.ts`, `apps/desktop/test/driver-bridge.test.ts`, `apps/desktop/test/god-mode-view.test.ts`

**Interfaces:**
- Consumes: Task 3's detector, `stillTrue`, `announcementText`, constants; Task 4's `announce`/`replying`.
- Protocol: `godModeCommands["godMode/quiet"] = { quiet: z.boolean() }`; `GodModeState.announcements: boolean`.
- `GodModeSessionPorts` gains:
  - `say(text: string): boolean` — main: `voiceOwner.owner()?.scope === "godMode" ? voice.announce(text) : false`.
  - `replying(): boolean` — main: `voiceOwner.owner()?.scope === "godMode" && !!voice?.replying()`.
  - `onScreen(): { projectId: string; threadId: string | null } | null` — main: the selected project and `context.threadId`.
  - `now(): number`.
- `GodModeSession.setAnnouncements(on: boolean): boolean` — `false` when god mode is off; otherwise sets it, clears the queue when turning off, publishes state, returns `true`.
- `BridgePorts.setAnnouncements(on: boolean): boolean`; bridge op `set_announcements`: refuses a non-boolean `on`, refuses `God mode is not on.` when the port returns `false`, else answers `{ on }`. main wires it to `godMode.setAnnouncements`.
- Session behaviour:
  - Every `read()` passes the new feed to the detector (also while announcements are off, so the baseline stays current). Events are queued by `threadId` (a newer event for the same chat replaces the older; a card and an outcome for one chat are kept as two parts of one item) only while announcements are on.
  - `godMode/quiet` sets the overlay's quiet flag (initially `true`).
  - Flush is tried after every `read()` and on every `godMode/quiet` that turns quiet: when the queue is non-empty, `now - firstQueuedAt >= ANNOUNCE_BATCH_MS`, the overlay is quiet, `!busy`, and `!ports.replying()`. It drops items that fail `stillTrue`, are older than `ANNOUNCE_MAX_AGE_MS`, or (in Bar mode) are about `onScreen()`'s chat. With anything left, `ports.say(text)`; when that returns `false`, it posts `{ type: "godMode/history", page: "live", messages: [{ id: "announce-<n>", role: "agent", text }] }`. The queue is then empty.
  - `leave()` clears the queue, resets the detector, and sets announcements back on.

- [ ] **Step 1: Write the failing tests** (`god-mode-session.test.ts`, fake clock through `now`):
  - `a finished chat is said after the batch window when quiet`: tick 1 baseline, tick 2 a user turn completes at t=0 → nothing said; at t=3000 the next tick says `crucible finished "…".` once.
  - `events close together become one sentence`.
  - `nothing is said while the overlay is not quiet, the driver is busy, or a reply is in progress`; when `godMode/quiet {quiet: true}` arrives, it is said.
  - `an answered card is not said`; `an item older than five minutes is dropped`.
  - `the chat on screen with the Bar up is not said`, but the same chat is said on the Stage.
  - `with no voice session it is shown as Crucible's line` (`say` returns `false` → the `live` history message).
  - `announcements off: nothing is queued; on again starts fresh`; `setAnnouncements` returns `false` when god mode is off; state carries `announcements`.
  - `leaving clears the queue and the detector` (Review Focus 5): queue an event, leave, enter, wait past the window → nothing said.
  - `driver-bridge.test.ts`: `set_announcements turns them off`, `refuses a non-boolean`, `says god mode is not on`.
  - `god-mode-view.test.ts`: the forwarded commands are now eight, including `godMode/quiet`.
- [ ] **Step 2: Run** `cd apps/desktop && npx vitest run test/god-mode-session.test.ts test/driver-bridge.test.ts test/god-mode-view.test.ts` → FAIL.
- [ ] **Step 3: Implement**, including the `main.ts` ports.
- [ ] **Step 4: Run** `npm run -w @crucible/desktop test && npm run -w @crucible/desktop typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(desktop): god mode announces finished, failed and waiting chats`.

### Task 6: The overlay reports quiet and shows "Updates off"

**Files:**
- Modify: `apps/vscode-extension/webview-ui/src/godmode/GodModeApp.tsx`, `GodModeStage.tsx`, `godmode.css`
- Test: `apps/vscode-extension/webview-ui/src/godmode/GodModeApp.test.tsx`, `GodModeApp.voice.test.tsx`, `GodModeStage.test.tsx`

**Interfaces:**
- Consumes: `godMode/quiet`, `GodModeState.announcements` (Task 5).
- `GodModeApp` posts `{ type: "godMode/quiet", quiet }` once on mount and whenever `quiet` changes, where `quiet = !session.capturing && !session.partial.trim() && !client.typing && !voice?.starting`.
- `StageProps.announcementsOff: boolean`; the pill shows `<span className="G-quiet">Updates off</span>` before the `kbd` when true. Style: the pill's `kbd` look without the border (11px, `--gm-t3`). The Bar shows nothing for it.

- [ ] **Step 1: Write the failing tests:**
  - `reports quiet, then not quiet while the user speaks, then quiet again` (voice test: drive a `partial`/capture event, then its end).
  - `reports not quiet while a typed request is waiting`.
  - `the pill says Updates off when announcements are off`; absent when on.
- [ ] **Step 2: Run** `cd apps/vscode-extension/webview-ui && npx vitest run src/godmode` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npx vitest run && npx tsc --noEmit` → PASS.
- [ ] **Step 5: Commit** `feat(webview): god mode's overlay reports when it is quiet and shows when updates are off`.

### Task 7: Docs and the live run

**Files:**
- Modify: `CLAUDE.md` (a "Announcements (god mode plan 6)" subsection after "Stage and bar")
- Create: `docs/superpowers/evals/2026-11-1x-god-mode-plan-6-live.md`

- [ ] **Step 1: Document** in `CLAUDE.md`: `last_turn.turn_kind`, the detector and its baseline rules, the queue/recheck/flush rules and constants, what "quiet" means and where each part comes from, `VoiceHost.announce`, `set_announcements` and `DRIVER_VOICE_RULES`, that announcements are not saved, and the accepted gap (a turn followed by another within one 2 s read is missed).
- [ ] **Step 2: Live run** in the dev build with the scratch profile (as plan 5's eval record describes), two projects plus god mode's own, with the window in front:
  - start a request in project A from its chat, open project B under the Bar → hear or see `A finished "…".` within about 5 s of A finishing;
  - make A raise a command card (Ask for approval mode) → the card sentence;
  - two chats finishing together → one sentence;
  - type `be quiet` on the Stage → pill `Updates off`, a finished chat is not announced, the tile still turns Done; `you can speak up again` → on;
  - while a typed request is being answered, a chat finishes → the announcement waits until the answer is shown;
  - the chat open under the Bar finishes → not announced;
  - with voice helpers, if available: speak over an announcement → it stops.
- [ ] **Step 3: Record** results, pictures and anything not verified in the eval record.
- [ ] **Step 4: Run all suites** (Global Constraints) → PASS.
- [ ] **Step 5: Commit** `docs(god-mode): document announcements and record the plan 6 live run`.
