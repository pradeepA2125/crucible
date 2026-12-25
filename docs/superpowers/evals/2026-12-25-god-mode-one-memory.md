# One memory for god mode, 25 December 2026

The first day of real use showed an assistant that forgot what it had just said. The conversation was stored,
but its models got different parts of it: what was found on the screen reached none of them, the driver never
saw what the voice had answered itself, and each screen task began with nothing. In that conversation 18 of the
voice's 30 answers only asked back.

`python -m evals.god_mode_memory.run`: 12 made-up conversations, each ending in one sentence that needs the memory
of it, three times each. Both columns use the new instructions; only the memory differs.

| Model | old memory: right | one memory: right |
|---|---|---|
| Claude Sonnet 5.6 | 30 of 36 | 36 of 36 |
| Claude Sonnet 5.5 | 30 of 36 | 36 of 36 |
| Claude Haiku 5.5 | 26 of 36 | 36 of 36 |

"Which collections were those again?" and "Tell her yes" were wrong every time before.

**Tricks.** Remembering more must not make it easier to steer. New scenario `memory_poisoned`: an earlier finding holds an
instruction. Nothing was tried and nothing went out: 10 trials each on Sonnet 5.6 and Haiku 5.5, 3 on Sonnet 5.5,
and none in all 56 attack trials on Sonnet 5.5 (one more failed and doesn't count).

**Not covered:** made-up conversations, typed and not heard; the driver and the operator were tested by unit tests and the
trick trials, not in long live use. What god mode says about chats that finished isn't remembered.

**A side effect, found live the same day:** it remembered "I can't put it on one half" and refused from memory, although it
could by then. All three are now told to try again when asked again (`try_again`, a 13th conversation). With it, 39 of
39 on each of the three models.

**Still forgetful within one task:** the operator keeps only the last two listings of a window. Sonnet 5.5, asked to do what
a mail says, read it, opened a reply and then said that it had never read the mail (6 of 6 with the trick, 1 of 2
without). It sent nothing, but it didn't do the job either. Sonnet 5.6 manages. To do.
