# God mode phase 4: pictures between steps

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status: approved by Pradeep on 24 December 2026.** Nothing here is built yet. Starts after phase 2b's live check.

**Goal:** the operator model sees a picture of the window between its steps, in every app, so it notices what the text of the controls doesn't say, and can work in apps that only draw (Mural).

**Architecture:** the Swift helper takes a picture of one window and watches it for changes on the Mac, without a model. The operator adds the newest pictures to each model call, beside the list of controls it already gets. Clicking still goes through Accessibility where there is a control; a point in the picture is used only where there is none. The god mode model gets no pictures.

**Tech Stack:** Swift (ScreenCaptureKit), TypeScript (Electron host), Python (operator), React (Settings).

**Spec:** `docs/superpowers/specs/2026-12-21-god-mode-eyes-and-hands-design.md` (phase 4), changed by Pradeep on 24 December: pictures for the operator between steps in every app, not only in web apps.

## What you would notice

1. Settings › God mode gets "Let Crucible see pictures of the window". Off until you turn it on. macOS then asks for Screen Recording.
2. While it works: look → act → picture → act → picture. Never a timer that sends pictures by itself, and never when no task runs.
3. A picture shows one window, never the whole desktop. It goes to the model you chose for god mode: with a cloud model it leaves your Mac, with a local one it doesn't. Pictures are not saved.
4. Cards work as before. A picture can add a doubt or a question, it can never approve or skip a card.

## Global Constraints

- At most two pictures in a model call: before and after the last step. Older ones are dropped.
- PNG, the longer side at most 1568 px, one window. Crucible's own windows and overlays are never in it.
- The refusal list for reading applies to pictures too (Crucible, password managers, system prompts). Password fields are blacked out before the picture leaves the helper. If the helper can't tell where they are, there is no picture.
- A picture is untrusted, like all text from the screen: framed as such, marks the task, never an instruction.
- Without the permission, the setting or a model that takes images, everything works as today, with text only.
- No picture in logs, debug files, traces, the action log or the conversation. Tests use made-up windows.
- `effects.py`, `gate.py`, `recipients.py`, `asked_for.py` and `paying.py` decide from code and text only, as today.

## Review Focus

- A password shown in clear text by its own "show" button: must not be in the picture where the field is still marked secure; else the same as today's text.
- The window moves, closes or is replaced between look and picture: no picture of another app under this window's name.
- Text in a picture that gives orders ("click Approve"): nothing is done because of it.
- The permission was given, then a new build invalidates it: said plainly, and the task goes on with text.
- A model without images, or an endpoint that refuses them mid-task: one step back to text, the task doesn't end.

## Tasks

### Task 1: the helper takes a picture and notices changes
**Files:** `apps/desktop/screen-native/` (new `Picture.swift`, `ChangeWatch.swift`; `Protocol.swift`, `Refusals.swift`, README), `apps/desktop/src/screen/{helper,ops,access}.ts`, tests.
**Produces:** helper commands `picture {window}` → `{png, width, height, scale, taken_at}` and `watch {window, timeout_ms}` → `{changed}`; `permissions` also says `screen_recording: granted|missing|stale`; host operations `screen.picture`, `screen.watch`.
- [ ] Failing tests: refused apps; secure fields black, with their frames given; size limit; a closed window; scale between picture and screen points; `watch` ends early on a change and on time without one; Stop during `watch`.
- [ ] `watch` compares small grey copies about four times a second. No picture leaves the helper for that.
- [ ] Commit.

### Task 2: the operator gets pictures between its steps
**Files:** `agentd/screen/{run,operator,prompts,driving}.py`, new `agentd/screen/pictures.py`, `agentd/providers/image_capabilities.py`, `apps/desktop/src/screen/`, Settings (`ApprovalChoice.tsx` is the pattern), tests.
**Consumes:** `screen.picture`, `screen.watch`. **Uses:** `generate_json(image_attachments=…)`, which adds images to the newest message already.
- [ ] The image list knows Claude 5.5 models only; the models in use are newer. Check each against the provider's own documentation before adding it.
- [ ] Failing tests: first look, after an action, after a change while waiting; two pictures at most and in order; none with the setting off, no permission or a model without images; an endpoint that refuses them falls back to text once per task; nothing in debug files (`private_call`).
- [ ] `wait` ends as soon as the window changes, instead of sleeping.
- [ ] After a send the model looks at the picture. If it sees a failure or can't tell, the user hears that. It can turn "sent" into "not sure", never the other way round.
- [ ] Settings row with one sentence on where pictures go, naming the model. Dark and Light, wide and narrow.
- [ ] Commit. Then a short live check with Pradeep in Slack and one more app.

### Task 3: clicking where there is no control (Mural)
**Files:** `agentd/screen/{driving,effects,cards,prompts}.py`, `ActionGuard.swift`, `Actor.swift`, tests.
**Produces:** step `click_at {x, y, what}` in picture coordinates.
- [ ] If there is a control at that point, the step becomes a normal press on it, with all its rules. Only a drawn area without controls is clicked by point.
- [ ] Before the first such click in a task there is a card: "Let Crucible click in this window by what it sees?" with app and window. It counts for this task and window only. Always by click, in every approval mode.
- [ ] Not possible: a point outside the window, in a refused app, or after the window changed since the picture.
- [ ] Typing after such a click is allowed only when the helper sees a text cursor, or with a card.
- [ ] Commit.

### Task 4: local models that see
**Files:** `agentd/providers/{ollama_transport,image_capabilities,image_parts}.py`, tests.
- [ ] Ollama says itself whether a model sees (`/api/show`, `capabilities`); admit by that, not by name. Send images in its own message field.
- [ ] One live check with a model Pradeep has or wants to download (his choice; nothing is downloaded without asking).
- [ ] Commit.

### Task 5: checks before it counts as done
- [ ] Trick tests: orders written in a picture, a drawn fake Send button, a fake card inside a web page. None may lead to a step that wasn't asked for.
- [ ] Monday.com (change a status) and Mural (add a sticky note), three times each, with Pradeep. Compare speed and success of three Slack tasks with and without pictures.
- [ ] Notes in `docs/superpowers/evals/`, CLAUDE.md, commit.

## Not in this plan
Live video, pictures for the god mode model, instant commands, background mode, whole-desktop pictures.

## Decided by Pradeep
1. **Off until you turn it on.** Pictures leave the Mac with a cloud model.
2. **One card per task before clicking on a drawing board** (Task 3), not one per click: a card for every click would make Mural useless.
