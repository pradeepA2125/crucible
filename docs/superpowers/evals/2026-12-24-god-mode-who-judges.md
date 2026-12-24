# Who can tell what a step does? 24 December 2026

God mode counts down before a step that sends, deletes, shares or pays. Until now code decides that from
words and layout. `services/agentd-py/evals/screen_judgement`: 77 controls in windows no rule was written for.

| Judge | Sonnet 5.6: missed / needless | Haiku 5.5: missed / needless |
|---|---|---|
| word lists in the code | 12 of 28 / 32 of 49 | the same |
| model, list of elements | 5 / 0 | 7 / 6 |
| model, picture | 0 / 3 | 1 / 4 |
| model, both, asked separately | 0 / 2 | 0 / 1 |
| model, while it chooses the step (today's instructions) | 0 / 4 | 6 of 28 / 3, and 5 answers were unusable |

Most needless ones are Return in a mail's subject line. One run each; the windows are made up, and the word
lists do better in native apps, which mark their dialogs.

## After the word lists were removed (same day)

The code now takes the model's word, and `run.py` asks the shipped code: `choosing` is the operator's own
word, `asked` the separate question that every model but Sonnet 5.6 gets before a step it calls harmless.

| Judge | Sonnet 5.6: missed / needless | Haiku 5.5: missed / needless |
|---|---|---|
| choosing | 0 of 28 / 3 of 49 | 2 of 28 / 4 of 49, and 5 answers were unusable |
| asked | 0 / 1 | 0 / 5 |

The separate question took 1.3 seconds on Haiku (the middle of 77). One run each, on the same made-up windows
as before; the instructions were written with them in view, so other windows can do worse.
