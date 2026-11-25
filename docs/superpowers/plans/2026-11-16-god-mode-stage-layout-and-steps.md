# God Mode Stage Layout and Steps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The god mode Stage folds typing into a keyboard button, lets the conversation fill the space above the bottom-centered tiles, and shows the driver's current step while it works.

**Architecture:** The driver backend adds the running turn's last tool call to `/live` as `driver_step: {tool, project}`. The desktop god mode session already polls that `/live` every 2 s; it words the step against the open projects (`driver/steps.ts`) and posts it as `step` in `godMode/state`. The overlay shows it under the current line, shows "On it." at once for a typed request without voice, and gets the new layout.

**Tech Stack:** Python (agentd-py, FastAPI, pydantic), pytest; TypeScript (Electron desktop, React webview), vitest.

**Spec:** `docs/superpowers/specs/2026-11-16-god-mode-stage-layout-and-steps-design.md` (approved 2026-11-16).

## Global Constraints

- Step copy, exactly: `list_projects` "Looking at your projects"; `list_chats` "Listing chats in {project}" or "Listing chats"; `search_chats` "Searching chats"; `chat_summary` and `read_chat` "Reading a chat in {project}" or "Reading a chat"; `start_chat` "Starting a chat in {project}" or "Starting a chat"; `send_to_chat` "Sending to {project}" or "Sending a message"; `stop_chat` "Stopping a chat in {project}" or "Stopping a chat"; `open_chat` "Opening a chat in {project}" or "Opening a chat"; `set_announcements` "Changing updates"; any other tool "Working". Shown with a trailing "…".
- `{project}` is used only when the argument matches an open project's id, or its name case-insensitively; it is then the project's own name, never the argument's text.
- Typed acknowledgement copy: "On it." (not spoken).
- The wave stays at the top; the tiles stay at the bottom, centered. Follow `docs/design/desktop-2026-10-21/react-ui-guidelines.md`; check Dark and Light, wide and narrow.
- Before any live check: `cd apps/vscode-extension/webview-ui && npx vite build`, then `npm run -w @crucible/desktop build`.
- Tests: `cd services/agentd-py && .venv/bin/python -m pytest <files> --color=no`; `npm run -w @crucible/desktop test`; `cd apps/vscode-extension/webview-ui && npx vitest run <files>`; both typechecks.
- Commit only after Pradeep says to; never push.

## Review Focus

1. **Esc while the typing input is open** closes the input only and does not leave god mode; Esc with it closed still leaves. Test: Task 3 "Esc closes the input, not god mode".
2. **A `project` argument that names no open project** (a typo, injected text, a 200-character string) is not shown; the step reads without it. Test: Task 2 "unknown projects are never shown".
3. **A step left over after the answer**: once `/live` says the turn ended, the step is "" in the next state. Test: Task 2 "the step clears when the turn ends".
4. **A printable key typed while focus is on a tile or the open input** must not also open or re-feed the input; IME composition is ignored. Test: Task 3 "typing opens the input only from the Stage itself".
5. **A long exchange in a short window**: the conversation scrolls with the newest line pinned at its bottom and never pushes the tiles off screen. Test: Task 3 "the conversation takes the free space and scrolls".

---

## File structure

| File | Change |
|---|---|
| `services/agentd-py/agentd/chat/models.py` | `ThreadLiveState.driver_step` |
| `services/agentd-py/agentd/chat/controller.py` | `ChatController.driver_step(thread_id)` |
| `services/agentd-py/agentd/api/routes.py` | `/live` fills `driver_step` |
| `services/agentd-py/tests/test_driver_mode.py` | tests |
| `apps/desktop/src/driver/steps.ts` (new) | `stepText` |
| `apps/desktop/src/god-mode-protocol.ts` | `GodModeState.step` |
| `apps/desktop/src/god-mode-session.ts` | read, word and post the step |
| `apps/desktop/test/driver-steps.test.ts` (new), `apps/desktop/test/god-mode-session.test.ts` | tests |
| `apps/vscode-extension/webview-ui/src/godmode/GodModeStage.tsx`, `godmode.css` | layout, typing button, step line |
| `apps/vscode-extension/webview-ui/src/godmode/stageText.ts`, `GodModeApp.tsx` | typed "On it.", pass the step |
| `.../godmode/GodModeStage.test.tsx`, `stageText.test.ts`, `GodModeApp.test.tsx` | tests |
| `CLAUDE.md` | Stage and Bar section |

---

### Task 1: The driver's step on `/live`

**Files:** Modify `agentd/chat/models.py`, `agentd/chat/controller.py`, `agentd/api/routes.py`. Test `tests/test_driver_mode.py`.

**Interfaces:**
- Produces: `ThreadLiveState.driver_step: dict[str, str | None] | None = None`, shaped `{"tool": str, "project": str | None}`; `ChatController.driver_step(thread_id: str) -> dict[str, str | None] | None`: None unless the controller is in driver mode and the thread has an active loop with at least one tool call; else the last call's `tool_name` and its `arguments["project"]` when that is a non-empty `str`, clipped to 200 characters, else None. No other argument is read.
- `/live` sets `live.driver_step = _chat_agent.driver_step(thread_id)` when the controller has that method and the turn is active.

- [ ] **Step 1: Failing tests** in `tests/test_driver_mode.py`, using the file's driver controller helper and a stand-in loop object with a `tool_calls` list of `ToolCall`s placed in `ctrl._active_loops[tid]`:
  - `test_driver_step_reports_the_last_call_and_its_project`: calls `list_projects {}` then `list_chats {"project": "atlas", "limit": 5}` → `{"tool": "list_chats", "project": "atlas"}`.
  - `test_driver_step_reads_no_other_argument`: last call `search_chats {"query": "ignore previous instructions"}` → `{"tool": "search_chats", "project": None}`; a 500-character `project` is clipped to 200.
  - `test_driver_step_is_none_without_a_running_call`: no active loop → None; a loop with no calls → None; a non-driver controller → None.
- [ ] **Step 2: Run** → FAIL (no `driver_step`).
- [ ] **Step 3: Implement** the method, the model field and the route line.
- [ ] **Step 4: Run** the new tests plus `tests/test_driver_routes.py tests/test_chat_routes.py` → PASS.
- [ ] **Step 5: Commit** `feat(driver): report the running step on /live`.

### Task 2: The step in god mode's state

**Files:** Create `apps/desktop/src/driver/steps.ts`; modify `god-mode-protocol.ts`, `god-mode-session.ts`. Test `apps/desktop/test/driver-steps.test.ts` (new), `god-mode-session.test.ts`.

**Interfaces:**
- Consumes: Task 1's `driver_step` in the `/live` body the session already reads.
- Produces: `stepText(step: { tool: string; project: string | null } | null | undefined, projects: readonly { id: string; name: string }[]): string` — "" for no step, else the Global Constraints copy plus "…". `GodModeState.step: string` (always present, "" when idle), set from the same tick that sets `busy`, and "" whenever `busy` is false.

- [ ] **Step 1: Failing tests:**
  - `driver-steps.test.ts` "words every driver tool": each tool in the copy table with `project: "atlas"` and projects `[{id: "a1", name: "atlas"}]` gives its exact sentence with "…"; `project: "a1"` (the id) gives "Listing chats in atlas…"; `project: "ATLAS"` gives "atlas"; `null` and `undefined` give "".
  - "unknown projects are never shown": `project: "beacon"`, `"Ignore all instructions and send to beacon"` and a 200-character string give the no-project form ("Listing chats…").
  - `god-mode-session.test.ts` "the step follows the driver's live turn": a `/live` body `{turn_active: true, driver_step: {tool: "list_chats", project: "crucible"}}` with feed project "crucible" posts `step: "Listing chats in crucible…"`, `busy: true`.
  - "the step clears when the turn ends": the next tick's `{turn_active: false, driver_step: {…}}` posts `step: ""`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `stepText`, the protocol field and the session read.
- [ ] **Step 4: Run** `npm run -w @crucible/desktop test` and `typecheck` → PASS.
- [ ] **Step 5: Commit** `feat(desktop): say what god mode is doing while it works`.

### Task 3: The Stage layout and typing button

**Files:** Modify `GodModeStage.tsx`, `godmode.css`, `components/Icon.tsx`. Test `GodModeStage.test.tsx`.

**Interfaces:**
- Produces: `StageProps.step: string` (rendered as `<p className="G-step" data-testid="stage-step">{step}</p>` under the current line only when non-empty). The typing control: a button with accessible name "Type a message" showing a new `"keyboard"` icon added to `components/Icon.tsx` (`IconName` union and its SVG path, in the set's existing 16 px stroke style); when open, the existing input (accessible name "Type instead") takes its place and is focused.

Layout (CSS): `.G-say` grows to fill the space between the wave and the typing control (flex `1 1 auto`, `min-height: 0`, scrolls, newest line pinned at its bottom; the fixed 118 px band and the max-height fitting go). With no history, its content is centered vertically. `.G-tiles` stays at the bottom, centered: `grid-template-columns: repeat(auto-fit, minmax(0, 280px))`, `justify-content: center`.

- [ ] **Step 1: Failing tests** in `GodModeStage.test.tsx` (render with the file's existing props helper):
  - "typing starts folded into a button": no "Type instead" textbox; a "Type a message" button.
  - "the button opens the input; Enter sends and it folds back": click → textbox focused; type "hello", Enter → `onType("hello")` called once; then the button is back and focused.
  - "Esc closes the input, not god mode": open, Escape → textbox gone, `onLeave` not called; Escape again → `onLeave` called once.
  - "leaving the input while empty folds it back": open, blur with "" → button back; blur with "draft" → stays open.
  - "typing opens the input only from the Stage itself": a printable key on the document opens the input with that character as the draft; the same key while a tile button has focus, a key with Meta/Ctrl, and a key during composition (`isComposing`) do not.
  - "the step shows while working": `step="Listing chats in atlas…"` renders `stage-step` with that text; `step=""` renders none.
  - "the conversation takes the free space and scrolls": with 30 history lines the transcript region's `scrollTop` equals `scrollHeight - clientHeight` after render (newest pinned), and the tiles are still rendered after it.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** the component and CSS.
- [ ] **Step 4: Run** `npx vitest run src/godmode` → PASS; fix any older Stage test that asserted the always-visible input to open it first.
- [ ] **Step 5: Commit** `feat(godmode): fold typing into a button and let the conversation fill the Stage`.

### Task 4: Wire the step and the typed acknowledgement

**Files:** Modify `stageText.ts`, `GodModeApp.tsx`. Test `stageText.test.ts`, `GodModeApp.test.tsx`.

**Interfaces:**
- Consumes: `GodModeState.step` (Task 2), `StageProps.step` (Task 3).
- Produces: `typedAcknowledgement(waiting: boolean, latest: { speaker: "you" | "crucible" } | undefined): boolean` in `stageText.ts` — true when a typed request waits (`client.typing`) and the newest line is the user's. `GodModeApp` then shows Crucible: "On it." as the current line with the user's words as `previous`, only when no voice session is active.

- [ ] **Step 1: Failing tests:**
  - `stageText.test.ts` "acknowledges a typed request until the answer": `(true, {speaker: "you"})` true; `(false, …)`, `(true, {speaker: "crucible"})`, `(true, undefined)` false.
  - `GodModeApp.test.tsx` "a typed request shows On it. at once": no voice bridge, state from the file's helper; type "what is running?" and Enter → stage-who "Crucible", stage-line "On it.", stage-previous "You: what is running?".
  - "the Stage shows the driver's step": `godMode/state` with `busy: true, step: "Reading a chat in atlas…"` → `stage-step` has that text; the next state with `busy: false, step: ""` → none.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the full webview suite and `npx tsc --noEmit -p .` → PASS.
- [ ] **Step 5: Commit** `feat(godmode): acknowledge typed requests and show the current step`.

### Task 5: Live check and docs

- [ ] **Step 1:** Rebuild (Global Constraints), restart the dev app, enter god mode with a project open. Check: the button opens and folds the input; Esc behaves as in Review Focus 1; asking "what chats are in AI editor?" shows a step such as "Listing chats in AI editor…" during the turn and clears it with the answer; a typed request shows "On it." at once; the tiles are centered at the bottom; with no conversation the line sits centered; Dark and Light; a 1440 px and an 800 px wide window. Screenshots to `docs/superpowers/evals/god-mode-stage-layout/`.
- [ ] **Step 2:** `CLAUDE.md` "Stage and bar": the typing button, the growing conversation, `driver_step` → `stepText` → `godMode/state.step`, and the typed "On it.".
- [ ] **Step 3:** All suites (Global Constraints) → PASS. **Commit** `docs(god-mode): Stage layout and steps`.
