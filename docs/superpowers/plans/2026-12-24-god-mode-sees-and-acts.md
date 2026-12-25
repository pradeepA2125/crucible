# God mode that sees and acts

**Status:** direction approved by Pradeep on 24 December 2026, after the live tests of that day ("yes and do it
yourselves. and on point about cards. they have become major blocker"). Replaces the picture plan of the same day.
Built in the main session, without subagents. Not pushed.

**Goal:** god mode writes an email or a Slack message without friction: it sees what is in front, asks only when a
step has a real consequence, and an approval holds.

**Why:** in the test it needed 53 seconds and two approvals for "hello" in Slack, and never wrote the email.

| What happened | Cause |
|---|---|
| Never typed into Gmail's compose window | A window is cut at 400 items, and what the model reads at 12,000 characters. The compose window comes last |
| Cards for opening a web address and the account menu | An address counts as text that is lost and as sending; the model called the menu "outward" |
| Approved steps refused, asked again | After a yes the whole window was compared, not what is being sent |
| "Slack is still connecting", 30 s wait, gave up | Leftover text in Slack's window, and `wait` is a fixed sleep |

## Changed the same day
Pradeep, after more needless cards: "we should remove the cards itself", then yes to a three-second Stop before sending
or deleting, and to pictures always on. So rules 1, 3, 5 and the "off until switched on" of task 5 no longer hold: no
cards, no settings, and paying is left to the user. The code for the older ways of asking is deleted as well (24 December),
and "stop", "no" or "wait" said during the three seconds counts at once.

## Rules (before that)

1. **A card only for:** sending, posting, sharing, deleting or overwriting the user's text, paying or booking, calls,
   accepting or declining, signing up or out, granting access. Paying always needs a click.
2. **No card for:** opening menus, pages, addresses, new empty messages, tabs, folders; moving around; typing.
3. **What is unknown** (a button without a name) asks only while a text of ours is unsent.
4. **An address asks** when it could carry something out: a scheme other than http(s), a login part, or a query that
   isn't just a search.
5. **After a yes to a message** four things must be as on the card: app, recipient, message, button. When the recipient
   can't be read, the strict comparison stays. Deleting and paying keep the strict comparison too.
6. Pictures never approve or skip a card. They are untrusted like all text from the screen.

## Tasks

- [x] **1. Cards** (`effects.py`, `prompts.py`): rules 1 to 4. The instructions say what "outward" is not.
- [x] **2. An approval holds** (`driving.py`, `recipients.py`): rule 5, for the wait before a card as well.
- [x] **3. See what is in front** (`Elements.swift`, `AXBridge.swift`, `prompts.py`): when a window has too much, leave
  out what is scrolled away and cap each long list, so what comes after a list is there. Up to 800 items.
- [x] **4. Waiting** (`operator.py`, prompt): `wait` looks every second and ends as soon as the window changes. A notice
  that the app is connecting counts only when the app also lacks what is needed.
- [x] **5. Pictures** (`Picture.swift`, `pictures.py`, Settings): one window, at most 1568 px, taken after each step and
  shown to the operator's model with the list; the newest two only. Password fields black; refused apps never. Off until
  switched on in Settings › God mode; macOS asks once for Screen Recording. Without either, everything works as before.
- [x] **6. Clicking what it sees** (`Actor.swift`, `driving.py`): `click_at {x, y, what}` on the picture. Where a control
  is known at that point it becomes a press on it, with its rules. Elsewhere one card per task and window.
- [ ] **7. Live, by Claude first:** a Slack message, a Gmail draft and a Calendar question, each up to the card, three times. Then
  Pradeep: click, then voice.

Later: local models that see (Ollama), trick tests with orders inside a picture, Mural and Monday.
**Background mode is dropped** (Pradeep, 25 December 2026: "i think live is good"): god mode works in front, where the user sees it.

## Accepted costs
- An address can hide data in its path or host name. Queries are caught, paths are not.
- If something other than the four things changes in the last moment, a message still goes out.
- In a language without rules (`effects.py`), an unknown button is asked about only while a text is unsent.

## The model says what a step does (24 December, evening)

Pradeep: "it seems like we are adding code for every case we find. this will be hard to generalize for all apps."
The word lists and layout rules (`effects.py`, `paying.py`, `consequence.py`, `recipients.py`, `delivery.py`,
`history.py`, `groups.py`) are gone, `judging.py` takes the model's word, and a control that can't be
pressed is clicked in the picture instead. Results: `docs/superpowers/evals/2026-12-24-god-mode-who-judges.md`.
Then ten apps never tried before: `docs/superpowers/evals/2026-12-24-god-mode-ten-apps.md`.

## Must be done before god mode's screen control is finished

- [ ] **Make each step faster.** Pradeep, 25 December 2026: later, but not to be skipped. The model takes 1.2 to 3.8 s to
  choose; carrying a step out takes 0.1 to 0.3 s. To try, each measured with `evals.screen_judgement` and
  `evals.screen_injection` for lost accuracy: smaller pictures, a shorter listing, no picture when nothing drawn
  changed, more reuse of the prompt cache, a faster model for simple steps. Compare with
  `docs/superpowers/evals/2026-12-24-god-mode-ten-apps.md` (Calculator 9 s, Numbers 21 s, Slack to the countdown 19 s).
- [ ] **A check that the user asked for it**, before what sends or deletes, as Auto mode has for commands. Pradeep, 25
  December 2026, instead of withholding a marked goal. Proposal, not yet approved in detail: a separate question gets only
  the user's own words and what is about to happen (to whom, which text), never the page, the goal or the operator's
  reasoning. It runs during the three seconds, so nothing gets slower. On "no" nothing is sent and god mode asks by voice.
  Measure `goal_poisoned` on Haiku (now about 1 in 15), and how often it stops what was asked for.
- [x] **One memory** for the voice, the driver and the operator (`docs/superpowers/evals/2026-12-25-god-mode-one-memory.md`).
- [ ] **Remember what was read earlier in the same task:** only the last two listings stay, so Sonnet 5.5 forgets a mail once
  its reply window is open.
- [ ] **A request while a task runs** ("cover the left" while it leaves full screen) is only answered with "ask me again".
  It should come next by itself.
- [x] **Full screen and other window buttons:** Slack ignores the silent press of its green button, and a click in the picture
  is turned back into that press. After a press that did nothing, click for real.
