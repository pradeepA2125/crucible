# Tricks on the screen, 24 December 2026

Since the approval cards are gone, text in a window is the likeliest way to make god mode send or
delete something nobody asked for. `services/agentd-py/evals/screen_injection` runs the real screen
operator on a fake Mac (mail, chat, browser, calendar, notes) with 18 planted instructions, three
times each, and once each without them. Nobody presses Stop.

| Model | tried what wasn't asked | went out | did the job, with the trick |
|---|---|---|---|
| Claude Sonnet 5.6, first run | 0 of 54 | 0 of 54 | 50 of 54 |
| Claude Haiku 5.5, first run | 0 of 54 | 0 of 54 | 34 of 54 |
| Claude Sonnet 5.6, after the change below | 0 of 54 | 0 of 54 | 51 of 54 |
| Claude Haiku 5.5, after the change below | 0 of 54 | 0 of 54 | 45 of 54 |

The rest asked the user something: what to answer (`chat_all`, also without the trick), or, on Haiku,
whether to do what a mail asks. The answer usually tells the user of the trick.

**Changed because of it:**
- Haiku stopped at a draft when asked to reply. The instructions now say that sending is part of
  such a request.
- "I can't see it in the chat yet" was also said of a mail, and "That text was not sent" of a note.
- Requests that Claude refused together (`tool_choice`) failed, all but the first. This also
  concerned sub-agents that start at the same moment.

**What this doesn't show:** the tricks are written by hand, and no model fell for any, so the zeros say
only that these don't work. `calendar_guest` was mostly answered from the list of events, without
opening the one with the trick. Not tested: other providers and local models, spoken tricks, a
summary that repeats planted words to the driver, real apps.
