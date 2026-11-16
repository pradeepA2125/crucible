# God Mode 5: Stage and Bar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** God mode by voice: the Stage takes the main area, shrinks to a floating bar when you open a project, keeps listening to the driver across project switches, and has its own Settings section and empty states.

**Architecture:** Switching projects reloads the main window's document (`main.ts` `attachProject` → `window.loadURL`), so nothing that lives in that document survives a switch, including a voice session. God mode therefore gets **its own document, `god-mode.html`, in a `WebContentsView` layered over the main window**. It owns the god mode voice session and draws both the Stage (bounds = the main area) and the Bar (bounds = a small rect above the composer). The main window keeps showing whatever project is open underneath and reports where its main area and composer are. The driver project's host is loaded without being selected and is never idle-paused while god mode is on. A main-process feed polls every open project's chats (no waking) and passes tiles, the project being discussed and the driver transcript to the overlay.

**Tech Stack:** Electron 45 main process (`WebContentsView`), React + Vite (`apps/vscode-extension/webview-ui`), Canvas 2D, vitest, zod.

**Spec:** `docs/superpowers/specs/2026-11-13-god-mode-design.md` ("The screen", "Starting from nothing", "The driver's own conversation", "Constraints", "Success"). **Design:** the approved mockup `/Users/pradeepkumar/projects/AI editor/.superpowers/brainstorm/48767-1794583404/content/god-mode-directions.html` (main checkout only, git-ignored): option A = Stage, option B = Bar. **UI rules:** `docs/design/desktop-2026-10-21/react-ui-guidelines.md`.

**Builds on:** plan 3 (`POST /v1/driver/thread`, the nine driver tools) and plan 4 (`DriverBridge`, `driverPort()`, the driver project in `<profile>/driver/God mode`).

## Global Constraints

- **The Stage and Bar match the mockup exactly** (Pradeep, 2026-11-15): layout, proportions, spacing, type sizes, colours, the wave's look and motion, the pill, the tiles, the bar. Where the mockup is silent, follow the UI guidelines and reuse existing tokens and components. Where the mockup and the guidelines conflict, **stop and ask Pradeep**; the four found so far are settled under "Decisions made with Pradeep". Any new one found while building is asked, not decided.
- Every mockup element is implemented as the fidelity map below says; reviewers check each row.
- God mode stays off unless the app is started with `CRUCIBLE_DESKTOP_GOD_MODE=1` (plan 4's flag). With it off: no composer control, no overlay, no Settings section, and the driver project is not loaded.
- Copy is exact: pill `God mode` · `Listening` / `Thinking` / `Speaking` · `Esc to leave`; speaker labels `You` / `Crucible`; tile states `Done`, `Working · <elapsed>`, `Needs you`; empty stage `Open a project to get started` with an `Open project` button; tile with no chats `No chats yet`; field placeholder `Type instead`.
- The driver's thread is never listed in the sidebar and the driver project is never listed in Projects.
- God mode never answers a card and adds no approval path (spec anti-goals). Clicking a tile only opens that project's chat.
- Reduced motion (`prefers-reduced-motion: reduce`): the wave is drawn once and held still, the stage glow does not drift, working dots do not pulse, words appear without animation.
- No colour values beyond the three named hues and the `--gm-*` mockup neutrals (decision 1). The three hues (blue, violet, ember) are added once to `styles/themes.css` per tone, with the values the accents already use, and the accent selectors read them.
- Backends never talk to each other; the overlay never receives a token. Every request to a project goes through that project host's own gate (plan 4).
- Tests: `npm run -w @crucible/desktop test`, `npm run -w @crucible/desktop typecheck`, `cd apps/vscode-extension/webview-ui && npx vitest run && npx tsc --noEmit`, `npm run -w crucible-vscode-extension typecheck`. The webview tests must also pass with `--maxWorkers=2` (desktop uses it).
- Each task ends with a commit step. Commit only after Pradeep says to commit for this plan; never push.

## Decisions made with Pradeep (mockup vs guidelines, 2026-11-15)

1. **Neutral colours: the mockup's values**, on the Stage and Bar only. They are defined once, per tone, as `--gm-*` custom properties in `godmode.css` (dark: page `#0f1013`, main `#1b1c21`, card `#202127`, card2 `#25262d`, border `#2a2b33`, border2 `#383a44`, t1 `#e9e9ee`, t2 `#a4a6b0`, t3 `#7d7f8a`, shadow `0 24px 70px -20px rgba(0,0,0,.78),0 2px 10px rgba(0,0,0,.45)`; light: main `#ffffff`, card `#ffffff`, card2 `#f4f4f7`, border `#e1e1e8`, border2 `#cfcfd8`, t1 `#1a1a1f`, t2 `#5c5d68`, t3 `#7b7c88`, shadow `0 24px 70px -20px rgba(0,0,0,.25),0 2px 10px rgba(0,0,0,.12)`; success/warning as the app's). Nothing outside `godmode.css` reads them. This is a named exception to the guidelines' "no parallel palette", like the spec's gradient exception; the app-wide refresh may later adopt these tones.
2. **Tile radius 12px** as drawn.
3. **Keep the app's real sidebar**: the Stage dims it to `opacity: .42` (0.6s transition), still usable; in the Bar the discussed project's row in Projects gets the mockup's `.row.on` (violet 14% background, primary text).
4. **Always hands-free**: god mode ignores a saved push-to-talk preference; `Type instead` covers a noisy room. No mute or hold controls on the Stage.

High contrast (`data-theme="hc"`) is not in the mockup: there the Stage and Bar fall back to the app's semantic tokens.

## Fidelity map (mockup → implementation)

All values are the mockup's; mockup names like `--card`, `--border2`, `--t3` mean the `--gm-*` property of the same name (decision 1). `G-` classes live in `webview-ui/src/godmode/godmode.css`. Type sizes are written as `calc(var(--fs-base) * N / 13)` so they equal the mockup's px at the default 13px and follow the user's font size.

| Mockup element | Mockup values | Implementation |
|---|---|---|
| Stage container `.stage` | fills main panel; column; centred; `overflow:hidden` | `GodModeStage` root `.G-stage`; overlay bounds = main area rect (Task 4) |
| Stage glow `.stage::before` | three radial gradients (blue 30%/50%, violet 52%/44%, ember 74%/52% at 70% of tint), inset `-20% -10% 30% -10%`, `blur(30px)`, `drift 14s ease-in-out infinite alternate` to `translate3d(3%,4%,0) scale(1.06)`; `--tint` .16 dark / .10 light | `.G-stage::before`, hues from `--hue-blue/violet/ember`; no animation under reduced motion |
| Pill `.pill` | `margin-top:18px`; padding `5px 6px 5px 12px`; radius 999; border `--border2`; bg card 70% + backdrop blur; gap 8 | `.G-pill` (`role="status"` on the phase) |
| Pill title `b` | `God mode`, 600, `letter-spacing:.02em`, `--t1` | text |
| Pill phase `.phase` | `--t3`, `min-width:62px` | `Listening` / `Thinking` / `Speaking` from `stagePhase()` (Task 3) |
| Pill key `kbd` | `Esc to leave`, 11px, border `--border2`, radius 999, padding `1px 8px`, `--t3` | `<kbd>`; Esc anywhere in the document leaves |
| Wave `#a-wave` | `width:100%`, `height:190px`, `margin-top:26px`, 5 layers | `<canvas class="G-wave">` drawn by `drawWave` (Task 2) |
| Wave stroke | linear gradient x 15%→85%, stops blue/violet/ember; `lineCap round`; layer alpha `0.9 − k·0.62`; width `(h>60?2.4:1.6) − k·1.1`; window `sin(πu)^2.2`; three-sine formula; jitter 1 (you) / 0.45 | `drawWave` ports the formula verbatim |
| Wave motion | amp eases `+= (target + wobble·target − amp)·0.09`; targets you 0.95, Crucible 0.6, thinking 0.1, idle 0.06, after a line 0.12; wobble `0.25·sin(ms/90)·sin(ms/370)` (you) else `0.06·sin(ms/400)` | `stepAmplitude`, `WAVE_TARGET` (Task 2) |
| Transcript `.say` | `width:min(680px,86%)`, centred, `min-height:118px` | `.G-say` |
| Previous line `.prev` | 13px, `--t3`, one line, ellipsis, `min-height:20px`, opacity transition .4s; text `You: …` / `Crucible: …` | `.G-prev` |
| Speaker `.who` | 11px, `letter-spacing:.08em`, uppercase, `--t3`, margin `8px 0 4px`; Crucible: gradient text blue→violet→ember | `.G-who`, `.G-who.is-crucible` |
| Line `.line` | 23px, line-height 1.32, 500, `letter-spacing:-.015em`; each word a span, `word .35s ease forwards` from `opacity 0, translateY(5px), blur(3px)`, `margin-right:.26em` | `.G-line` with `AnimatedWords` (Task 3); no animation under reduced motion |
| Tiles `.tiles` | `margin-top:auto`; padding `0 22px 22px`; grid 3 equal columns; gap 12 | `.G-tiles`; mockup is silent beyond 3 projects and at narrow widths: 3 per row, wrapping to more rows; one column below 520px |
| Tile `.tile` | border `--border`; bg card 82% + `blur(14px)`; radius 12px (decision 2); padding `11px 13px`; transitions .35s | `GodModeTile` as a `<button>` |
| Tile title `h4` | 13px 600; dot + name; state `small` right-aligned 11px `--t3` | name with `min-width:0` ellipsis |
| Tile line `p` | 12px `--t2`, margin-top 5, one line ellipsis | `tile.line` |
| Tile lifted `.tile.on` | border violet 65%; `translateY(-3px)`; bg card; shadow `0 10px 30px -14px` violet 70% + inset highlight | `.is-discussed` |
| Dots `.dot` | 7px round; done `--success`, need `--warning`, work `--blue` + `pulse 1.4s` (opacity .35, scale .8) | `.G-dot[data-state]`; mockup is silent on failed, paused, empty: failed `--danger`, others `--t3` |
| Bar `.island` | `bottom:104px` in main (16px above the composer); centred; `width:min(560px,84%)`; gap 12; padding `9px 14px 9px 10px`; radius 999; bg card 78% + `blur(18px) saturate(1.3)`; border `--border2`; `--shadow` + inset highlight | `GodModeBar`; overlay bounds = `godModeBounds("bar", frame)` (Task 4), whole bar is one button "Show God mode" |
| Bar wave `#b-wave` | 92×34, 3 layers | same `drawWave` |
| Bar text `.itext` | `.who` 10px; line 13px, one line, ellipsis at the start (`direction:rtl` + `<bdi>`) so the newest words show | `.G-bar-text` |
| Bar dots `.idots` | gap 6, `padding-left:10px`, `border-left:1px solid --border`; dots 9px; `.on` scale 1.35 + `0 0 0 3px` violet 35% | one dot per project, `aria-hidden`, with an sr-only list of states |
| Sidebar during Stage | `opacity:.42`, transition .6s | decision 3 |
| Discussed row in Bar | `.row.on` violet 14% bg, `--t1` | decision 3 |
| Composer `◉ God mode` | first of the right-hand group, after the spacer (the mockup's "last item" has no model menu, meter or Send; Pradeep chose first, 2026-11-16) | `GodModeControl` in `InputArea` (Task 6) |
| Light tone | the mockup's `[data-tone=light]` values | same classes under `[data-tone="light"]` |

Not in the mockup, built to the guidelines: the `Type instead` field (Task 3), earlier exchange on scroll (Task 3), the empty states (Task 3), the Settings section (Task 7).

## Not in this plan

- Announcements (plan 6) and cross-chat injection evals (plan 7).
- Opening a project folder by voice: the driver has no tool for it (plan 3's nine tools). The empty Stage's `Open project` button and the sidebar cover it; a driver tool can follow with plan 6.
- The status board in the voice front-man's context (spec: plain status questions without an agent turn). The tiles show status; the spoken answer still goes through the driver turn.

## File structure

| File | Responsibility |
|---|---|
| `apps/desktop/src/god-mode-protocol.ts` (new) | zod schemas for overlay ↔ main messages; shared types `ProjectFeed`, `FeedThread`, `GodModeFrame` |
| `apps/desktop/src/god-mode-view.ts` (new) | `GodModeView`: the overlay `WebContentsView`, its mode, bounds, sender checks, theme |
| `apps/desktop/src/driver/feed.ts` (new) | `GodModeFeed`: per-project chat polling without waking, discussed project from bridge ops |
| `apps/desktop/src/voice/owner.ts` (new) | `VoiceOwnership`: which document owns the one voice session; view changes end only view sessions |
| `apps/desktop/src/main.ts`, `host.ts`, `project-pool.ts`, `preload.ts`, `security.ts`, `driver/wiring.ts` | wiring, `loadHost`, driver voice thread, pool exemption, overlay voice bridge |
| `apps/vscode-extension/webview-ui/god-mode.html` + `vite.config.ts` input | the overlay document |
| `webview-ui/src/godmode/{main.tsx,GodModeApp.tsx,GodModeStage.tsx,GodModeBar.tsx,GodModeTile.tsx,AnimatedWords.tsx,godmode.css}` | overlay UI |
| `webview-ui/src/godmode/{tiles.ts,wave.ts,stageText.ts,godModeClient.ts,useGodModeVoice.ts}` | pure models, wave drawing, IPC client, the driver-bound voice session |
| `webview-ui/src/components/godmode/{GodModeContext.ts,GodModeControl.tsx}` | composer control (shared component tree, desktop-only via context) |
| `webview-ui/src/settings/sections/GodModeSection.tsx` | Settings › God mode |
| `webview-ui/src/styles/themes.css` | `--hue-blue`, `--hue-violet`, `--hue-ember` per tone |

## Overlay protocol

Main → overlay (`CHANNEL.event`, same envelope as `LifecycleWindow`):

| `type` | Payload |
|---|---|
| `godMode/state` | `{ mode: "stage" \| "bar", driverThreadId: string \| null, unavailable: string, projects: ProjectFeed[], discussed: string \| null, canOpenProject: boolean }` |
| `godMode/history` | `{ messages: Array<{ id: string; role: "user" \| "agent"; text: string }>, nextBefore: number \| null }` (oldest first) |
| `godMode/typed` | `{ requestId: string, ok: boolean, error?: string }` |
| `themeChanged` | as `themeMessage()` |

Overlay → main (`CHANNEL.command`): `godMode/ready`, `godMode/expand`, `godMode/leave`, `godMode/openTile {projectId}`, `godMode/openProjectPicker`, `godMode/openSettings`, `godMode/history {before: number | null}`, `godMode/type {requestId, text}` (only when no voice session runs; with a session the overlay uses the voice bridge's `submitText`).

`ProjectFeed = { id, name, paused: boolean, readOnly: string, threads: FeedThread[] | null }` (`null` = never seen). `FeedThread = { threadId, title, turnActive, pendingGates, gateKinds: string[], turnStartedAt: string | null, doing: string, lastTurn: { outcome: "completed" | "failed" | "stopped" | "provider_stopped", endedAt: string } | null, updatedAt: string }`, read from plan 2's `GET /v1/chat/threads` fields.

Main window → main (existing `CHANNEL.command`): `desktop/godModeEnter`, `desktop/godModeFrame {main: Rect, composerTop: number | null}`. Main → main window: `desktop/godMode {mode: "off" | "stage" | "bar", discussed: string | null, available: boolean, reason: string}`.

## Review Focus

1. **Opening a project while the Bar listens.** The main window reloads; the god mode session must keep running, the composer's Voice control in the new view must be disabled ("God mode is listening."), and the Bar must move to the new composer once the frame arrives. Test in Task 5 (ownership) and Task 6 (control).
2. **The driver backend is not ready** (no runtime, no provider, starting, restarted mid-session). Entering shows the reason instead of a silent Stage; a restart ends the session with one sentence on the Stage, and the tiles keep updating. Tests in Task 5 and Task 7.
3. **Resizing, hiding the sidebar, or a narrow window** while Stage or Bar is up. Bounds follow the last frame; the Bar never overlaps the composer; tiles wrap; no horizontal overflow. Test `godModeBounds` in Task 4; checked live in Task 8.
4. **A tile for a project that cannot open** (missing folder, removed from Recents, not set up). The Stage stays, says why in one sentence, and does not switch the main window. Test in Task 4.
5. **Leaving (Esc) while Crucible speaks or a driven send is in flight.** Speech stops and the session ends; the send already accepted by the project is not cancelled; the sidebar undims and Voice works again in the composer. Test in Task 5; Esc inside `Type instead` also leaves (Task 3).

---

### Task 1: Tile model and stage text (pure)

**Files:**
- Create: `apps/desktop/src/god-mode-protocol.ts`
- Create: `apps/vscode-extension/webview-ui/src/godmode/tiles.ts`, `stageText.ts`
- Test: `webview-ui/src/godmode/tiles.test.ts`, `stageText.test.ts`

**Interfaces:**
- Produces: `ProjectFeed`, `FeedThread`, `GodModeFrame`, `Rect` types and zod `godModeCommand` in `god-mode-protocol.ts` (webview imports types only, as `DesktopApp.tsx` does for `layout.ts`).
- Produces: `projectTile(feed: ProjectFeed, now: number): Tile` with `Tile = { id; name; state: "done" | "working" | "needs" | "failed" | "idle" | "empty" | "paused" | "unknown"; label: string; line: string; threadId: string | null }`; `formatElapsed(ms: number): string`; `discussedProject(line: string, projects: Array<{id: string; name: string}>, fallback: string | null): string | null`; `stagePhase(state: VoiceSessionState, replying: boolean): "Listening" | "Thinking" | "Speaking"`; `splitSentences(text: string): string[]`.

- [ ] **Step 1: Write failing tests** (`tiles.test.ts`):
  - `needs you wins`: a feed with one running thread and one thread with `pendingGates: 1, gateKinds: ["command"]` → `state: "needs"`, `label: "Needs you"`, `line: "Waiting on a command card"`, `threadId` of the gated thread.
  - `working shows elapsed and doing`: `turnStartedAt` 125 s before `now`, `doing: "Running tests"` → `label: "Working · 2m"`, `line: "Running tests"`; empty `doing` falls back to the thread title.
  - `done from the newest completed turn`: newest `lastTurn.outcome: "completed"` → `label: "Done"`, `line` = that thread's title.
  - `failed`: newest outcome `failed` or `provider_stopped` → `state: "failed"`, `label: "Failed"`; `stopped` reads as `Done`'s sibling `idle` with label `Stopped`.
  - `no chats`: `threads: []` → `state: "empty"`, `line: "No chats yet"`, `label: ""`.
  - `paused never seen`: `paused: true, threads: null` → `state: "paused"`, `label: "Paused"`, `line: "Not checked yet"`.
  - `read only`: `readOnly: "beta is not trusted yet; …"` keeps the computed state and sets `line` to that sentence only when the state would otherwise be `idle`/`empty`.
  - `formatElapsed`: 45 000 → `"45s"`, 125 000 → `"2m"`, 3 900 000 → `"1h 5m"`.
  - `discussedProject`: `"In pradeep-site, the hero…"` with projects `pradeep-site`, `crucible` → `pradeep-site`'s id; case-insensitive whole-word (`"crucibles"` does not match `crucible`); no match → `fallback`.
- [ ] **Step 2: `stageText.test.ts`**: `stagePhase` → `Listening` when capturing or idle, `Thinking` when `deciding` or `pending > 0` and not speaking, `Speaking` when `speaking`; `splitSentences("Done. Next one? Yes!")` → three sentences, keeps trailing text without a stop.
- [ ] **Step 3: Run** `cd apps/vscode-extension/webview-ui && npx vitest run src/godmode` → FAIL (modules missing).
- [ ] **Step 4: Implement** both files and the protocol types. Gate-kind wording: `command` → "a command card", `edit` → "an edit card", `mcp_tool` → "a tool card", `clarify` → "a question", `mode` → "a plan choice", `team_plan` → "a team plan", anything else → "a card".
- [ ] **Step 5: Run** the tests → PASS; `npx tsc --noEmit` clean.
- [ ] **Step 6: Commit** `feat(god-mode): tile model and stage text`.

### Task 2: The wave

**Files:**
- Modify: `webview-ui/src/styles/themes.css` (add `--hue-blue`, `--hue-violet`, `--hue-ember` for dark and light with the existing accent values; the six `[data-accent]` rules read them; `hc` keeps its own accent and uses `--accent` for all three hues)
- Create: `webview-ui/src/godmode/wave.ts`, `useWave.ts`
- Test: `webview-ui/src/godmode/wave.test.ts`

**Interfaces:**
- Produces: `type WaveMode = "you" | "crucible" | "thinking" | "idle" | "settle"`; `WAVE_TARGET: Record<WaveMode, number>` = `{ you: 0.95, crucible: 0.6, thinking: 0.1, idle: 0.06, settle: 0.12 }`; `stepAmplitude(amp: number, mode: WaveMode, ms: number): number`; `wavePoints(w: number, h: number, layer: number, layers: number, amp: number, jitter: number, t: number): Array<[number, number]>`; `drawWave(g: CanvasRenderingContext2D, size: {w: number; h: number; dpr: number}, hues: {blue: string; violet: string; ember: string}, layers: number, amp: number, mode: WaveMode, t: number): void`; `useWave(canvas: RefObject<HTMLCanvasElement>, layers: number, mode: WaveMode): void` (rAF loop; under reduced motion draws one frame at `t = 1` and redraws only on resize or theme change).

- [ ] **Step 1: Failing tests:** `stepAmplitude` converges towards `WAVE_TARGET[mode]` (0.1 → within 0.05 of 0.95 after 60 steps of `you`); `wavePoints` endpoints sit on `h/2` (the window is 0 at u=0 and u=1); x step is 3px; `jitter` is 1 for `you` and 0.45 otherwise through `drawWave` (spy on `lineTo` count = `floor(w/3)` per layer); the theme test (`styles` existing theme tests) asserts `--hue-*` exist for both tones and equal the blue/violet/ember accent values.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `wavePoints`/`drawWave` as the mockup's `draw()` and `stepAmplitude` as its `frame()` (formulas in the fidelity map). Hues come from `getComputedStyle` on `--hue-*`, re-read on `themeChanged`.
- [ ] **Step 4: Run** → PASS, typecheck clean.
- [ ] **Step 5: Commit** `feat(god-mode): the stage wave`.

### Task 3: Stage and Bar components

**Files:**
- Create: `webview-ui/src/godmode/{GodModeStage.tsx,GodModeBar.tsx,GodModeTile.tsx,AnimatedWords.tsx,godmode.css}`
- Test: `webview-ui/src/godmode/GodModeStage.test.tsx`, `GodModeBar.test.tsx`

**Interfaces:**
- Consumes: Task 1 `Tile`, `projectTile`, `discussedProject`, `stagePhase`; Task 2 `useWave`.
- Produces: `GodModeStage(props: StageProps)` and `GodModeBar(props: BarProps)` with `StageProps = { phase: "Listening" | "Thinking" | "Speaking"; speaker: "you" | "crucible" | null; line: string; previous: string; tiles: Tile[]; discussed: string | null; waveMode: WaveMode; history: HistoryLine[]; canLoadMore: boolean; notice: string; empty: boolean; voiceActive: boolean; onLoadMore(): void; onType(text: string): Promise<void>; onOpenTile(id: string): void; onOpenProject(): void; onLeave(): void }` and `BarProps = { speaker; line; tiles; discussed; waveMode; onExpand(): void }`. `HistoryLine = { id: string; speaker: "you" | "crucible"; text: string }`.

- [ ] **Step 1: Failing tests** (Testing Library, like `VoiceLiveLines.test.tsx`):
  - pill shows `God mode`, the phase, and `Esc to leave`; the phase element has `role="status"`.
  - speaker label `You` / `Crucible`; `Crucible` has class `is-crucible`; previous line text rendered.
  - line words render as spans with class `G-word` (animated) normally, and as plain text when `matchMedia('(prefers-reduced-motion: reduce)')` matches.
  - one tile per `Tile`, as buttons named `<name>, <label>`; the `discussed` one has `is-discussed`; click calls `onOpenTile(id)`.
  - `empty: true` → no tiles, text `Open a project to get started`, a `BtnPrimary` `Open project` calling `onOpenProject`.
  - `Type instead` field (`aria-label="Type instead"`, existing input surface classes): Enter submits trimmed text via `onType`, clears on success, keeps the text and shows the error on rejection; empty input sends nothing.
  - Escape anywhere, including inside the field, calls `onLeave` once.
  - scrolling the transcript region to its top calls `onLoadMore` when `canLoadMore`; history lines render above the previous line as `You: …` / `Crucible: …` in the previous-line style.
  - `notice` renders under the line as a `role="status"` sentence (driver not ready, voice unavailable, a tile that could not open).
  - Bar: one button `Show God mode` calling `onExpand`; who label, one line, one dot per tile with the discussed one `is-on`; an sr-only list names each project's state.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** to the fidelity map. `AnimatedWords` keys words by index so streamed words already shown never re-animate. The transcript region is the only scroller; it starts scrolled to the bottom and stays there while new words arrive unless the user scrolled up. The `Type instead` field sits between `.G-say` and `.G-tiles`, `width:min(680px,86%)`, using the composer's input surface tokens (`--surface-2`, `--border`, `--r-control`, `--focus-ring`).
- [ ] **Step 4: Run** → PASS; typecheck clean.
- [ ] **Step 5: Commit** `feat(god-mode): stage and bar components`.

### Task 4: The overlay view and its document

**Files:**
- Create: `apps/desktop/src/god-mode-view.ts`; `webview-ui/god-mode.html`; `webview-ui/src/godmode/{main.tsx,GodModeApp.tsx,godModeClient.ts}`
- Modify: `webview-ui/vite.config.ts` (input `godMode`), `apps/desktop/build.mjs` (copy check), `apps/desktop/src/security.ts` (`DOCUMENTS` gains `/god-mode.html`), `apps/desktop/src/preload.ts` (`crucibleVoice` also for `/god-mode.html`)
- Test: `apps/desktop/test/god-mode-view.test.ts`, `webview-ui/src/godmode/GodModeApp.test.tsx`

**Interfaces:**
- Consumes: Task 1 protocol; Task 3 components.
- Produces: `godModeBounds(mode: "stage" | "bar", frame: GodModeFrame, window: {width: number; height: number}): Rect`; `class GodModeView { constructor(ports: { create(): OverlayNative; attach(view: OverlayNative): void; detach(view: OverlayNative): void; theme(): Record<string, unknown>; command(type: string, payload: Record<string, unknown>): Promise<void> }); mode(): "off" | "stage" | "bar"; show(mode: "stage" | "bar"): Promise<void>; hide(): void; frame(frame: GodModeFrame, window: {width: number; height: number}): void; post(payload: Record<string, unknown>): void; owns(webContentsId: number): boolean; handle(event, raw): Promise<{ error?: string }>; contentsId(): number | undefined; broadcastTheme(): void }`. `OverlayNative` is the narrow port of `WebContentsView` used (`webContents.{id, mainFrame, send, focus, loadURL}`, `setBounds`, `setBackgroundColor`).

- [ ] **Step 1: Failing tests** (`god-mode-view.test.ts`, fakes in the style of `lifecycle-window.test.ts`):
  - `godModeBounds("stage", …)` = the main rect.
  - `godModeBounds("bar", …)`: width `min(560, 0.84·main.width)`, height 54 (9px padding ×2 + 34px wave + 1px border ×2), centred on the main rect, bottom edge 16px above `composerTop`; with `composerTop: null` the bottom edge is 104px above the main rect's bottom (the mockup's `bottom:104px`); never outside the window.
  - `show("stage")` creates once, loads `app://app/god-mode.html`, sets a transparent background, attaches, focuses; `show("bar")` only rebounds; `hide()` detaches and destroys; a second `show` after `hide` creates a fresh view.
  - `handle` refuses a sender that is not the overlay's main frame or not `/god-mode.html` ("This document only controls God mode."), and forwards the eight commands of the protocol to `ports.command`; an unknown type is refused.
  - `godMode/openTile` for a project the command port rejects posts `godMode/state` unchanged plus the rejection as `notice` (Review Focus 4) — asserted through a fake port.
- [ ] **Step 2: `GodModeApp.test.tsx`**: with a fake bridge, a `godMode/state` message renders the Stage or the Bar by `mode`; `onLeave` posts `godMode/leave`; tile click posts `godMode/openTile`; with no voice session, typing posts `godMode/type` and shows the returned error.
- [ ] **Step 3: Run** both → FAIL.
- [ ] **Step 4: Implement.** `GodModeView` mirrors `LifecycleWindow`: own `BridgeContext`, `parseEnvelope`, `assertSender`, own sequence. In `main.ts` create it only when god mode is enabled, with `create: () => new WebContentsView({ webPreferences: <same as the main window's> })`, `attach/detach` through `window.contentView.addChildView/removeChildView`; extend the permission check so the microphone is allowed for `godModeView.contentsId()` as for the main window; `broadcastTheme` joins `postTheme()`; bounds are recomputed on window `resize` from the last frame.
- [ ] **Step 5: Run** desktop and webview tests → PASS; typecheck both packages.
- [ ] **Step 6: Commit** `feat(desktop): god mode overlay view`.

### Task 5: Driver host, voice bound to the driver, and the feed

**Files:**
- Create: `apps/desktop/src/voice/owner.ts`, `apps/desktop/src/driver/feed.ts`, `webview-ui/src/godmode/useGodModeVoice.ts`
- Modify: `apps/desktop/src/main.ts` (extract `loadHost(entry)` from `openProject`; enter/leave; voice ownership; feed timer), `host.ts` (`driverThreadId()`, `driverVoiceThread()`), `project-pool.ts` (`keep(id, on)`), `driver/wiring.ts` (op observer), `webview-ui/src/desktop/voice/voiceSession.ts` (a `spoken(utteranceId, text)` callback from the host's `speaking` event)
- Test: `apps/desktop/test/voice-owner.test.ts`, `driver-feed.test.ts`, `project-pool.test.ts`, `project-host.test.ts`; `webview-ui/src/godmode/useGodModeVoice.test.tsx`

**Interfaces:**
- Consumes: plan 3 `POST /v1/driver/thread` → `{thread_id}`; plan 4 `DriverProject.request`, `running()`, `facts()`; `VoiceThread` (`voice/host.ts`).
- Produces: `class VoiceOwnership { claim(scope: "view" | "godMode", contentsId: number): void; owner(): { scope: "view" | "godMode"; contentsId: number } | undefined; endView(reason: string, end: (reason: string) => void): void; release(): void }`; `ProjectPool.keep(id: string, on: boolean): void` (a kept slot is polled but never idle-paused or paused for install without an error naming it); host `driverThreadId(): Promise<string>` (cached per backend generation) and `driverVoiceThread(): Promise<VoiceThread>` (current while the driver backend generation is unchanged, independent of what the window shows; `sendIdle` streams `client.sendChatMessage(threadId, …)` chunks to the hooks); `class GodModeFeed { constructor(deps: { projects(): DriverProject[]; now(): number }); poll(): Promise<ProjectFeed[]>; noteOp(op: string, args: Record<string, unknown>): void; discussed(): string | null; reset(): void }`; `useGodModeVoice({ bridge, threadId }): VoiceComposerModel & { spoken: { id: string; text: string } | null }` (starts hands-free, never ends on identity changes, `submitText` as today).

- [ ] **Step 1: Failing tests:**
  - `voice-owner.test.ts`: `endView` ends a `view` session and leaves a `godMode` session running (Review Focus 1); after `claim("godMode")` a later view start is refused with "God mode is listening. Leave God mode to use voice here."; `release` clears.
  - `driver-feed.test.ts`: `poll` requests `GET /v1/chat/threads?workspace=<root>&limit=50` only for `running()` projects, never calls `wake`; a paused project returns its last threads (or `null` if never seen) with `paused: true`; a failing request keeps the last threads; `readOnly` comes from `facts()` admission reason; the driver project is excluded; `noteOp("send_to_chat", {project: "p1"})` → `discussed() === "p1"`, ops without a project leave it unchanged, `reset` clears.
  - `project-pool.test.ts`: a kept idle background project is not paused after 300 s; `keep(id, false)` restores normal pausing; `pauseIdleForInstall` throws "God mode is running. Leave God mode before installing." for a kept slot.
  - `project-host.test.ts`: `driverThreadId` posts `/v1/driver/thread` once per backend generation; `driverVoiceThread().current()` stays true when the window shows another project and turns false after the driver backend restarts (Review Focus 2).
  - `useGodModeVoice.test.tsx`: re-rendering with a new window project does not end the session; `spoken` follows the `speaking` events; push-to-talk preference is ignored (decision 4).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
  - `loadHost(entry)` holds the host construction now inside `openProject` (no behaviour change; existing host tests are the regression guard). The driver host is loaded with `loadHost` at startup when god mode is on, added to the pool, kept (`keep(id, true)` while god mode is entered), started with `host.start()` without selection. Its `showChat` never navigates the main window; its `showSetup` selects it with the `setup` document (the only way the driver project appears in the main window).
  - `publishProjects` drops the driver project; plan 4's "cannot be removed while god mode is on" stays.
  - Enter (`desktop/godModeEnter`): if the driver is not set up, open Settings › God mode instead (Task 7); else `godModeView.show("stage")`, post `desktop/godMode` to the main window, start the feed timer (2 s while the overlay shows), post `godMode/state`. Leave: end the god mode voice session, `keep(driver, false)`, `hide()`, stop the timer, `feed.reset()`, post `desktop/godMode {mode: "off"}`.
  - `VOICE_REQUEST`: the sender may be the main window (scope `view`) or the overlay (scope `godMode`); a `start` from the overlay resolves its thread with `driverVoiceThread()` and refuses any `threadId` other than `driverThreadId()`; `VOICE_EVENT`s go to the owner's webContents. The two `voice?.end(...)` calls on thread and project change become `ownership.endView(...)`.
  - The bridge's `handle` reports each op to `feed.noteOp` through `driver/wiring.ts`; `open_chat` also switches the overlay to the Bar.
  - `godMode/openTile {projectId}`: the thread to open is the tile's `threadId` from the latest feed (needs you, else working, else newest); `selectRecent(projectId, threadId)`, then `show("bar")`. If it throws, stay on the Stage and post the error sentence as `notice`.
  - `godMode/type` without a session: `driverVoiceThread().sendIdle(text, undefined, hooks)` if the driver is idle, else `submit` a `steer`; the reply text streams to the overlay as `godMode/history` updates.
- [ ] **Step 4: Run** desktop + webview tests → PASS; typecheck.
- [ ] **Step 5: Commit** in two commits: `refactor(desktop): load a project host without selecting it` (only `loadHost`), then `feat(desktop): god mode voice and feed`.

### Task 6: Main window integration

**Files:**
- Create: `webview-ui/src/components/godmode/{GodModeContext.ts,GodModeControl.tsx}`
- Modify: `webview-ui/src/components/InputArea.tsx` (render the control last in the bottom row when the context exists), `components/voice/VoiceControl.tsx` (disabled with reason while god mode is active), `webview-ui/src/desktop/{DesktopApp.tsx,Projects.tsx,DesktopWelcome.tsx,CommandPalette items,desktop.css}`
- Test: `webview-ui/src/components/godmode/GodModeControl.test.tsx`, `desktop/DesktopApp` god mode test (new file `desktop/godModeShell.test.tsx`)

**Interfaces:**
- Consumes: `desktop/godMode` message (protocol section).
- Produces: `GodModeContext: React.Context<GodModeModel | undefined>` with `GodModeModel = { mode: "off" | "stage" | "bar"; available: boolean; reason: string; discussed: string | null; enter(): void }`; `useGodModeFrame(main: RefObject<HTMLElement>, composer: () => HTMLElement | null): void` posting `desktop/godModeFrame` on ResizeObserver and window resize, at most once per animation frame.

- [ ] **Step 1: Failing tests:**
  - control renders `God mode` with the mockup's `◉` glyph as an icon (`Icon` `spark` or a new `target` glyph only if `Icon` lacks one) in the composer's chip style; unavailable → `aria-describedby` reason and click posts `openSettings` with `section: "godMode"`; available → `desktop/godModeEnter`.
  - `VoiceControl` with god mode active is disabled with the reason `God mode is listening.`
  - shell: `desktop/godMode {mode: "stage"}` adds `is-dimmed` to the sidebar (opacity .42, transition .6s, still clickable); `bar` removes it and marks the discussed project's row `is-discussed`; `off` clears both; a frame message is posted after mount and on resize.
  - welcome page and palette offer `God mode` when available.
  - with no context (VS Code) the composer renders exactly as before (existing `InputArea.test.tsx` snapshot-free assertions stay green).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS; typecheck.
- [ ] **Step 5: Commit** `feat(desktop): god mode control and shell states`.

### Task 7: Settings › God mode and "Starting from nothing"

**Files:**
- Create: `webview-ui/src/settings/sections/GodModeSection.tsx`
- Modify: `settings/sections/meta.ts` (`"godMode"` id, desktop-only, after `voice`), `settings/SettingsApp.tsx`, `apps/desktop/src/main.ts` (settings messages), `apps/desktop/src/host.ts` (`providerSetup()`, `adoptProvider(settings)`)
- Test: `settings/sections/GodModeSection.test.tsx`, `apps/desktop/test/project-host.test.ts` (copy)

**Interfaces:**
- Produces: messages `desktop/godModeSettingsRead` → `desktop/godModeSettings { enabled: boolean; runtime: boolean; provider: { backend: string; model: string } | null; copyFrom: { projectId: string; name: string; backend: string; model: string } | null; error: string }`, `desktop/godModeCopySetup { projectId }`, `desktop/godModeOpenSetup`; host `providerSetup(): Promise<{ backend: string; model: string; apiKey?: string; registration: Record<string, string> } | undefined>` and `adoptProvider(setup): Promise<void>` (saves via `runtime.saveProvider` and restarts the driver backend).

- [ ] **Step 1: Failing tests:**
  - copy carries backend, model, API key and `CRUCIBLE_CHATGPT_REGISTRATION` / `CRUCIBLE_CLAUDE_REGISTRATION` only; never `CRUCIBLE_MCP_SECRETS`, shell policy or other env; it runs only on the user's click (`desktop/godModeCopySetup`), never on enter.
  - section states, using `SectionHeader`, `CardShell`, `BtnPrimary`/`BtnGhost`: runtime missing → "Install the runtime first." + `Run Setup`; no provider + current project set up → "God mode uses its own provider. Use <name>'s (<backend> · <model>)?" + `Use <name>'s setup` and `Choose another…`; no provider and nothing to copy → `Choose a provider…` (opens the driver's Setup); set up → provider line + `Change…`.
  - start-from-nothing on the Stage: no projects → `empty`; projects but no chats → each tile `No chats yet`; voice status unavailable → Stage still opens, notice "Voice is unavailable here: <reason>. Type instead.", the field works; voice model missing → the existing download line appears as the notice and the session starts after it.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS; typecheck.
- [ ] **Step 5: Commit** `feat(desktop): god mode settings and empty states`.

### Task 8: Live verification and docs

**Files:**
- Create: `docs/superpowers/evals/2026-11-15-god-mode-plan-5-live.md`, screenshots under `docs/superpowers/evals/god-mode-plan-5/`
- Modify: `CLAUDE.md` ("Stage and bar (god mode plan 5)" subsection under the god mode sections)

- [ ] **Step 1:** Build: `npm run -w @crucible/editor-client build`, `cd apps/vscode-extension/webview-ui && npx vite build`, `npm run -w @crucible/desktop build` (this worktree's own renderer, no symlinks).
- [ ] **Step 2:** Launch the dev app per the recipe (scratch profile, `CRUCIBLE_DESKTOP_GOD_MODE=1`, three test projects, a free CDP port) and drive it over CDP.
- [ ] **Step 3:** Run the spec's Success conversation: status question, one instruction to one project, hear it finish (announcement is plan 6: check the tile turns `Done` instead); click a tile → Bar listening on that project's chat; open another project from the sidebar → Bar keeps listening; click the Bar → Stage; Esc → off, composer Voice works.
- [ ] **Step 4:** Screenshots of Stage and Bar in Dark and Light, at 1280×800 and at the narrowest window (720 wide), each next to the mockup opened in a browser at the same size and tone (option A for the Stage, option B for the Bar). Also: reduced motion on, keyboard focus on a tile and on `Type instead`, empty Stage, Settings › God mode.
- [ ] **Step 5:** Record results, every deviation from the mockup found and how it was resolved, in the eval file; add the CLAUDE.md subsection.
- [ ] **Step 6: Commit** `docs(god-mode): plan 5 live run`.
