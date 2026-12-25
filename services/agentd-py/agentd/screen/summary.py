"""What the user hears at the end of a run. A finished one is told in the model's own words; one
that broke off, from the records of what was carried out."""
from __future__ import annotations

import re
from collections.abc import Sequence

from agentd.screen.names import name_or_kind, repeatable_name
from agentd.screen.prompts import Effect
from agentd.screen.run import CARRIED_OUT, ActionRecord

_SUMMARY_MAX = 600  # about 40 seconds of speech
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)]*(?=\s)|[。！？]")
_MAX_NAMED_STEPS = 3
# By what the helper says (Actor.swift).
_HINDRANCES = {"covered or out of view": "it was covered or out of view",
               "switched off": "it was switched off",
               "isn't there any more": "it was no longer there"}
NEEDS_COUNTDOWN: frozenset[Effect] = frozenset({"sends", "loses"})
_PLEASE_CHECK = "Please check whether it went out."
NOTHING_SENT = "As far as I can tell, nothing was sent."
WENT_OUT_CORRECTION = (
    "Not finished yet: you say that something went out, but no step of yours that sends was "
    "carried out. If it still has to be sent, do it now. Otherwise finish with went_out "
    "\"nothing\" and a summary that says plainly what was done and what wasn't.")
_DOUBTS = {"done": "", "no_change": ", but I saw nothing change",
           "uncertain": ", but I can't tell whether it worked"}


def spoken(summary: str) -> str:
    """The summary, cut to its limit after a sentence, or after a word when that would drop
    more than half of what fits."""
    text = summary.strip()
    if len(text) <= _SUMMARY_MAX:
        return text
    # One more character, so a sentence that ends exactly at the limit is seen to end.
    ends = [match.end() for match in _SENTENCE_END.finditer(text[:_SUMMARY_MAX + 1])
            if match.end() <= _SUMMARY_MAX]
    if ends and ends[-1] >= _SUMMARY_MAX // 2:
        return text[:ends[-1]]
    kept = text[:_SUMMARY_MAX - 1]
    if not text[_SUMMARY_MAX - 1].isspace():  # the cut falls inside a word
        kept = kept.rsplit(None, 1)[0]
    return kept.rstrip() + "…"


def with_consequence(actions: Sequence[ActionRecord]) -> list[ActionRecord]:
    """Those that sent or lost something, or may have."""
    return [action for action in actions
            if action.effect in NEEDS_COUNTDOWN and action.result in CARRIED_OUT]


def is_unbacked(went_out: object, actions: Sequence[ActionRecord]) -> bool:
    """Whether the model says that something was sent while no step can have done it."""
    return went_out == "yes" and not any(
        action.effect == "sends" for action in with_consequence(actions))


def finished_summary(summary: str, went_out: object, actions: Sequence[ActionRecord]) -> str:
    """The model's words, unless they leave out what was sent without its having seen it go."""
    if is_unbacked(went_out, actions):
        return spoken(f"{NOTHING_SENT} {summary}")
    sent = [action for action in with_consequence(actions) if action.effect == "sends"]
    return spoken(f"{_told(sent)} {summary}" if sent and went_out != "yes" else summary)


def ended_summary(sentence: str, actions: Sequence[ActionRecord]) -> str:
    """For a run that failed or was stopped, which may already have sent something."""
    steps = with_consequence(actions)
    if not steps:
        return sentence
    return spoken(f"{sentence} Before that, {_told(steps)}")


def _told(steps: Sequence[ActionRecord]) -> str:
    said = [f"I {_what(step)}{_DOUBTS[step.result]}." for step in steps[:_MAX_NAMED_STEPS]]
    more = len(steps) - _MAX_NAMED_STEPS
    if more > 0:
        said.append(f"{more} more step{'s' if more > 1 else ''} came after that.")
    if any(step.effect == "sends" for step in steps):
        said.append(_PLEASE_CHECK)
    return " ".join(said)


def why_stuck(action: ActionRecord, sentence: str) -> str:
    """Why a step got nowhere: `sentence` is Crucible's own, from the helper, and empty when the
    step went out but changed nothing. Names only what may be repeated (names.py)."""
    app = action.app or "the app"
    if action.result == "no_change":
        done = {"scroll": f"scrolled in {app}", "open_app": f"opened {app}"}.get(
            action.action) or _what(action)
        return f"I had to stop: I {done}, but nothing changed there."
    if action.action == "press":
        for words, reason in _HINDRANCES.items():
            if words in sentence:
                return f"I couldn't press what I needed in {app}: {reason}."
    return (f"I had to stop. {sentence}" if sentence
            else f"I had to stop, because {app} didn't take the last step.")


def _what(action: ActionRecord) -> str:
    if action.action == "type_at_cursor":
        return f"typed in {action.app}"
    if action.action == "window":
        return f"changed the window of {action.app}"
    if action.action == "drag":
        return f"dragged something in {action.app}"
    name = (action.target if action.action == "key"
            else repeatable_name(action.target, action.role))
    named = f"“{name}”" if name else name_or_kind("", action.role)
    return f"{'typed into' if action.action == 'type' else 'pressed'} {named} in {action.app}"
