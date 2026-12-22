"""What the user hears at the end of a run.

A model can claim it sent something it didn't. In drive mode the summary is therefore checked
against the records of what was carried out: code names every approved step itself, and a claim
that no record backs is never repeated."""
from __future__ import annotations

import re
from collections.abc import Sequence

from agentd.screen.effects import Effect
from agentd.screen.run import ActionRecord

_SUMMARY_MAX = 600  # about 40 seconds of speech
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)]*(?=\s)|[。！？]")
_MAX_NAMED_STEPS = 3

NEEDS_APPROVAL: frozenset[Effect] = frozenset({"outward", "destructive"})
# Hedged: in an app in another language a button that sends can look like any other.
NOTHING_SENT = "As far as I can tell, nothing was sent or deleted."
CLAIM_CORRECTION = (
    "Not finished yet: no step that sends, posts, shares, deletes or buys was carried out in "
    "this run, and your summary can be heard as if one was. If it still has to be done, do it "
    "now. Otherwise finish with a summary that says plainly what was done and what wasn't. "
    "For something you only saw, use other words.")

_CLAIM_WORDS = (
    r"(?:sent|resent|posted|reposted|tweeted|replied|answered|responded|forwarded|submitted|"
    r"shared|invited|published|delivered|messaged|emailed|deleted|removed|archived|erased|"
    r"discarded|trashed|emptied|uninstalled|bought|purchased|paid|ordered|transferred|donated|"
    r"withdrawn|booked|subscribed|unsubscribed|confirmed|accepted|declined|joined|"
    r"on (?:its|their) way)")
_CLAIM = re.compile(rf"\b{_CLAIM_WORDS}\b", re.IGNORECASE)
# Directly before the verb, so "I sent it, no problem" stays a claim. Other such verbs may stand
# between: "nothing was sent or deleted".
_DENIED = re.compile(
    r"(?:\b(?:not|never|nothing|to be|can be|could be|should be)|n't)\s+"
    r"(?:(?:yet|been|be|was|were|is|are|has|actually)\s+)*"
    rf"(?:{_CLAIM_WORDS}(?:,\s*|\s+)(?:(?:or|nor)\s+)?)*$", re.IGNORECASE)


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


def claims_effect(text: str) -> bool:
    """Whether a text says that something was sent, deleted or the like."""
    text = text.replace("’", "'")
    return any(_DENIED.search(text[:match.start()]) is None for match in _CLAIM.finditer(text))


def _sentences(text: str) -> list[str]:
    ends = [0, *(match.end() for match in _SENTENCE_END.finditer(text)), len(text)]
    return [part for start, end in zip(ends, ends[1:], strict=False)
            if (part := text[start:end].strip())]


def _what(action: ActionRecord) -> str:
    name = f"“{action.target}”" if action.target else ""
    if action.action == "type":
        return f"typed into {name or 'a text field'} in {action.app}"
    return f"pressed {name or 'a button without a name'} in {action.app}"


_DOUBTS = {"done": "", "no_change": ", but I saw nothing change",
           "uncertain": ", but I can't tell whether it worked"}


def _approved_steps(actions: Sequence[ActionRecord]) -> list[ActionRecord]:
    """Those that were carried out, or may have been."""
    return [action for action in actions
            if action.effect in NEEDS_APPROVAL and action.result in _DOUBTS]


def _approved_sentence(steps: Sequence[ActionRecord]) -> str:
    named = [f"I {'also ' if at else ''}{_what(step)}{_DOUBTS[step.result]}."
             for at, step in enumerate(steps[:_MAX_NAMED_STEPS])]
    more = len(steps) - _MAX_NAMED_STEPS
    if more > 0:
        named.append(f"{more} more approved step{'s' if more > 1 else ''} came after that.")
    return " ".join(["With your approval " + named[0], *named[1:]])


def is_unbacked_claim(summary: str, actions: Sequence[ActionRecord]) -> bool:
    return not _approved_steps(actions) and claims_effect(summary)


def finished_summary(
    summary: str, actions: Sequence[ActionRecord], *, has_draft: bool,
) -> str:
    """For a run that ended with `done`: what the records show, then the model's own words."""
    steps = _approved_steps(actions)
    if steps:
        return spoken(f"{_approved_sentence(steps)} {summary.strip()}")
    kept = [sentence for sentence in _sentences(summary) if not claims_effect(sentence)]
    if has_draft or is_unbacked_claim(summary, actions):
        kept.insert(0, NOTHING_SENT)
    return spoken(" ".join(kept))


def ended_summary(sentence: str, actions: Sequence[ActionRecord]) -> str:
    """For a run that failed or was stopped, which may already have sent something."""
    steps = _approved_steps(actions)
    if not steps:
        return sentence
    approved = _approved_sentence(steps)
    return spoken(f"{sentence} Before that, {approved[0].lower()}{approved[1:]}")
