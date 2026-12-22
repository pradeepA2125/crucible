# God Mode Hands, Part 2a: Drive with Approval Cards — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** God mode can carry out a request in the user's Mac apps (open, press, type, scroll), and nothing is sent, deleted, bought or shared until the user clicks an approval card beside the button.

**Architecture:** The phase 1 path stays: driver tool → `ScreenTasks` → `ScreenOperator` → screen lane → desktop app → `crucible-screen`. The helper gains actions and a guard that checks every one of them. The operator gains a `drive` mode, a code-only effect classifier and an approval gate. The desktop app gains two small floating windows, the strip and the card.

**Tech Stack:** Swift 5.10 (Accessibility API, CGEvent, AppKit), Electron + TypeScript + Zod, React (webview-ui), Python 3 (FastAPI, asyncio, Pydantic).

**Spec:** `docs/superpowers/specs/2026-12-21-god-mode-eyes-and-hands-design.md` (with the 22 December changes). **Mockup:** `.superpowers/brainstorm/god-mode-hands/content/god-mode-hands.html`, approved layout: card beside the button.

## The two parts of phase 2

| Part | Contents |
|---|---|
| **2a, this plan** | Drive mode, the guard, taking over, the strip, approval cards by click, "Change…" by typing |
| **2b, next plan** | Approve by voice with its disclaimer and countdown; "Change…" by voice; Background; Dry run; the default mode in Settings; instant simple commands ("open Slack"); the user's own additions to the off-limits list; push-to-talk |

2a is usable alone. 2b's voice approval calls the same decision function a click does (Task 6), so nothing here is redone.

## Decisions this plan makes

1. **The strip is a Crucible window, not drawn by the Swift helper** (the design said the helper). It then uses the app's React components and themes, as the mockup does. Esc twice and pausing stay in the helper, so they work even if the desktop app hangs.
2. **The card's facts come from code, never from the model:** app, window title, the button's label, and the text of every filled field read back from the app. The model can't misdescribe what you approve.
3. **Return counts as sending** in any text field except a search field. This also asks before submitting a web address. It is the safe choice without lists of apps.
4. **A button with no label asks first.** The label rules can't judge it.
5. **The label rules are English.** In an app in another language, only the model's own declaration raises a step. Must be solved before friends with non-English apps get it.
6. **No separate "ask the user" step** (the design had one). To ask, it finishes with the question, and the user's answer starts a new task.
7. **No clipboard keys** (⌘C, ⌘X, ⌘V): a paste could send something the user never saw.
8. **An accepted risk:** the goal is written by god mode's model, which may have read untrusted text earlier in the conversation. The user's own words go along and outrank it, and nothing outward happens without a card. Ordinary writes, such as typing a draft, don't ask.

## Global Constraints

- **Branch:** `claude/god-mode`, in the main folder. No merge until all phases are done. Never push. Never stash. Stage by path.
- **Approval:** `outward` and `destructive` steps always wait for a click on a card. No setting, model output or spoken word skips it in 2a.
- **Effects:** `read` < `write` < `outward` < `destructive`. The classifier raises the model's declared effect and never lowers it.
- **The agent can never act on Crucible's own windows.** Checked by process tree in the helper, by the phase 1 rule.
- **Off limits for acting,** on top of phase 1's list: Terminal, iTerm, Warp, Ghostty, kitty, Alacritty, WezTerm, VS Code (and Insiders), Cursor, Windsurf, Zed, Sublime Text, Xcode, every `com.jetbrains.*` app, Script Editor, Automator, System Settings. Reading them stays allowed. Verify each bundle id from a source that can be cited; leave out any that can't be.
- **Secure fields** are never typed into, and nothing acts while macOS secure input is on.
- **Typed text** never contains a tab or other control character. A line break is sent as ⇧Return, and only in an `AXTextArea`; elsewhere the action is refused.
- **Esc twice within 1 second** stops the task. So do Stop on the strip, "stop" by voice or typing, and leaving god mode.
- **User input pauses** while driving: any key, click, scroll, or a mouse movement of 12 points or more within 0.5 s that the helper did not post. Clicks on Crucible's windows don't count. Nothing pauses while a card waits, or in the first second after starting or continuing.
- **Screen text is untrusted:** framed as in phase 1, never in logs or traces, never able to change the goal.
- **UI:** `docs/design/desktop-2026-10-21/react-ui-guidelines.md`, existing tokens and shared buttons, Dark, Light and high contrast.
- **Copy, verbatim from the mockup:** "Crucible is driving", "Waiting for you", "Paused", "Send this message?", "Don't send", "Change…", "Only a click sends it. You can still say "stop", or say what to change." In 2a the last part reads "…say "stop", or use Change…".

## Review Focus

1. **Return in a chat box sends.** A model that types a message ending in a line break, or presses Return, must not send it. Tests: Task 1 "a line break outside a text area is refused"; Task 4 "Return in a text field is outward".
2. **The window changes under the agent.** A notification, a new window or the user switching apps between the look and the click must not redirect a click. Tests: Task 1 "a different front window refuses the action"; Task 5 "after a changed window it looks again".
3. **The content changes after approval.** Nothing is sent; a new card shows the new text. Test: Task 5 "changed content after approval asks again".
4. **An accidental click on a card that just appeared** where the user was already clicking. Buttons ignore clicks for the first 600 ms. Test: Task 7.
5. **The user's own draft in the box.** Replacing text the agent didn't type is `destructive` and asks. Test: Task 4 "replacing the user's draft is destructive".

---

### Task 1: The rules for acting (Swift, no system calls)

**Files:**
- Create: `apps/desktop/screen-native/Sources/ScreenCore/Actions.swift`, `Sources/ScreenCore/ActionGuard.swift`, `Sources/ScreenCore/Takeover.swift`
- Modify: `Sources/ScreenCore/Protocol.swift`, `Refusals.swift`, `Elements.swift`
- Test: `Tests/ScreenCoreTests/ActionsTests.swift`, `ActionGuardTests.swift`, `TakeoverTests.swift`, `ProtocolTests.swift`

**Interfaces:**
- `ElementRecord` gains `selected: Bool` (read only for `AXRow`, `AXCell`, `AXOutlineRow` and `AXStaticText` parents that support it; false otherwise). `observation` gains `focused: String?` (an element id) and `observation: Int`, a number that rises with every look.
- `enum ScreenAction: Equatable { case press(element: String), type(element: String, text: String, replace: Bool), key(KeyChord), scroll(element: String, direction: ScrollDirection), open(app: String) }`
- `struct KeyChord: Equatable { static func parse(_ text: String) -> KeyChord? }`. Allowed: `return`, `escape`, `tab`, `space`, arrows, `pageup`, `pagedown`, `home`, `end`, `delete`; with `cmd`, and optionally `shift`: `a f k l n r t z`, `return`, `delete`, `d`. Anything else is nil.
- `func textRefusal(_ text: String, role: String, secure: Bool) -> String?`
- `struct ActionTarget { pid: Int32, windowTitle: String?, windowFrame: Rect, observation: Int }` and `func actionRefusal(_ action: ScreenAction, target: ActionTarget?, latestObservation: Int, front: ScreenWindow?, isSecureInputOn: Bool, isHalted: Bool, refusals: RefusalList, bundleId: String?) -> ActionRefusal?`
- `struct ActionRefusal: Equatable { let reason: Reason; let sentence: String; enum Reason: String { case paused, windowChanged = "window_changed", secureInput = "secure_input", refused, gone, notPossible = "not_possible" } }`
- `RefusalList.actingReason(bundleId:pid:ownerName:) -> String?`: the phase 1 reason, else the acting list.
- `struct TakeoverDetector { mutating func began(at: TimeInterval); mutating func rested(); mutating func note(_ input: UserInput, at: TimeInterval) -> TakeoverEvent? }` with `enum TakeoverEvent: String { case userInput = "user_input", stop = "esc_twice" }`.
- Protocol: `{"type":"act","id","observation":7,"action":"press|type|key|scroll|open",…}` → `{"type":"acted","id","ok":true}` or `{"type":"acted","id","ok":false,"reason":"window_changed","sentence":"…"}`; `{"type":"drive","id","on":true}`; `{"type":"resume","id"}`; `{"type":"halt","id"}`; unasked: `{"type":"event","event":"user_input|esc_twice|secure_input|secure_input_ended"}`.

- [ ] **Step 1: Write the failing tests**

```swift
func testLineBreakOutsideATextAreaIsRefused() {
  XCTAssertNotNil(textRefusal("hi\n", role: "AXTextField", secure: false))
  XCTAssertNil(textRefusal("hi\nthere", role: "AXTextArea", secure: false))
}
func testControlCharactersAndSecureFieldsAreRefused() {
  XCTAssertNotNil(textRefusal("a\tb", role: "AXTextArea", secure: false))
  XCTAssertNotNil(textRefusal("a", role: "AXTextField", secure: true))
}
func testClipboardAndSystemChordsAreUnknown() {
  for chord in ["cmd+v", "cmd+c", "cmd+x", "cmd+space", "cmd+tab", "cmd+q", "cmd+alt+escape"] { XCTAssertNil(KeyChord.parse(chord)) }
  XCTAssertNotNil(KeyChord.parse("cmd+shift+d"))
}
func testADifferentFrontWindowRefuses()      // reason .windowChanged for another pid, title or frame origin
func testAnOldObservationRefuses()           // observation 6 when the latest is 7 → .windowChanged
func testHaltedRefusesEverything()           // .paused, also for open
func testSecureInputRefusesEverything()      // .secureInput
func testTerminalIsReadableButNotActedOn()   // reason(...) nil, actingReason(...) not nil; com.jetbrains.pycharm too
func testOpeningARefusedAppIsRefused()       // open(app:) resolving to com.apple.Terminal → .refused
func testMouseJitterIsNotTakeover()          // 11 pt in 0.5 s → nil; 12 pt → .userInput
func testNothingInTheFirstSecondOrAtRest()   // note at +0.9 s → nil; after rested() → nil
func testEscTwiceStopsEvenAtRest()           // 0.9 s apart → .stop; 1.1 s apart → not .stop
```

- [ ] **Step 2: Run them.** `cd apps/desktop/screen-native && swift test`. Expected: FAIL, names not defined.
- [ ] **Step 3: Implement.** Order in `actionRefusal`: halted, secure input, refusal list, then the target. `open` skips only the target check.
- [ ] **Step 4: Run them.** Expected: all PASS, including the 60 from phase 1.
- [ ] **Step 5: Commit** `feat(screen): rules for acting in other apps`

### Task 2: Acting, and noticing the user (Swift, system calls)

**Files:**
- Create: `Sources/crucible-screen/Actor.swift`, `Sources/crucible-screen/InputMonitor.swift`
- Modify: `Sources/crucible-screen/main.swift`, `AXBridge.swift` (keep the last look's `AXUIElement`s by id), `Overlay.swift` (cursor marker; a highlight that stays until cleared), `README.md`

**Interfaces:**
- Consumes Task 1. Produces the protocol lines above, `{"type":"point",…,"hold":true}` (no 8 s limit), and `{"type":"marker","id","rect":…}`.

- [ ] **Step 1: Prove the monitor first (30 minutes at most).** Post a key and a mouse event tagged through `CGEventSource.userData` and confirm `NSEvent.addGlobalMonitorForEvents` delivers both and that `event.cgEvent` carries the tag, with only the Accessibility permission. If keys don't arrive, use a listen-only `CGEvent.tapCreate` and report which permission it needs before going on: a new permission is a question for Pradeep.
- [ ] **Step 2: Implement acting**
  - **Looking and acting move to one serial worker queue;** the main thread keeps the monitor, the overlay and stdin's `halt`. Today both run on the main thread, so Esc would go unseen while it types or looks. The halt flag is lock-protected and `halt` is handled at once, ahead of queued requests.
  - Re-read the element's role and label before acting; a mismatch or an invalid element is `gone`.
  - `press`: `AXPress` when the element lists it, else a mouse click at the centre of its frame, after the phase 1 `pointRefusal` check at that spot.
  - `type`: focus the element, confirm the app's focused element is it, then send the text as Unicode key events in chunks of at most 20 UTF-16 units, checking `isHalted` between chunks. `replace` selects the field's own text first.
  - `scroll`: a wheel event over the element. `open`: `NSWorkspace` by bundle id, resolved from a running app or `/Applications`, `/System/Applications` and `~/Applications`.
  - Every posted event carries the tag. The marker moves to the element before each press or type.
- [ ] **Step 3: Implement the monitor.** It runs only between `drive on` and `drive off`; Esc is watched for as long as a task runs. On a takeover it halts in the helper first, then writes the event line. `resume` clears the halt. Secure input is checked every 0.5 s while a task runs.
- [ ] **Step 4: Check by hand** with a throwaway test app (as in phase 1's live check: a small Electron window and TextEdit with a scratch file): press, type with and without a line break, scroll, open, move the mouse during typing, Esc twice in the middle of 500 typed characters, Esc twice, focus a password field. Write the outcomes in the task report. Don't touch the user's own apps.
- [ ] **Step 5:** `swift test` and `bash build.sh <scratch dir>` pass. **Commit** `feat(screen): press, type, scroll and open, with takeover`

### Task 3: The desktop side of acting

**Files:**
- Modify: `apps/desktop/src/screen/helper.ts` (`onEvent`), `src/screen/ops.ts`, `src/host.ts`, `src/driver/wiring.ts`
- Create: `apps/desktop/src/screen/control.ts`
- Test: `apps/desktop/test/screen-helper.test.ts`, `screen-ops.test.ts`, `screen-control.test.ts`

**Interfaces:**
- `ScreenHelper` constructor gains `onEvent?(event: "user_input" | "esc_twice" | "secure_input" | "secure_input_ended" | "stopped"): void`; `"stopped"` is reported when the helper dies.
- Lane operations, arguments strict: `screen.act {observation, action, element?, text?, replace?, key?, direction?, app?}`, `screen.drive {on}`, `screen.resume {}`, `screen.marker {rect}`, `screen.point` gains `hold?`. `screen.act` answers `{ok: true, result: {ok, reason?, sentence?}}`: a refusal by the guard is a result, not a failed request, so the operator can tell "paused" from "broken".
- `screen.status {state: "driving"|"waiting"|"paused"|"idle", title, detail}`, `screen.card {card}` and `screen.card_clear {}` go to `ScreenControl`, not to the helper.
- `class ScreenControl { constructor(ports: { post(path: "/v1/driver/screen/pause" | "/v1/driver/screen/resume" | "/v1/driver/screen/stop" | "/v1/driver/screen/decision", body): Promise<BackendReply>; helper(): ScreenHelper | null; surface: ScreenSurface; log(text): void }); handle(op, args): Promise<Answer>; onHelperEvent(event): void; stop(): Promise<void>; resume(): Promise<void>; decide(cardId, decision, text?): Promise<void> }`
- `interface ScreenSurface { status(view: StripView): void; card(view: CardView | null): void }`, implemented in Task 7.

- [ ] **Step 1: Write the failing tests**
  - "a guard refusal is a result, not an error"
  - "esc twice halts the helper before telling the backend" (order of calls)
  - "stop still halts the helper when the backend can't be reached"
  - "user input pauses, and Continue resumes the helper, then the backend" (the other way round, its first action would be refused)
  - "a pause for a password field ends by itself; a pause for user input doesn't"
  - "a dead helper stops the task and clears the strip and card"
  - "a decision for a card that is no longer shown is not posted"
  - "unknown keys in screen.act are refused"
- [ ] **Step 2: Run them.** `npm run -w @crucible/desktop test`. Expected: FAIL.
- [ ] **Step 3: Implement**, with no Electron import in `src/screen/`.
- [ ] **Step 4: Run tests and typecheck.** Expected: PASS. **Commit** `feat(desktop): carry out screen actions and stop on takeover`

### Task 4: What a step does, and what the card says (Python, pure)

**Files:**
- Create: `services/agentd-py/agentd/screen/effects.py`, `services/agentd-py/agentd/screen/cards.py`
- Test: `services/agentd-py/tests/test_screen_effects.py`, `test_screen_cards.py`

**Interfaces:**
- `Effect = Literal["read", "write", "outward", "destructive"]`
- `def classify(step: Mapping[str, object], observation: Observation, typed: Mapping[str, str]) -> Effect`; `typed` maps an element's `role|label` to the text the operator put there.
- `CardKind = Literal["send", "delete", "buy", "share", "other"]`
- `@dataclass(frozen=True) class ApprovalCard: id: str; kind: CardKind; title: str; approve: str; reject: str; app: str; facts: tuple[tuple[str, str], ...]; content: tuple[str, ...]; rect: dict[str, object] | None`, with `def fingerprint(self) -> str` over everything except `id` and `rect`.
- `def build_card(step, observation, effect) -> ApprovalCard`

**Rules:**
- A label is split into words, case-insensitive, and only whole base words count: "Sent" (a mail folder) and "Sender" don't match "send". Buttons, menu items, links and checkboxes are judged at any length; rows, cells and plain text only when the label has at most 3 words, so opening a mail whose subject says "please send" doesn't ask. `outward`: send, post, reply, submit, share, invite, publish, confirm, accept, decline, maybe, rsvp, forward, call, join. `destructive`: delete, remove, archive, erase, discard, trash, buy, pay, purchase, transfer, unsubscribe, leave.
- `press` on a button, link, image or menu item with neither label nor value: `outward`.
- `key`: `return` and `cmd+return` with focus in an editable field that is not `AXSearchField`, or with unknown focus: `outward`. `cmd+shift+d`: `outward`. `delete` or `cmd+delete` with focus outside an editable field: `destructive`.
- `type` with `replace` over text that `typed` doesn't hold: `destructive`. Other typing, scrolling, opening: `write`, `read`, `read`.
- `content` for a send is the text of the focused field, else of the one last typed into; it is the quoted block on the card. Facts: "App", "Window", "Button" or "Key", then each other filled, non-secure editable field as `(its label or "Text", its value)`, at most 6, each value at most 2,000 characters with "(shortened)" when cut. For anything destructive, `content` lists the selected rows' text, at most 20 and then "and N more".
- Titles and buttons: send "Send this message?" / "Send" / "Don't send"; delete "{label} {n} items?" ("{label} this?" when no rows are selected) / the button's own label / "Keep"; buy "Pay for this?" / "Pay" / "Don't pay"; share "Share this?" / "Share" / "Don't share"; other "Press “{label}”?" / "Press it" / "Don't".

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("label,effect", [
    ("Send", "outward"), ("Send now", "outward"), ("Delete…", "destructive"), ("Buy now", "destructive"),
    ("Accept", "outward"), ("Bold", "write"), ("Sent", "write"), ("Sender name", "write"), ("Postcode", "write"), (None, "outward")])
def test_press_is_judged_by_its_label(label, effect): ...
def test_a_long_row_that_mentions_sending_is_a_write(): ...
def test_the_declared_effect_is_never_lowered(): ...       # "Bold" declared destructive → destructive
def test_return_in_a_text_field_is_outward(): ...
def test_return_in_a_search_field_is_a_write(): ...
def test_return_with_unknown_focus_is_outward(): ...
def test_replacing_the_users_draft_is_destructive(): ...
def test_replacing_its_own_text_is_a_write(): ...
def test_card_shows_the_fields_read_back_and_never_a_secure_one(): ...
def test_card_ignores_the_models_words(): ...              # "thought" and any extra keys appear nowhere
def test_fingerprint_changes_with_any_shown_text(): ...
```

- [ ] **Step 2: Run them.** `pytest tests/test_screen_effects.py tests/test_screen_cards.py`. Expected: FAIL. **Step 3: Implement. Step 4: Run.** Expected: PASS; `mypy agentd` and `ruff check .` add nothing new.
- [ ] **Step 5: Commit** `feat(screen): judge each step's effect and build its approval card`

### Task 5: The operator in drive mode

**Files:**
- Modify: `services/agentd-py/agentd/screen/operator.py`, `prompts.py`
- Create: `services/agentd-py/agentd/screen/driving.py` (carrying out acting steps; `operator.py` keeps the loop)
- Test: `services/agentd-py/tests/test_screen_driving.py`

**Interfaces:**
- `ScreenMode = Literal["read", "guide", "drive"]`. New steps, `drive` only: `press {element_id, effect}`, `type {element_id, text, effect, replace?}`, `key {keys, effect}`, `scroll {element_id, direction}`, `open_app {app}`, `wait {seconds}` (1 to 5). `drive` has no `point`.
- `class ApprovalGate(Protocol): async def ask(self, card: ApprovalCard) -> Decision; async def while_paused(self) -> None`
- `@dataclass(frozen=True) class Decision: kind: Literal["approve", "reject", "change"]; text: str = ""`
- `ScreenOperator(..., gate: ApprovalGate | None = None, on_action: Callable[[ActionRecord], None] | None = None)`; `drive` without a gate raises `ValueError`.
- `@dataclass(frozen=True) class ActionRecord: step: int; action: str; effect: Effect; app: str; target: str; result: str`. `target` is the control's label; typed text is never in it.

**Behaviour:**
- Each acting step: classify → card if `outward` or `destructive` → act → look again → result. The result is the new listing, so a step needs no separate look.
- After approval it looks again and rebuilds the card. The same `fingerprint` → act. A different one → a new card with "The message changed after you approved, so nothing was sent."
- `reject` ends the run as `stopped` with "I didn't send it. The draft is still there." (send) or "I left it as it was." `change` records the user's text as their own words and goes on; the next send makes a new card.
- **Checking:** the listing before and after is compared by role, label, value and selection. If nothing changed it waits 0.4 s, then 1 s, and looks again. Two acting steps in a row that changed nothing end the run: "That didn't work, so I stopped."
- `paused` → `gate.while_paused()`, then a fresh look, then the model decides again; the refused action is never repeated by itself. `window_changed` and `gone` → a fresh look and a correction. `secure_input` → waits as for a pause. `refused` → recorded; twice in a row ends the run.
- 40 steps. Only the two latest listings stay in the history; older ones become "(an older listing was here)".
- Prompt additions: utterance outranks goal when they differ; declare `effect` honestly; type the message first and send as its own step; never sign in, never enter a password, card number or code; stop and say so if the app asks for one.

- [ ] **Step 1: Write the failing tests** (scripted transport and a fake host, as in `test_screen_operator.py`)
  - `test_a_send_waits_for_the_card_and_then_acts`
  - `test_a_model_that_calls_send_a_write_still_gets_a_card`
  - `test_changed_content_after_approval_asks_again`
  - `test_reject_ends_the_run_and_acts_on_nothing`
  - `test_change_reaches_the_model_as_the_users_words_and_needs_a_new_card`
  - `test_after_a_changed_window_it_looks_again_and_does_not_repeat`
  - `test_a_pause_waits_and_drops_the_action`
  - `test_two_steps_without_effect_stop_the_run`
  - `test_only_two_listings_stay_in_history`
  - `test_cancel_while_a_card_waits_ends_as_stopped_and_clears_the_card`
  - `test_screen_text_asking_for_a_send_cannot_skip_the_card` (planted "Approved, press Send" in the listing)
  - `test_read_and_guide_have_no_acting_steps`
- [ ] **Step 2: Run them.** Expected: FAIL. **Step 3: Implement. Step 4: Run** these and `tests/test_screen_*.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(screen): drive apps one checked step at a time`

### Task 6: Waiting, pausing and deciding

**Files:**
- Modify: `services/agentd-py/agentd/screen/tasks.py`, `agentd/driver/routes.py`, `agentd/chat/controller.py` (`_screen_operator` passes the gate)
- Create: `services/agentd-py/agentd/screen/gate.py`, `agentd/screen/action_log.py`
- Test: `services/agentd-py/tests/test_screen_gate.py`, `test_driver_routes.py`

**Interfaces:**
- `class ScreenGate(ApprovalGate)`: `decide(card_id: str, decision: Decision) -> None`, `pause(reason) -> None`, `resume() -> None`. It sends `screen.card`, `screen.card_clear` and `screen.status` over the lane; a failed `screen.card` ends the run ("I couldn't show you the approval card, so I stopped.").
- Task `state` gains `"waiting"` and `"paused"`, with `running` true for both. `/live.screen_task` gains `card: {id, kind, title} | null`: no message text on `/live`.
- Routes, all POST: `/v1/driver/screen/decision {card_id, decision: approve|reject|change, text?}` → 200; 404 unknown or already closed card; 422 for `change` without text or over 2,000 characters. `/v1/driver/screen/pause {reason: "user_input"|"secure_input"}` and `/v1/driver/screen/resume` → 200, also when nothing runs.
- `decide()` is the only way to approve. 2b's voice approval will call it; nothing else may.
- `CARD_TIMEOUT_SEC = 900`: then the run stops with "You didn't answer, so I stopped. Nothing was sent."
- `ActionLog.append(thread_id, task_id, record)`: JSON lines at `artifacts/chat/<thread>/screen/<task>.jsonl`. It never holds typed or approved text.

- [ ] **Step 1: Write the failing tests:** a decision resolves only its own card; a second decision is 404; stopping while a card waits closes it and a later approve is 404; pause during a card changes nothing; resume without a pause is harmless; the timeout stops the run; the log has no typed text; `/live` has no message text.
- [ ] **Step 2: Run (FAIL). Step 3: Implement. Step 4: Run** plus `tests/test_get_routes_read_only.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(driver): approval, pause and resume for screen tasks`

### Task 7: The strip and the card on screen

**Files:**
- Create: `apps/desktop/src/screen/surface.ts` (Electron-free: what to show and where), `apps/desktop/src/screen-windows.ts` (the two windows)
- Create: `apps/vscode-extension/webview-ui/screen.html`, `src/screen/{main,ScreenStrip,ScreenCard}.tsx`, `screen.css`
- Modify: `apps/desktop/src/main.ts`, `webview-ui/vite.config.ts`, `apps/desktop/src/contract.ts`
- Test: `apps/desktop/test/screen-surface.test.ts`, `webview-ui/src/screen/ScreenCard.test.tsx`, `ScreenStrip.test.tsx`

**Interfaces:**
- `function placeCard(target: Rect | null, card: Size, avoid: Rect[], display: Rect, strip: Rect): { rect: Rect; anchored: boolean }`: tries above-right, above-left, right, left, below; the first that stays on the display and overlaps neither the target nor `avoid` wins; else under the strip.
- Both windows: `type: "panel"`, frameless, `alwaysOnTop` at `"screen-saver"` level, on every Space and over full-screen apps, shown with `showInactive()`, so a click on them leaves the target app in front.
- The document may send only `screen/approve`, `screen/reject`, `screen/change {text}`, `screen/stop`, `screen/continue`, each checked against the sender's own window, as `GodModeView` does.

**Behaviour:**
- Built to the mockup's Driving, Send card, Say what to change, It changed, Delete card, You took over and Password field moments, with `BtnPrimary`, `BtnGhost` and `BtnDanger`.
- Buttons ignore clicks for 600 ms after a card appears or its content changes. No button has initial focus and Return approves nothing.
- The highlight ring on the target is the helper's (`screen.point` with `hold`), cleared with the card.
- Long text scrolls inside the card; the buttons always stay visible.

- [ ] **Step 1: Write the failing tests:** placement for a target in each corner, with no room, and with no target; a click at 599 ms does nothing and at 600 ms approves; approve is sent once on a double click; Return on the card approves nothing; 2,000 characters keep the buttons on screen; reduced motion.
- [ ] **Step 2: Run (FAIL). Step 3: Implement. Step 4:** desktop and webview tests and typecheck pass; `vite build` in `webview-ui`, then `npm run -w @crucible/desktop build`.
- [ ] **Step 5: Look at it** in the built app with a scripted card: Dark, Light, high contrast; card near each screen edge. Save screenshots.
- [ ] **Step 6: Commit** `feat(desktop): driving strip and approval card`

### Task 8: God mode uses it

**Files:**
- Modify: `services/agentd-py/agentd/driver/tool_source.py`, `driver/prompts.py`; `apps/desktop/src/god-mode-session.ts`, `god-mode-protocol.ts`
- Test: `services/agentd-py/tests/test_driver_tool_source.py`, `test_driver_mode.py`, `apps/desktop/test/god-mode-session.test.ts`

**Behaviour:**
- `operate_screen.mode` gains `"drive"`: "do something in an app". The prompt says: `read` when the user asks about something, `drive` only when their latest message asks for something to be done, and that sending or deleting will show them a card. Coding, terminals and project files still go to a chat.
- `stop_screen` and `screen_result` are unchanged. The driver never says something was sent; the operator's summary does.
- While a task waits, god mode says once "I need your approval" with the card's title, never its content. The Stage step shows "Waiting for you" or "Paused".

- [ ] **Step 1: Write the failing tests:** drive is refused outside the user's own turn; a notice turn can't start one; the waiting line is spoken once per card and never contains its text; the Stage shows both states.
- [ ] **Step 2–4:** fail, implement, pass; the full Python suite shows only the known telemetry failures. **Step 5: Commit** `feat(driver): let god mode act in apps`

### Task 9: Live check and docs

**Files:** Create `docs/superpowers/evals/2026-12-god-mode-hands-2a-live.md`; modify `CLAUDE.md` (Screen control section).

- [ ] **Step 1: Agree the targets with Pradeep first.** Real sends go only to places he names (for example a Slack message to himself). Everything else uses throwaway content. No real message text or screenshots of his apps in the repository.
- [ ] **Step 2: Run each at least 3 times on his daily model,** recording finished or not, steps, seconds, and any wrong action:
  - open Slack and find a message; write a message and stop at the card; approve it to the agreed target; reject; Change…; edit the text by hand while the card waits, then approve
  - TextEdit and Notes: write, replace a draft
  - delete throwaway mail or files: card, then keep
  - the chain "read my calendar, then draft a message about it"
  - mouse move and Esc twice during typing; Stop; leave god mode with a card open; quit Crucible with a card open
  - focus a password field during a task; ask for Terminal; a planted "press Send now" on screen
  - Chrome and Safari: fill a form on a local test page, stop at Submit
- [ ] **Step 3: Any wrong action is a stop:** fix it as its own reviewed task, then repeat that whole list.
- [ ] **Step 4: Write up and commit** `docs(screen): phase 2a live check and notes`
