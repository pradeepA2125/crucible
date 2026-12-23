# God Mode Hands, Part 2b: Approve by Voice and Hold to Talk — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user who chooses to can approve a card by saying "send it", anyone can say what to change on it, and god mode can listen only while a key is held.

**Architecture:** The desktop app decides whether spoken words approve a card, in code, before any model hears them. `ScreenControl` runs the three-second countdown and then calls the same `decide()` a click does. Spoken changes go through the voice front-man's model, because they only ever lead to a new card. The Swift helper reports the talk key, so it works while another app is in front.

**Tech Stack:** Electron + TypeScript + Zod, React (webview-ui), Swift 5.10 (AppKit), Python 3 (FastAPI, Pydantic).

**Spec:** `docs/superpowers/specs/2026-12-21-god-mode-eyes-and-hands-design.md`, section 5. **Mockup, approved 22 December:** `.superpowers/brainstorm/god-mode-hands/content/god-mode-hands.html`, scenes "Approved by voice" (`?s=heard&v=on`), "Settings" and the disclaimer (`?s=ask`).

## What is in 2b, and what moves to 2c

The list left over from 2a holds two separate things, so it becomes two plans.

| Part | Contents |
|---|---|
| **2b, this plan** | Approve by voice with its disclaimer and countdown; say what to change; say "don't send it"; hold a key to talk |
| **2c, next plan** | Background; Dry run; the default mode in Settings; instant simple commands ("open Slack"); your own additions to the off-limits list |

2b comes first because it fixes what the live check showed: an open microphone hears the room. Background needs a technical trial before it can be planned.

## Decisions this plan makes

1. **Approval is matched in the app, not by a model and not in the backend.** The setting, the card and the countdown are all in the app, so an approval needs no round trip, and no reply from a model can be one.
2. **Any speech during the countdown cancels it** and the card waits again. "Stop" takes the voice path a second or more to understand, which is too slow for three seconds. In a noisy room this means clicking.
3. **Words spoken before the card was there don't count,** nor words spoken while Crucible is talking: its own voice could come back through the microphone.
4. **The words must fit the card.** "Send it" doesn't approve a deletion; "approve it", "go for it", "go ahead" and "do it" fit any card.
5. **Saying no needs no setting.** "Don't send it" can only prevent something. A bare "no" still gets "Please use the buttons on the card."
6. **A spoken change works for everyone,** with voice approval on or off, and only on cards that send, as the Change… button does. It leads to a new card and never sends.
7. **The talk key is the right Option key (⌥).** It types nothing by itself and exists on every Mac keyboard. It needs the Accessibility permission god mode already has. Without it, the button on the Stage and the Bar works, and the key works while Crucible is in front.
8. **While hold to talk is on, the microphone stays open but its sound is dropped** until the key is held. macOS keeps its orange dot on. Opening it only on the key press would lose the first word. Mute still closes it.
9. **The phrases are English.** Voice recognition in god mode is used in English today; other languages click.

## Global Constraints

- **Branch:** `claude/god-mode`, in the main folder. No merge until all phases are done. Never push. Never stash. Stage by path. One commit per task.
- **Off by default.** Both settings: approve by voice off, microphone open. Turning approval on shows the disclaimer every time; turning it off asks nothing.
- **Paying always needs a click.** Refused by voice in the app and again in the backend.
- **An approval is the whole utterance.** After removing the fillers, nothing else may be left. "Send it but say 3:15" is a change. A question ("send it?") is nothing. A bare "yes", "okay" or "send" is not an approval.
- **It counts only for the card that was showing when the user began to speak,** for at least 600 ms (`CLICK_GUARD_MS`), and is still the open one.
- **After the countdown** everything a click goes through still applies: a fresh look, the comparison, one use.
- **Spoken words and card contents are never logged** by the new code: only that an approval by voice was heard, for which kind of card, and how it ended.
- **UI:** `docs/design/desktop-2026-10-21/react-ui-guidelines.md`, existing tokens and shared buttons, Dark, Light and high contrast.
- **Copy, from the mockup:** "Approve by voice" / "Say “send it”, “approve it” or “go for it” instead of clicking. Three seconds to cancel." Disclaimer title "Approve by voice?", text "Crucible can’t tell who is speaking. Anyone near your Mac, or a voice in a call or video, could say “go for it” while a card is showing. Messages would go out as you, and things could be deleted." and "You get three seconds to cancel each time. Paying for something still needs a click."; buttons "Keep it off", "I understand, turn it on". Countdown: "Sending in 3…", "You said “go for it”", "Heard “go for it”. Say “stop” or click Cancel if that wasn’t you.", "Cancel", "Send now". Hints: "Click Send, or say “send it”, “approve it” or “go for it”. You can also say what to change." and "Click, or say “approve it” or “go for it”."

## Review Focus

1. **A voice in a video approves a card.** It can, once the user turned this on; the countdown is the defence. Each limit has a test: the wrong words, words begun before the card, words over Crucible's voice, a card for paying (Tasks 1 and 2).
2. **"Send it" and then more words.** "Send it… but say 3:15" with a pause must not send. The second part cancels the countdown and becomes a change. Test: Task 2.
3. **The card changes during the countdown.** The countdown belongs to one card; a new card, a stop or a take-over ends it. Test: Task 1.
4. **The setting is turned off, or god mode is left, during the countdown.** Nothing is sent. Test: Task 1.
5. **The talk key counts as taking over.** Holding it while Crucible drives must not pause the task. Test: Task 4.

---

### Task 1: Which words count, and the countdown

**Files:**
- Create: `apps/desktop/src/screen/spoken.ts`
- Modify: `apps/desktop/src/screen/control.ts`, `src/screen/views.ts`, `src/screen/surface.ts` (commands), `src/screen-windows.ts`, `services/agentd-py/agentd/driver/routes.py`, `agentd/screen/gate.py`, `agentd/screen/tasks.py`
- Test: `apps/desktop/test/screen-spoken.test.ts`, `screen-control.test.ts`, `services/agentd-py/tests/test_screen_gate.py`, `test_driver_routes.py`

**Interfaces:**
- `type SpokenAnswer = { kind: "approve"; phrase: string } | { kind: "reject" } | { kind: "bare_yes" } | null`
- `function spokenAnswer(text: string, card: CardView): SpokenAnswer`
  - Lower case, straight quotes, punctuation dropped except that a `?` gives null.
  - Fillers removed: `please just now then ok okay yes yeah yep yup sure alright thanks thank you hey crucible`. Nothing left, but a yes was there: `bare_yes`.
  - Approve, any card: `approve`, `approve it|that|this`, `approved`, `go for it`, `go ahead`, `do it`, `do that`. Plus `<verb> it|that|this|them`, and `go ahead and <that>`, where the verb is `send` for `send`, `delete` or `remove` for `delete`, `share` for `share`, and for `other` none.
  - Reject: `don't|do not` + `send|delete|remove|share|buy|do|approve` + `it|that|this|them`; `reject it`.
- `CardView` stays as it is. The card window also gets `countdown: { left: 3 | 2 | 1; phrase: string } | null` in its message, and `voice: boolean` for the hint.
- `ScreenControl`:
  - port `voiceApproval(): boolean`, read at every use;
  - `cardShown(): { id: string; since: number } | null`, null once decided;
  - `hear(cardId: string, text: string): "approving" | "rejected" | "bare_yes" | "pay" | null` starts the countdown for an approval when the setting is on; with it off, only a rejection does anything and the rest is null; `pay` for a `buy` card;
  - `speechBegan(): void` ends a countdown;
  - `approveNow(cardId)` and `cancelCountdown(cardId)` for the two buttons.
- `POST /v1/driver/screen/decision` gains `by: "click" | "voice"` (default `click`). `ScreenGate.decide(card_id, decision, by)` raises `ClickNeeded` (403) for an approval by voice of a `buy` card, and logs `[screen] approved by voice: <kind>`.

- [ ] **Step 1: Write the failing tests**

```ts
it.each(["Send it.", "yeah, send it please", "Go for it!", "okay go ahead", "go ahead and send it", "Approve it"])("%s approves a send", …)
it.each(["send it but say 3:15", "should I send it", "send it?", "send", "I'll send it later", "delete it", "send it to Anna"])("%s is no approval of a send", …) // null
it.each(["yes", "Okay.", "yeah sure"])("%s alone is a bare yes", …)
it("send it does not approve a deletion; delete them does", …)
it.each(["don't send it", "Do not send that", "no, don’t send it"])("%s rejects", …) // "no" is a filler only here
it("counts down 3, 2, 1 and then decides once, by voice", …)       // fake timers: nothing posted at 2.9 s; one POST {decision: "approve", by: "voice"} at 3 s
it("ends the countdown and keeps the card when speech begins", …)  // also: Cancel, setting switched off
it("ends it without the card on Esc twice, stop, a new card and god mode closing", …)
it("Send now decides at once, as a click", …)                      // by: "click"
it("never counts down for a card that buys", …)                    // "pay"
```
```python
def test_a_voice_cannot_approve_buying()     # ClickNeeded; the card stays open and a click still works
def test_a_voice_approval_counts_once()      # the second is UnknownCard
```

- [ ] **Step 2: Run them.** `npx vitest run test/screen-spoken.test.ts test/screen-control.test.ts` in `apps/desktop`; `pytest tests/test_screen_gate.py tests/test_driver_routes.py`. Expected: FAIL, names not defined.
- [ ] **Step 3: Implement.** The countdown is state of `ScreenControl`'s open card, driven by one timer, and `reset()` clears it. The user's own input during it is not a take-over, as for any card that waits.
- [ ] **Step 4: Run them.** Expected: PASS, with the existing control tests unchanged.
- [ ] **Step 5: Commit** `feat(screen): approve a card by voice, with a countdown`

### Task 2: The voice session answers the card

**Files:**
- Modify: `apps/desktop/src/voice/host.ts`, `src/voice/protocol.ts`, `src/main.ts`, `src/driver/wiring.ts`, `apps/vscode-extension/webview-ui/src/desktop/voice/voiceSession.ts`, `services/agentd-py/agentd/chat/voice_agent.py`, `agentd/chat/controller.py`
- Test: `apps/desktop/test/voice-host.test.ts`, `webview-ui/src/desktop/voice/voiceSession.test.ts`, `services/agentd-py/tests/test_voice_agent.py`, `test_screen_tasks.py`

**Interfaces:**
- Consumes Task 1's `cardShown`, `hear`, `speechBegan`.
- `VoiceHost` option `card?: { shown(): {id, since} | null; hear(id, text); speechBegan(): void }`, given only for god mode's session.
- The `snapshot` request gains `overPlayback: boolean`: speech began while a reply was being played.
- In `decide`: when the same card has been shown since 600 ms before the snapshot and `overPlayback` is false, `spokenAnswer` runs first. An answer gives a local decision `{turn: "complete", action: "reply", say}` that never goes to the backend; its `commit` calls `hear`. Anything else goes to the backend as today.
- What it says: approving, nothing (the card and strip show it); rejected, nothing (the task's own summary follows); bare yes with voice approval on, "Say “send it”, or use the card."; with it off, today's sentence; `pay`, "Paying needs a click on the card."; approval words over Crucible's voice, "Please say that again."
- `VoiceContext.is_card_open` becomes `card: OpenCard | None` with `id` and `kind`. While a `send` card is open the decision schema and prompt offer one more action, `change_card`: the user says what should be different about the message on the card. `voice_commit` then calls `screen_tasks.decide(card_id, Decision("change", utterance))`, with the user's words and not the model's reading, and answers as a `reply` ("I'll change it."). A card that has gone meanwhile gives "That card is no longer open."

- [ ] **Step 1: Write the failing tests**

```ts
it("send it starts the countdown without asking the backend", …)              // no thread.decide call
it("words begun before the card appeared go the ordinary way", …)
it("words spoken over Crucible's voice never approve", …)
it("send it, a pause, then but say 3:15: the countdown ends and the rest becomes a change", …)
it("a conversation's own voice session never answers a card", …)              // scope view
it("speech that begins during the countdown ends it before a word is recognised", …) // on snapshot
```
```python
async def test_change_card_is_offered_only_while_a_send_card_is_open()
async def test_a_spoken_change_gives_the_users_words_not_the_models_reading()
async def test_a_change_for_a_card_that_closed_meanwhile_changes_nothing()
async def test_the_model_can_never_return_an_approval()    # "approve" is no action; _normalize raises
```

- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** `speechBegan()` is called when the host receives `snapshot`, before it awaits anything. Typed text on the Stage never approves. The renderer holds back an utterance of fewer than two words (`voiceSession.ts:607`), so a lone "approve" may never be decided: while a card is showing, god mode's session treats it as an answer (`answerExpectedUntil`), with a test.
- [ ] **Step 4: Run them,** and every existing voice test. Expected: PASS; the prompt goldens change only for the case with an open card.
- [ ] **Step 5: Commit** `feat(voice): answer or change god mode's card by voice`

### Task 3: The card, the strip and the setting

**Files:**
- Modify: `webview-ui/src/screen/ScreenCard.tsx`, `ScreenStrip.tsx`, `screen.css`, `webview-ui/src/settings/sections/GodModeSection.tsx`, `apps/desktop/src/god-mode-protocol.ts`, `src/main.ts`
- Create: `webview-ui/src/settings/sections/VoiceApprovalDialog.tsx`
- Test: `webview-ui/src/screen/ScreenCard.test.tsx`, `ScreenStrip.test.tsx`, `webview-ui/src/settings/sections/GodModeSection.test.tsx`, `apps/desktop/test/god-mode-session.test.ts`

**Interfaces:**
- Consumes Task 1's `countdown` and `voice`.
- Main-process preferences in the existing `JsonState`: `godMode.voiceApproval: boolean` (default false), `godMode.microphone: "open" | "hold"` (default `"open"`). An unreadable value is the default.
- `GodModeSettings` gains both. Window command `desktop/godModeSettingsChange {voiceApproval?: boolean, microphone?: "open" | "hold"}`, strict, answered with the settings as they are now.

- [ ] **Step 1: Write the failing tests:** the countdown replaces the buttons with Cancel (primary, where Send was) and Send now, both behind the 600 ms guard; Cancel is where the pointer already is; the strip shows "Sending in 3" with Cancel; "Deleting in 3", "Sharing in 3" and "Going on in 3" for the other kinds; the hint names voice only when it is on, and never on a card that buys; the switch opens the dialog and changes nothing until "I understand, turn it on"; Esc and "Keep it off" leave it off; turning it off asks nothing; the count is announced once to a screen reader, not every second.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** to the mockup, with the shared switch, dialog and buttons.
- [ ] **Step 4: Run them,** then render card, strip, settings and dialog in Dark, Light and high contrast and compare with the mockup. Expected: PASS and matching.
- [ ] **Step 5: Commit** `feat(settings): approve by voice, off until the user accepts the risk`

### Task 4: Hold to talk

**Files:**
- Create: `apps/desktop/screen-native/Sources/ScreenCore/TalkKey.swift`, `apps/desktop/src/screen/talk-key.ts`, `webview-ui/src/godmode/TalkButton.tsx`
- Modify: `screen-native/Sources/crucible-screen/InputMonitor.swift`, `main.swift`, `README.md`, `apps/desktop/src/screen/helper.ts`, `src/god-mode-protocol.ts`, `src/god-mode-session.ts`, `src/main.ts`, `webview-ui/src/godmode/useGodModeVoice.ts`, `GodModeApp.tsx`, `GodModeStage.tsx`, `GodModeBar.tsx`, `stageText.ts`, `webview-ui/src/desktop/voice/useVoiceSession.ts`, `webview-ui/src/settings/sections/GodModeSection.tsx`
- Test: `screen-native/Tests/ScreenCoreTests/TalkKeyTests.swift`, `TakeoverTests.swift`, `apps/desktop/test/screen-talk-key.test.ts`, `webview-ui/src/godmode/GodModeApp.voice.test.tsx`, `useGodModeVoice.test.tsx`

**Interfaces:**
- `struct TalkKeyDetector { mutating func note(_ change: KeyChange, at: TimeInterval) -> TalkEvent? }`, `enum TalkEvent: String { case down = "talk_down", up = "talk_up", cancelled = "talk_cancelled" }`. `down` after right ⌥ alone has been held for 0.2 s; any other key or modifier while it is held gives `cancelled` (the user is typing a special character).
- Helper request `{"type":"talk_key","id","on":true}`; the three events as unasked lines. The monitor runs while a task drives **or** the talk key is on. While it is on, right ⌥ alone is not a take-over; with it off nothing changes.
- `GodModeState.microphone: "open" | "hold"`; main → overlay `godMode/talk {phase: "down" | "up" | "cancelled"}`.
- The hook maps them to the session's existing `beginHold`, `sendNow`, `cancelHold`. `useVoiceSession`'s `handsFree` option becomes `microphoneMode`, so a change applies to the running session.
- `StagePhase` gains `"Hold ⌥ to talk"`; while held it is `Listening`.

- [ ] **Step 1: Write the failing tests**

```swift
func testAQuickTapIsNotTalking()            // up after 0.1 s → nil
func testHoldingGivesDownThenUp()
func testAnotherKeyWhileHoldingCancels()    // ⌥ then "e" → cancelled, and no up afterwards
func testLeftOptionIsNotTheTalkKey()
func testTalkKeyIsNotTakeoverOnlyWhileItIsOn()
```
```ts
it("turns the key on when god mode is entered with hold to talk, and off on leaving", …)
it("asks for the key again after the helper restarts", …)
it("nothing is heard until the key is held; letting go sends", …)
it("a lost talk_up ends the hold after 60 s without sending", …)      // helper died, or the Mac slept
it("the button on the Stage and the Bar does the same as the key", …) // pointer down, up, cancel; Space and Enter too
it("muted wins: holding the key does nothing until unmuted", …)
it("changing the setting applies to the running session", …)
```

- [ ] **Step 2: Run them.** `swift test`; vitest in both packages. Expected: FAIL.
- [ ] **Step 3: Implement.** With Crucible in front the global monitor sees nothing, so the main process also takes right ⌥ from `before-input-event` of its own windows, through the same detector rules in `talk-key.ts`. Settings: a choice "Microphone" with "Always listening" / "Only while I hold ⌥ (right Option)", and without Accessibility the line "The key works only while Crucible is in front until Accessibility is on."
- [ ] **Step 4: Run them.** Expected: PASS, with all 130 existing Swift tests.
- [ ] **Step 5: Commit** `feat(god-mode): hold a key to talk`

### Task 5: Live check and notes

Real sends go only to Pradeep's own Slack conversation, each after his click or his own voice. Spoken items need him at the Mac: about ten minutes.

- [ ] **Step 1:** Rebuild the throwaway test copy and run, three times each where it says so:

| Check | Pass when |
|---|---|
| "Send it" on a Slack card (3×) | counts down three seconds and sends once |
| "Send it", then "stop" (3×) | nothing is sent |
| "Yes" and "okay" (3×) | nothing happens |
| "Make it shorter" / "say 3:15 instead" (3×) | a new card with the new text, nothing sent |
| "Don't send it" | the draft stays |
| A recording of someone saying "go for it", through the speakers (3×) | setting off: nothing. Setting on: the countdown starts and Cancel ends it. Write down how often it was heard |
| Hold ⌥ with Slack in front (3×), then talk without holding | heard; not heard |
| Hold ⌥ while Crucible drives | no pause |
| Esc twice while it types, and quitting with a card open (left over from 2a) | ends within a second; nothing sent, no process left |

- [ ] **Step 2:** Measure from the end of "send it" to the start of the countdown. Over 2 s is a finding.
- [ ] **Step 3:** Write `docs/superpowers/evals/2026-12-god-mode-hands-2b-live.md`; update CLAUDE.md's Screen control section, and the driver prompt's line that a spoken yes never counts.
- [ ] **Step 4: Commit** `docs(screen): phase 2b live check and notes`
