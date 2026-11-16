# God mode plan 5: live run (2026-11-15 and 16)

First run of the Stage and Bar (plan `docs/superpowers/plans/2026-11-15-god-mode-5-stage-and-bar.md`) in the
real desktop app. Not committed at the time of the run.

## Setup

- Dev build of the desktop app from this worktree (its own `vite build` and `npm run build`, no symlinks),
  scratch profile, `CRUCIBLE_DESKTOP_GOD_MODE=1`, backend from `services/agentd-py` via `PYTHONPATH`, the
  installed runtime via `CRUCIBLE_DEV_RUNTIME`.
- Projects: `crucible` and `pradeep-site` (one small file each), plus God mode's own. Provider for all:
  local Ollama `glm-4.7-flash:latest`.
- Driven over the Chrome DevTools Protocol: clicking the app's own controls, typing into `Type instead`,
  reading the overlay's and the main window's DOM.
- The mockup was loaded in the same Electron (Chromium) as the app, sized so its main panel is 946×568,
  and every element's computed style and box was read from both.

## Results

| Check | Result |
|---|---|
| God mode control in the composer, God mode's project absent from Projects | Pass |
| Enter with no provider | Pass: opened Settings › God mode with "Use crucible's setup" |
| Copy the open project's provider (on click) | Pass: section then showed `ollama · glm-4.7-flash:latest` |
| Enter: Stage over the main area, sidebar dimmed | Pass: overlay 1186×868 = the main area; sidebar opacity 0.42 |
| Voice session in the overlay (with voice helpers) | Pass: started by itself, hands-free, speech detection running |
| Typed request through the listening session | Pass: "What's going on across my projects?" → `You` line, then `Crucible` line with the driver's answer, spoken aloud |
| Pill says Thinking while the driver works | **Fail**, fixed: it said Listening. `godMode/state.busy` added; covered by tests, not re-run live with voice |
| Voice unavailable (no helpers in the build) | Pass after a fix: "Voice is unavailable here: … Type instead." (a doubled full stop was removed) |
| Tile click → that project's chat, Bar above the composer | Pass: project switched; Bar 560×54, 16 px above the composer, centred on the main area |
| Overlay survives the main window's reload | Pass: a marker set in the overlay's page was still there after two project switches |
| Composer Voice while God mode is on | Pass: disabled, "God mode is listening." |
| Open another project from the sidebar while the Bar shows | Pass: Bar stayed, same document |
| Click the Bar → Stage | Pass |
| Esc → off | Pass: overlay closed, sidebar undimmed, God mode control no longer pressed |
| Reduced motion | Pass: wave still, no animated words, glow and working dot not animating |
| Keyboard focus | Pass: tiles show a 2 px focus ring; the field's border takes the focus colour |
| Narrow (466 wide) | **Fail**, fixed: tiles ran off the bottom. They now scroll in place; one column, no sideways overflow |
| Empty Stage | Pass: "Open a project to get started" and `Open project` |

## Against the mockup

Stage at 946×568 and Bar at 560×54, Dark and Light. 1,000 of 1,051 Stage properties and 353 of 400 Bar
properties were identical; the rest are listed here in full.

- Same to a tenth of a pixel: position and size of the pill, wave, transcript, previous line, speaker
  label, line, tiles, tile head, tile state and tile line; and in the Bar, the wave, text and dots.
- Same values: every font size, weight, line height, letter spacing, colour, border, radius, padding, gap,
  shadow, backdrop filter and transition, in both tones.
- Differences that change nothing on screen: `border-style: solid` with zero width (the app's CSS reset);
  `text-align: left` for `start`; animation names carry a `G-` prefix; the Stage paints the main-panel
  colour itself, where the mockup's parent does.
- Differences from measuring at different moments or on different text: animation phase of the glow and
  the working dot; word width; which tile was lifted.
- Real differences:
  1. The `Type instead` field sits between the transcript and the tiles (spec; not in the mockup). The
     tiles stay bottom-anchored at the same position.
  2. The tile area has 10 px of top padding so it can scroll when there is no room (see Narrow above).
     With room to spare no tile moves.
  3. A tile's state label never wraps (`white-space: nowrap`); the project name shortens instead.
  4. The Bar's shadow and backdrop blur are drawn by the main window behind the Bar's own view.
  5. Words that arrive together are revealed 205 ms apart (the mockup: 150–260 ms, random).
  6. The composer's `◉ God mode` is the first item of the right-hand group, before the model menu; the
     mockup's composer has no model menu, meter, Voice or Send. **Open question for Pradeep.**

Pictures: `god-mode-plan-5/` — `mock-*` are the mockup, `app-*` the app's overlay holding the mockup's
content, `real-dark-bar.png` the real window with the Bar, `settings-god-mode.png` the settings section,
`app-dark-stage-live-1186x868.png` the Stage with real data.

## Not verified

- **Speech.** Nobody spoke to it on purpose. The one session with the microphone open picked up speech in
  the room and was ended at once; later checks ran without voice helpers. Not run by voice: the spec's
  Success conversation, "the tile turns Done after an instruction", leaving while Crucible speaks.
- **A real window at 1280×800 and 720 wide.** The window could not be resized over DevTools; the overlay
  was measured at 946×568 and 466×560 by overriding its size. Bounds at other sizes are covered by
  `godModeBounds` tests only.
- **A whole-window picture of the Stage** (main window and overlay together). Only the Bar has one.
- **Driving a trusted project from God mode** (start, send, stop): the test projects were untrusted in
  the runs that had a driver answer. Plan 4's live run covers the bridge.
- **High contrast, zoom other than 100%, Windows and Linux.**

## Notes for the next run

- The overlay paints no frames while the app window is hidden or covered: bring it forward before judging
  motion or focus rings.
- `pkill` on the app leaves its backends running, and the next launch is then an observer of its own
  projects. Stop the backends too.
- A build needs `dist/voice-native` for voice; copy it from a build that has it.

## After the review (2026-11-16)

A fresh reviewer read the whole change. Each finding below was checked against the code before it was
fixed. All of these were fixed after the live run above; tests cover them, and the main ones were re-run in
the app (see "Live run after the review" below).

| Finding | Fix | Test |
|---|---|---|
| The Bar did not follow a composer growing with its draft (the draft re-renders ThreadView, not DesktopApp) | `useGodModeFrame` watches the composer's own size and remounts | `godModeShell.test.tsx` "follows the composer as its draft grows" |
| Off the conversation page the overlay kept another page's frame (or covered the whole welcome page) | frames are kept per document; the welcome page reports its main area | — (main.ts wiring) |
| A tile's "cannot open" reason vanished on the next 2 s tick | the session keeps `notice` until the user's next action | `god-mode-session.test.ts` "says why on every tick" |
| A loaded project that is not set up switched the window to its Setup page under the Bar | `openChat` refuses before selecting | — (main.ts wiring) |
| The earlier exchange never loaded when the driver had been paused; "load earlier" could stick | history pages carry `page`; earlier pages are always answered; the newest is pushed once the driver runs | session and `GodModeApp.test.tsx` |
| The feed's passive ownership reads cancelled the view's and each other's | only publishing reads supersede | `project-host.test.ts` "passive ownership reads" |
| The Stage stayed blank, with Esc dead, until every project had been read | a first state is posted before the poll (`projects: null`) | session and `GodModeApp.test.tsx` |
| A failed overlay load left the driver kept awake | `enter` undoes `keep` | session test |
| Smaller ones: the voice-start race with a still-starting view session, the "intended conversation" sentence on the Stage, a dead driver reading "starting", tile and click choosing different chats, dead code (`godMode/openSettings`, `canOpenProject`, `voiceActive`), typed lines disabling paging, swallowed errors, Esc with focus outside the Stage, the microphone not tied to the session owner, the late-request wording | fixed | voice-owner, session, overlay tests |

Copying a provider that needs extra fields (OpenAI-compatible Base URL, watsonx Space ID and URL) left
god mode with a backend that could not start. Decided with Pradeep: the copy carries the provider's
declared fields, and a provider missing a required field is neither offered nor counted as set up
(`project-host.test.ts`, the OpenAI-compatible and watsonx copy tests).

The God mode control stays first in the composer's right-hand group (Pradeep, 2026-11-16); the plan's
fidelity map now says so.

God mode's own project keeps loading at startup whenever the flag is on, so it always takes one of the
pool's eight slots, even if god mode is never entered (Pradeep, 2026-11-16): the God mode control can then
say at once whether god mode is set up.

## Live run after the review (2026-11-16)

Same scratch profile and projects as above, rebuilt from this worktree with the review fixes, driven over
CDP; window clicks through System Events.

| Check | Result |
|---|---|
| Stage on entry | Pass: up within 0.3 s with tiles and the saved exchange |
| Bar follows a growing draft (window unchanged) | Pass: six-line draft moved the composer top 776 → 701 and the Bar 706 → 631, 16 px above it (`review-bar-grown.png`) |
| Bar over Settings | Pass: centred on the whole window, 104 px above the bottom, not at the conversation's composer (`review-bar-settings.png`); no shadow backing there (only the conversation page draws one) |
| Esc with focus in the main window | Pass: a real click on the dimmed sidebar's search field, then Esc → god mode off, sidebar undimmed. Esc sent as CDP `rawKeyDown` (as a physical key arrives); CDP's plain `keyDown` does not reach `before-input-event`. A physical keypress was not possible (macOS refuses keystrokes from osascript without Accessibility permission) |
| Tile for a project that cannot open | Pass: `pradeep-site`'s folder swapped for a symlink → "Project folder is missing or its identity changed…" on the Stage, still there after three feed ticks, the window stayed on `crucible`, no native dialog; cleared by the next typed request |
| Typed request | Pass: Thinking, then the driver's answer |
| Enter with no provider → copy an OpenAI-compatible setup | Pass: `pradeep-site` set to OpenAI-compatible (local Ollama at `http://127.0.0.1:11434/v1`); Settings › God mode offered "Use pradeep-site's (openai_compatible · glm-4.7-flash:latest)"; the copy stored the Base URL in god mode's own secrets; god mode's backend started after a relaunch and answered a typed request through that provider |
| Enter with a paused driver | Pass: after the 300 s idle pause, entering showed "God mode is starting." at 0.3 s, then the earlier exchange at about 2 s once the driver was back |

Notes:
- A hidden app window runs no animation frames, so a page loaded behind another app does not measure its
  frame until it is shown again; read sizes only with the window in front (`front.mjs`).
- A missing project folder is recreated by that project's still-running backend as soon as it writes state,
  so "folder missing" needs the symlink swap to reproduce.
- **Driver finding (plan 3, not this change):** asked "which projects are open?" and "how many projects are
  open?" after an earlier status answer, the driver (local `glm-4.7-flash`) answered from its own earlier
  reply without calling `list_projects` (`turn-trace.json`: no tool events) and named `crucible` while only
  `pradeep-site` was loaded. The tiles were right.
- The pill reads "Listening" when this build has no voice helpers at all; the notice says voice is
  unavailable. Unchanged from the first run.
