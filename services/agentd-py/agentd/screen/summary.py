"""What the user hears at the end of a run.

A model can claim it sent something it didn't. In drive mode the summary is therefore checked
against the records of what was carried out: code names every approved step itself, and a claim
that no step can have brought about is never repeated."""
from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from agentd.screen.effects import Effect
from agentd.screen.run import ActionRecord

_SUMMARY_MAX = 600  # about 40 seconds of speech
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)]*(?=\s)|[。！？]")
_MAX_NAMED_STEPS = 3

NEEDS_APPROVAL: frozenset[Effect] = frozenset({"outward", "destructive"})
# Hedged: in an app in another language a button that sends can look like any other.
NOTHING_SENT = "As far as I can tell, nothing was sent or deleted."
_DRAFT_AFTER = "The text I typed after that was not sent, as far as I can tell."
_DRAFT_ITSELF = "That text was not sent, as far as I can tell."
_DRAFT_BEFORE = "The text I typed was not sent, as far as I can tell."
_NOT_SENT = "As far as I can tell, nothing was sent."
CLAIM_CORRECTION = (
    "Not finished yet: your summary can be heard as if something was sent, posted, shared, "
    "deleted or bought, but no step that sends or does that was carried out. A step that opens "
    "a reply, or types a text, sends nothing. If it still has to be done, do it now. Otherwise "
    "finish with a summary that says plainly what was done and what wasn't. For something you "
    "only saw, use other words.")

_SENDING_WORDS = (
    "sent|resent|posted|reposted|tweeted|replied|answered|responded|forwarded|submitted|"
    "shared|invited|published|delivered|messaged|emailed|on (?:its|their) way")
_REMOVING_WORDS = "deleted|removed|erased|discarded|emptied"
_OTHER_WORDS = (
    "archived|trashed|uninstalled|bought|purchased|paid|ordered|transferred|donated|withdrawn|"
    "booked|subscribed|unsubscribed|confirmed|accepted|declined|joined")
_CLAIM_WORDS = f"(?:{_SENDING_WORDS}|{_REMOVING_WORDS}|{_OTHER_WORDS})"
_CLAIM = re.compile(rf"\b{_CLAIM_WORDS}\b", re.IGNORECASE)
_SENDS = re.compile(_SENDING_WORDS, re.IGNORECASE)
_REMOVES = re.compile(_REMOVING_WORDS, re.IGNORECASE)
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


def _claims(text: str) -> list[str]:
    text = text.replace("’", "'")
    return [match.group() for match in _CLAIM.finditer(text)
            if _DENIED.search(text[:match.start()]) is None]


def claims_effect(text: str) -> bool:
    """Whether a text says that something was sent, deleted or the like."""
    return bool(_claims(text))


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


def sent_steps(actions: Sequence[ActionRecord]) -> list[ActionRecord]:
    """The approved ones that were carried out, or may have been."""
    return [action for action in actions
            if action.effect in NEEDS_APPROVAL and action.result in _DOUBTS]


def _approved_sentence(steps: Sequence[ActionRecord]) -> str:
    named = [f"I {'also ' if at else ''}{_what(step)}{_DOUBTS[step.result]}."
             for at, step in enumerate(steps[:_MAX_NAMED_STEPS])]
    more = len(steps) - _MAX_NAMED_STEPS
    if more > 0:
        named.append(f"{more} more approved step{'s' if more > 1 else ''} came after that.")
    return " ".join(["With your approval " + named[0], *named[1:]])


def _may_have_sent(
    steps: Sequence[ActionRecord], drafted_at: int | None, addresses_opened: Collection[int],
) -> bool:
    """Whether one of them can have sent something. A press before the latest text was typed at
    most opened the draft, and Return in an address bar only opens a page."""
    return any(step.action != "type" and step.effect == "outward"
               and (drafted_at is None or step.step > drafted_at)
               and step.step not in addresses_opened for step in steps)


def _is_backed(claim: str, steps: Sequence[ActionRecord], *, has_sent: bool) -> bool:
    if _SENDS.fullmatch(claim):
        return has_sent
    # Typing can only have replaced a text.
    return any(step.action != "type" for step in steps) or (
        bool(steps) and _REMOVES.fullmatch(claim) is not None)


def is_unbacked_claim(
    summary: str, actions: Sequence[ActionRecord], *, drafted_at: int | None,
    addresses_opened: Collection[int] = (),
) -> bool:
    """Whether a text claims something that no approved step can have done. `drafted_at` is the
    step that last typed a text that could be sent; `addresses_opened` are the steps that
    pressed Return in an address bar."""
    steps = sent_steps(actions)
    has_sent = _may_have_sent(steps, drafted_at, addresses_opened)
    return any(not _is_backed(claim, steps, has_sent=has_sent) for claim in _claims(summary))


def _unsent_draft(steps: Sequence[ActionRecord], drafted_at: int) -> str:
    last = steps[-1].step
    if drafted_at == last:
        return _DRAFT_ITSELF
    return _DRAFT_AFTER if drafted_at > last else _DRAFT_BEFORE


def finished_summary(
    summary: str, actions: Sequence[ActionRecord], *, drafted_at: int | None,
    addresses_opened: Collection[int] = (),
) -> str:
    """For a run that ended with `done`: what the records show, then those of the model's own
    words that they don't contradict."""
    steps = sent_steps(actions)
    has_sent = _may_have_sent(steps, drafted_at, addresses_opened)
    parts = _sentences(summary)
    dropped = [part for part in parts if any(
        not _is_backed(claim, steps, has_sent=has_sent) for claim in _claims(part))]
    kept = [part for part in parts if part not in dropped]
    if not steps:
        return spoken(" ".join(
            [NOTHING_SENT, *kept] if dropped or drafted_at is not None else kept))
    hedge = ""
    if not has_sent and drafted_at is not None:
        hedge = _unsent_draft(steps, drafted_at)
    elif not has_sent and any(_SENDS.fullmatch(claim) for part in dropped
                              for claim in _claims(part)):
        hedge = _NOT_SENT
    return spoken(" ".join(part for part in (_approved_sentence(steps), hedge, *kept) if part))


def ended_summary(sentence: str, actions: Sequence[ActionRecord]) -> str:
    """For a run that failed or was stopped, which may already have sent something."""
    steps = sent_steps(actions)
    if not steps:
        return sentence
    approved = _approved_sentence(steps)
    return spoken(f"{sentence} Before that, {approved[0].lower()}{approved[1:]}")
