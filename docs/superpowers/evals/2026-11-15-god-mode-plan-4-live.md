# God mode plan 4: live run (2026-11-15)

First run of the desktop bridge (plan 4, commit `ed94000c`) in the real app.

## Setup

- Dev build of the desktop app from this worktree, scratch profile, `CRUCIBLE_DESKTOP_GOD_MODE=1`,
  backend from `services/agentd-py` via `PYTHONPATH`, the installed runtime via `CRUCIBLE_DEV_RUNTIME`.
- Projects: `alpha` (one `util.py` with `add`), `beta` (a README), and God mode.
- Provider for all three: ChatGPT plan, `gpt-6.1-sol`.
- Driven through the app's own UI over the Chrome DevTools Protocol: typing into the composer,
  clicking sidebar rows and cards. Results read from God mode's turn traces and each backend's
  chat database.
- By the time the checks ran, the idle timer had paused alpha and beta.

## Results

| Check | Result |
|---|---|
| God mode backend starts in driver mode | Pass (`/v1/config` `driver_mode: true`) |
| App polls the driver | Pass (`/v1/driver/requests/take` every 25 s) |
| Status across projects | **Fail** (bug 1): paused projects were left out, answer was "no chats" |
| Status of a named paused project | Pass: woke alpha, listed its chat; pool shows alpha Ready |
| Start a chat in a woken project | **Fail** (bug 2): woken project is untrusted, so start was refused. Passed after trusting alpha again by hand |
| Stored message is the user's words (spec rule 2) | Pass: verbatim utterance with `metadata.driver: true` |
| Status with a waiting card | Pass: "waiting for you to approve an edit card" |
| Open chat ("take me there") | Pass: switched project and chat; card visible |
| Send to an idle chat | Pass (`/message` 200) |
| Correct a running turn | Pass (`/message` 409 `turn_active`, then `/conversation` 200) |
| Stop a running turn | Pass: turn ended, pending edit card cleared, file unchanged |
| Search chats | Pass |
| Chat summary | Pass |
| Read chat page | **Fail** (bug 3): 422 reported as "alpha did not answer" |
| Order across projects | Pass: newest first, interleaved across alpha and beta |
| Files panel for God mode | Works; shows only God mode's internal `.crucible` folder |
| Terminal panel for God mode | Not run (opens a native confirmation dialog) |
| Announcements | Not expected (later plan) |

## Bugs

1. **A paused project God mode never listed is invisible to an all-projects status question.**
   `DriverBridge.listChats` without a project shows a paused project's in-memory `lastListing`
   and starts nothing. The listing exists only if God mode listed that project while it ran, so
   any project paused before God mode first looked at it contributes no rows, and the tool says
   "No chats in the open projects." The model repeated it as fact. Broader than the deferred minor
   "after an app restart a paused project lists no chats": it also happens within one app run.

2. **Every idle pause drops a project's trust, so a woken project cannot be driven.** Trust is
   held in the backend process (`ProjectOwner.trusted`, reset in `initialize`), and the desktop
   host clears `projectTrusted` on pause and never re-applies it. `main` has the same behavior,
   so this predates God mode. Under spec Trust rule 6, an untrusted project is read-only, which
   conflicts with the Success criterion "a paused project is woken and driven without the user
   doing anything."

3. **`read_chat` limit is not clamped.** The backend's `/chat/threads/{id}/page` accepts
   `limit` 1–20; the bridge clamps `list_chats` and `search_chats` but passes `read_chat`'s limit
   through. The model asked for 30, got 422, and the bridge answered "alpha did not answer."

## Minor findings

- After waking alpha, God mode said "Alpha is paused": `list_projects` ran before the wake.
- New chat titles are cut at 50 characters mid-word ("…existing add f").
- Tool output names projects by their 64-character id (start_chat: "Started … in e405170b…").
- God mode's composer shows the approval-mode chip and the Plan toggle, and the footer reads
  "Owner · Untrusted", none of which apply to the driver.
- God mode's sidebar row briefly read "Working · review" after switching back from alpha; no
  turn ran.
- Desktop Settings has no in-page way back to the chat; only File › Back to Chat (no shortcut).
  Not God mode specific.
- A user message whose turn failed before the model answered stays in the controller history,
  so the next turn's history starts with the same message twice.

## Fixes and re-check

All three bugs fixed in this branch, then re-checked in a fresh app run (rebuilt main
process, restarted backends; alpha trusted, beta opened, both left to the idle timer).
The ChatGPT account hit its plan usage limit before the re-check, so God mode ran on local
Ollama `glm-4.7-flash:latest` for it.

1. **Unchecked paused projects are named.** `list_chats` across projects returns
   `unchecked: [{project, project_name}]` for paused projects with no listing; the driver tool
   puts "Not checked, paused since before I last looked: beta, alpha. Call list_chats with that
   project to look inside; that starts it." ahead of the rows and never says "No chats" while
   any project went unchecked. Re-check: the tool output named both. The model still answered
   from what earlier turns of the same conversation had seen (see below).
2. **Trust given in this app run survives a restart.** The project host remembers the user's
   trust decision (set by the Trust control, cleared when withdrawn) and, when it reads the
   session of a restarted backend it owns that came back untrusted, applies it once per backend
   generation and calls `approvalTrustGranted`. Not saved: a new app run starts untrusted as
   before. Re-check: starting a chat in paused alpha woke it, the host re-applied trust
   (`PUT /v1/project/trust` 200) and the start succeeded with no manual step.
3. **`read_chat` is clamped to 1..20** (default 10) in the bridge, and the tool description
   says "at most 20 messages". Re-check: the model asked for 30; the request went out as
   `limit=20` and returned 200.

Tests: desktop 461 passed (one unnamed failure in one of six runs, not reproduced);
backend driver/chat-history/prompt tests 424 passed; full backend suite 5448 passed, with 34
failures and errors all from `opentelemetry`/`openinference` missing in the dev venv.

## Found during the re-check

- **Stale knowledge stated as current.** With both projects unchecked, the model answered
  "Alpha's subtract chat is stopped, … Beta empty and idle" from earlier turns in the same
  conversation. The driver prompt could say that a chat not checked this turn has unknown state.
- glm called `start_chat` twice with the same reading in one turn; the loop's duplicate guard
  refused the second, so one chat was created. A model that varied the reading slightly would
  have created two.
- Alpha's driven turn ended "provider stopped": alpha shares the ChatGPT account that hit
  its usage limit. Expected.
- From Settings, `history.back()` returns to the chat view (the in-page way back is still
  missing).
