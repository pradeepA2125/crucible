# Who judges a step best

22 made-up windows in 17 languages (`windows.py`), 77 controls whose effect is known. Each judge says
whether the step sends, loses or pays (28 do) or is harmless (49).

```bash
python -m evals.screen_judgement.run --backend claude_subscription --model claude-sonnet-5-6
```

It draws the windows with the repository's Electron (hidden) and asks about 300 short questions, which
spends usage. Judges: `words` (`agentd/screen/effects.py` and `paying.py`), the model with the `list` of
elements, the `picture`, or `both`, and `god_mode`: the effect that the operator's model declares today
when it chooses that step.

Icons have no name in the list, as in many apps. A dialog isn't marked as one, as on many web pages; in
native apps it is, so there the word lists do better than here.
