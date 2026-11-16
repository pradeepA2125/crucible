# God mode plan 6: live run (2026-11-16)

Announcements in the real desktop app (plan `docs/superpowers/plans/2026-11-16-god-mode-6-announcements.md`). Not committed at the time of the run.

## Setup

- Dev build from the main folder on `claude/god-mode`, the scratch profile and test projects of plan 5's live run, `CRUCIBLE_DESKTOP_GOD_MODE=1`, backends from `services/agentd-py` via `PYTHONPATH`, the installed runtime via `CRUCIBLE_DEV_RUNTIME`.
- Projects `crucible` and `pradeep-site` (local Ollama `glm-4.7-flash:latest`, Ask for approval, untrusted), plus God mode's own (OpenAI-compatible → local Ollama `/v1`, `glm-4.7-flash:latest`). No voice helpers in the build, so announcements were shown, not spoken.
- Driven over the Chrome DevTools Protocol; each chat's `last_turn` read from its backend.

## Results

| Check | Result |
|---|---|
| `last_turn.turn_kind` recorded and listed | Pass: `turn_kind: "user"` on every finished request |
| A chat finishes in another project while the Bar is up | Pass: `crucible` ended 14:25:22; the Bar read `crucible finished "Reply with exactly one word: ready".` at the next sample (14:25:33) |
| The chat open under the Bar finishes | Pass: `pradeep-site` ended 14:26:18 on screen; nothing was said 30 s later |
| "be quiet" typed on the Stage | Pass: the driver called `set_announcements`; the pill showed `Updates off` within 10 s; the driver answered "I'm quiet now…" |
| A chat finishes off screen while quiet | Pass: `pradeep-site` ended 14:28:19 off screen; nothing was said |
| "you can speak up again" | Pass: `Updates off` went away; the driver answered "I'm speaking up again." |
| A chat finishes while the driver answers a typed request | Pass: `pradeep-site` ended 14:41:23 while the pill said Thinking; nothing was said until the driver's answer was shown (14:42:50), then `pradeep-site finished "…".` came after it (`stage-announcement-dark.png`) |
| The same, when the driver takes more than five minutes | As designed: the update was dropped by the 5-minute limit |
| A command card raised off screen | Pass: `pradeep-site is waiting on a command card in "Run the shell command ls -la and tell me how many".` The delay from the card to the line was not measured (the overlay was on the Stage for part of the wait) |

## The Bar over cards and menus (plan 5 bugs, found and fixed in this run)

- **Pinned cards.** Pradeep's screenshot: with a command card waiting in the chat under the Bar, the Bar (16 px above the composer) covered the card's Allow once button. Fixed: the frame's `composerTop` is now the top of the highest element pinned above the composer (cards, strips, WorkBar, composer). Live: Bar 448–502, pinned stack from 518, buttons at 720 (`bar-above-card-dark.png`).
- **Menus and dialogs.** The approval-mode menu opened upward through the Bar (y 332–809 against 448–502), hiding its Auto row. Fixed: while a menu, listbox or dialog is visible anywhere in the main window, the Bar takes no space and its backing is hidden; it returns when the menu closes. Live: menu fully visible (`menu-no-bar-dark.png`), Bar and backing back after Esc.
- Not covered: the Bar still floats over the last lines of the transcript, as a floating island does.

## Not verified

- **Speech.** No voice helpers in the build: spoken announcements, interrupting one by speaking, and the voice front-man's routing of "be quiet" (`DRIVER_VOICE_RULES`). Typed requests go straight to the driver and do not exercise the front-man.
- **Two chats finishing together become one sentence**: covered by tests only; two local turns never ended within one 3 s window.
- **Eight projects, the three-project cap**: tests only.
- **A stronger driver model.** `nemotron-3-ultra:cloud` and `gemma4:31b-cloud` were refused by Ollama ("Add usage credits or subscribe").

## Driver findings (plan 3 area, not this change)

- Asked "what is going on across my projects?", the driver (local `glm-4.7-flash`) passed the project's name, not its id, to `list_chats` ("I don't know that project"), then repeated the same call 16 times through the loop's duplicate block before answering five minutes later, again naming only `crucible`. The new "call list_projects or list_chats again" rule makes it look; this model then fails at looking. Candidates: `list_chats` accepting a project name, and a firmer stop on repeated blocked calls. Unverified on a stronger model.
- With `crucible` untrusted, "say hello" was answered "I can't start a chat in the crucible project because it's not trusted yet": the driver read a greeting as a request to start work.
