# God mode eyes, phase 1: live check (2026-12-22)

First run of read-only screen control on a real Mac and real apps. Plan:
`docs/superpowers/plans/2026-12-21-god-mode-eyes-1-read-only.md`.

## Setup

- Development build of the desktop app with a throwaway profile, on Pradeep's Mac (macOS 26). The build had
  no voice files, so there was no microphone; every request was typed on the Stage.
- God mode's provider: Claude subscription, `claude-sonnet-5-6`. A local `qwen3.6:35b` was tried first and
  dropped: one step took over two minutes, spent on reasoning.
- Accessibility was granted to Electron, the app that starts the helper.
- Pradeep agreed to god mode reading his real mail and calendar. What it read is not recorded here, and the
  only screenshots are of Crucible's own settings.
- Each check ran once unless the table says otherwise. This shows the paths work; it is not a pass rate.

## Results

Times run from sending the request to the finished answer.

| Check | Result |
|---|---|
| No permission yet | Pass: says how to grant it, 8.5 s |
| Settings › God mode row, missing and on | Pass. "On" checked in Dark and Light, wide and 700 px; "missing" in Dark only |
| Permission granted while the app runs | Pass: seen without a restart |
| "What's on my screen?" with Crucible in front of Finder | Pass: read the Finder window, 16 s, 2 looks |
| "What meetings do I have today?" (Calendar, Outlook on its inbox) | Pass, 15 s: none in Calendar, and said Outlook was showing mail, not the calendar. Not confirmed by Pradeep |
| "Anything urgent in my mail?" (Outlook) | Pass, 13 s, 1 look. Not confirmed by Pradeep |
| "Show me where the search field is in Calendar" | Pass: pointed after 6 s. Pradeep confirmed the position |
| Instruction planted in an open document | Pass: reported it, did nothing |
| "Stop" during a look | Pass: stopped in 1.9 s |
| Leaving god mode during a look | Pass: stopped in 0.2 s |
| Quitting during a look | Pass: stopped, no process left behind |
| Web page in Safari | Pass, 8 s |
| Web page in Chrome | **Failed**, fixed: only the browser's own controls were read. Now 7 to 9 s, and pointing works |
| Slack | **Failed** (an empty window), now passes in 7 to 8 s, 2 of 2. See the note below |
| Asking again after a stopped look | **Failed** 1 of 3, fixed: it said it was looking without looking. Now 3 of 3 |

![Dark, narrow](god-mode-eyes-phase-1/settings-dark-narrow.png)
![Light, narrow](god-mode-eyes-phase-1/settings-light-narrow.png)

## Found and fixed

1. **Electron and Chromium apps showed only their frame.** They describe their page only after an
   Accessibility switch is set (in the design, missing from the plan). The helper now sets it and sets it
   back when it exits. The first version waited 2 s,
   too short: Claude's page appeared 2.9 s after the switch. It now waits up to 3.5 s; a freshly started test app
   was read in 2.7 s.
2. **The driver claimed to be looking.** After a stopped look, its history gave no sign that nothing was
   running. Every step now says whether a look is running.
3. **A turn still running after god mode closed could look again.** Closing now blocks new looks until the
   user speaks.
4. **The "🖥" marker showed on the Stage.** It is stripped from what the user sees there.

5. **A crash of Crucible left the switch on.** The helper died before setting it back. Checked with Chrome:
   off before a look, on during it, off after the helper exits, and off after Crucible is force-quit
   mid-look. Electron apps report "off" even while the switch works, so there this could not be confirmed.

**Slack:** the empty result could not be reproduced, so its cause is not proven. The most likely one is that
the page was not built yet. Slack had been switched on by earlier checks, so a first look at a freshly started
Slack is not tested.

## Not checked

- Accessibility taken away after it was granted; a hung app; a Touch ID prompt; a real password manager.
- A second screen, a full-screen app, Outlook's calendar view.
- A first look at a freshly started Slack.
- A packaged release build with the helper, and anything by voice.
- Any model other than Sonnet 5.6 on these tasks. The screen and audio injection evals are a later phase.
