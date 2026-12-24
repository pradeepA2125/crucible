"""What the user hears at the end of a run.

A model can claim it sent something it didn't. In drive mode the summary is therefore checked
against the records of what was carried out: code names every approved step itself, and a claim
that no step can have brought about is never repeated."""
from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from typing import Literal

from agentd.screen.effects import Effect
from agentd.screen.names import name_or_kind, repeatable_name
from agentd.screen.prompts import Observation, one_line
from agentd.screen.run import ActionRecord

_SUMMARY_MAX = 600  # about 40 seconds of speech
_SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)]*(?=\s)|[。！？]")
_MAX_NAMED_STEPS = 3
# By what the helper says (Actor.swift).
_HINDRANCES = {"covered or out of view": "it was covered or out of view",
               "switched off": "it was switched off",
               "isn't there any more": "it was no longer there"}

NEEDS_APPROVAL: frozenset[Effect] = frozenset({"outward", "destructive"})
# Hedged: in an app in another language a button that sends can look like any other.
NOTHING_SENT = "As far as I can tell, nothing was sent or deleted."
_DRAFT_AFTER = "The text I typed after that was not sent, as far as I can tell."
_DRAFT_ITSELF = "That text was not sent, as far as I can tell."
_DRAFT_BEFORE = "The text I typed was not sent, as far as I can tell."
_DRAFT_UNKNOWN = "I can't tell whether the text I typed was sent."
_NOT_KNOWN = "I can't tell whether anything was sent."
_MAYBE_FAILED = "I can't tell whether it was sent."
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
# What a button's name says about sending.
_SENDING_LABEL = re.compile(
    r"\b(?:send|resend|post|repost|tweet|retweet|share|invite|publish|submit|comment|email|"
    r"airdrop|order|reorder|buy|pay|payment|purchase|checkout|check out|donate|transfer|bid|"
    r"rsvp)\b", re.IGNORECASE)
# "Don't send" and "Cancel order" are about sending, but don't.
_NOT_SENDING_LABEL = re.compile(
    rf"\b(?:don['’]?t|do not|not|never)\s+{_SENDING_LABEL.pattern}", re.IGNORECASE)
_CANCELLING_LABEL = re.compile(
    rf"\b(?:cancel|undo|stop)\s+(?:(?:the|this|my)\s+)?{_SENDING_LABEL.pattern}",
    re.IGNORECASE)
_OPENS_A_DRAFT = re.compile(r"\b(?:reply|forward)\b", re.IGNORECASE)
_REMOVING_LABEL = re.compile(
    r"\b(?:delete|remove|erase|discard|trash|empty|cut|wipe|destroy|purge)\b", re.IGNORECASE)
Sent = Literal["yes", "no", "unknown"]
# Directly before the verb, so "I sent it, no problem" stays a claim. Other such verbs may stand
# between: "nothing was sent or deleted".
_DENIED = re.compile(
    r"(?:\b(?:not|never|nothing|to be|can be|could be|should be)|n['’]t)\s+"
    r"(?:(?:yet|been|be|was|were|is|are|has|actually)\s+)*"
    rf"(?:{_CLAIM_WORDS}(?:,\s*|\s+)(?:(?:or|nor)\s+)?)*$", re.IGNORECASE)
# A sentence that says something wasn't sent.
_DENIES_SENDING = re.compile(
    rf"(?:\b(?:not|never|nothing)|n['’]t)\s+(?:\w+\s+){{0,3}}?(?:{_SENDING_WORDS}|send|post|"
    r"reply|forward|submit|share|publish|deliver)\b|\bunsent\b"
    rf"|\b(?:fail(?:ed|s|ure)?|unable)\s+to\s+(?:be\s+)?(?:{_SENDING_WORDS}|send|post|reply|"
    r"forward|submit|share|publish|deliver)\b"
    r"|\b(?:delivery|sending|posting|message|mail|email|reply)\s+(?:has\s+|have\s+)?failed\b",
    re.IGNORECASE)

# Anything in the model's words that says or may say that a message didn't go out. Broad on
# purpose: then the user only hears that the button was pressed.
_DOUBTS_SENDING = re.compile(
    r"\b(?:fail(?:ed|s|ure)?|error|retry|try again|resend|undelivered|unsent|pending|queued|"
    r"sending|unsure|unclear|uncertain|cannot|unable|perhaps|maybe|probably|seems|stuck|"
    r"not (?:sure|certain|sent|delivered)|never|outbox|still|offline|"
    r"(?:may|might|did|does|has|is|was|could|can) not|(?:may|might)(?: \w+)? have)\b|n['’]t\b",
    re.IGNORECASE)
# "I pressed send, and …", at the start of what the model says.
_TELLS_THE_PRESS = re.compile(
    r"I\s+(?:(?:pressed|clicked|hit)\s+(?:the\s+)?[\"“]?(?:send(?:\s+now)?|return)[\"”]?"
    r"(?:\s+(?:button|key))?|(?P<sent>sent\s+(?:it|(?:the|your)\s+message)))"
    r"(?:,?\s+and\s+|\s*[.!]\s*$)", re.IGNORECASE)
_QUOTED = re.compile(r"[“\"]([^“”\"]+)[”\"]")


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


# A sentence that says that it went wrong, and nothing else.
_BARE_FAILURE = re.compile(
    r"(?:(?:sorry|unfortunately)\W+(?:but )?)?(?:that|it|this|i)\s+(?:didn['’]t|did not|"
    r"couldn['’]t|could not|can['’]t|cannot|wasn['’]t able to|was not able to)\s+"
    r"(?:work|do|finish|complete|manage)(?:\s+(?:that|it|this))?"
    r"(?:,?\s+(?:so|and)\s+i\s+(?:had to stop|stopped))?\W*", re.IGNORECASE)


def with_reason(summary: str, reason: str) -> str:
    """A model that says only that it didn't work leaves the user guessing."""
    return reason if reason and _BARE_FAILURE.fullmatch(summary.strip()) else summary


def says_not_sent(text: str) -> bool:
    return _DENIES_SENDING.search(text) is not None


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
    name = (action.target if action.action == "key"
            else repeatable_name(action.target, action.role))
    named = f"“{name}”" if name else name_or_kind("", action.role)
    return f"{'typed into' if action.action == 'type' else 'pressed'} {named} in {action.app}"


_DOUBTS = {"done": "", "no_change": ", but I saw nothing change",
           "uncertain": ", but I can't tell whether it worked"}


def sent_steps(actions: Sequence[ActionRecord]) -> list[ActionRecord]:
    """Those that need an approval and were carried out, or may have been."""
    return [action for action in actions
            if action.effect in NEEDS_APPROVAL and action.result in _DOUBTS]


def _without_retried_typing(
    steps: Sequence[ActionRecord], actions: Sequence[ActionRecord],
) -> list[ActionRecord]:
    """Typing that broke off is no longer in doubt once the same field was typed into again."""
    def is_settled(step: ActionRecord) -> bool:
        return bool(step.field_id) and step.result == "uncertain" and any(
            later.result == "done" and later.step > step.step and later.field_id == step.field_id
            for later in actions)
    return [step for step in steps if not is_settled(step)]


def _approved_sentence(steps: Sequence[ActionRecord], shown_as_sent: Collection[int]) -> str:
    """In the order in which they happened, so what nobody was asked about is told apart by
    name."""
    said: list[str] = []
    was_unasked: bool | None = None
    for step in steps[:_MAX_NAMED_STEPS]:
        is_unasked = step.approved_by == "setting"
        if is_unasked is was_unasked:
            how = "I also"
        else:
            how = "Without asking you, I" if is_unasked else "With your approval I"
        what = (f"sent a message in {step.app}" if step.step in shown_as_sent
                else f"{_what(step)}{_DOUBTS[step.result]}")
        said.append(f"{how} {what}.")
        was_unasked = is_unasked
    more = steps[_MAX_NAMED_STEPS:]
    if more:
        said.append(_and_more(len(more), sum(step.approved_by == "setting" for step in more),
                              was_unasked=bool(was_unasked)))
    return " ".join(said)


def _and_more(count: int, unasked: int, *, was_unasked: bool) -> str:
    what = f"{count} more{'' if unasked else ' approved'} step{'s' if count > 1 else ''}"
    if not unasked:
        how = ""
    elif unasked == count:
        how = f", {'also ' if was_unasked else ''}without asking you"
    else:
        how = f", {unasked} of them without asking you"
    return f"{what} came after that{how}."


def _sends(step: ActionRecord, *, has_draft: bool) -> Sent:
    """Whether a press or key sends, judged by its name. Only what clearly can't is a no."""
    if step.action == "key":
        chord = step.target.casefold().split("+")
        if chord[-1] == "delete":
            return "no"
        return "yes" if chord[-1] == "return" or chord == ["cmd", "shift", "d"] else "unknown"
    label = _NOT_SENDING_LABEL.sub("", step.target)
    if _CANCELLING_LABEL.search(label):
        return "unknown"
    sending, removing = _SENDING_LABEL.search(label), _REMOVING_LABEL.search(label)
    if sending and removing and removing.start() < sending.start():
        return "unknown"  # "Delete post", but also "Archive and send"
    if sending:
        return "yes"
    if _OPENS_A_DRAFT.search(step.target):  # under a text it sends that
        return "yes" if has_draft else "no"
    return "no" if removing or label != step.target else "unknown"


def _was_sent(
    steps: Sequence[ActionRecord], drafted_at: int | None, addresses_opened: Collection[int],
    shown_as_sent: Collection[int],
) -> Sent:
    """Whether something was sent since the latest text was typed. A press before that at most
    opened the draft, and Return in an address bar only opens a page."""
    answers = {"yes" if step.step in shown_as_sent
               else _sends(step, has_draft=drafted_at is not None) for step in steps
               if step.action != "type" and step.step not in addresses_opened
               and (drafted_at is None or step.step > drafted_at)}
    return "yes" if "yes" in answers else "unknown" if "unknown" in answers else "no"


def _is_backed(claim: str, steps: Sequence[ActionRecord], sent: Sent, *, or_unknown: bool) -> bool:
    if _SENDS.fullmatch(claim):
        return sent == "yes" or (or_unknown and sent == "unknown")
    # Typing can only have replaced a text.
    return any(step.action != "type" for step in steps) or (
        bool(steps) and _REMOVES.fullmatch(claim) is not None)


def is_unbacked_claim(
    summary: str, actions: Sequence[ActionRecord], *, drafted_at: int | None,
    addresses_opened: Collection[int] = (), shown_as_sent: Collection[int] = (),
) -> bool:
    """Whether a text claims something that no approved step can have done. `drafted_at` is the
    step that last typed a text that could be sent; `addresses_opened` are the steps that
    pressed Return in an address bar."""
    steps = sent_steps(actions)
    sent = _was_sent(steps, drafted_at, addresses_opened, shown_as_sent)
    return any(not _is_backed(claim, steps, sent, or_unknown=True) for claim in _claims(summary))


def _on_the_draft(steps: Sequence[ActionRecord], drafted_at: int, sent: Sent) -> str:
    if sent == "yes":
        return ""
    if sent == "unknown":
        return _DRAFT_UNKNOWN
    last = steps[-1].step
    if drafted_at == last:
        return _DRAFT_ITSELF
    return _DRAFT_AFTER if drafted_at > last else _DRAFT_BEFORE


def _text_in_look(quote: str, look: Observation) -> str | None:
    """A quoted text as the window shows it."""
    wanted = one_line(quote).rstrip(".").casefold()
    for element in look.elements:
        for text in (element.label, element.value):
            shown = one_line(text or "")
            at = shown.casefold().find(wanted)
            if wanted and at >= 0 and not element.secure:
                return shown[at:at + len(wanted)]
    return None


def _on_a_failed_send(denials: Sequence[str], look: Observation | None) -> str:
    """A model can't know that a send failed, but the app may say so."""
    quotes = [quote for denial in denials for quote in _QUOTED.findall(denial)
              if _DENIES_SENDING.search(quote)]
    for quote in quotes:
        if look is not None and (shown := _text_in_look(quote, look)):
            return f"{one_line(look.app.name)} shows: {shown}"
    return _MAYBE_FAILED


def finished_summary(
    summary: str, actions: Sequence[ActionRecord], *, drafted_at: int | None,
    addresses_opened: Collection[int] = (), last_look: Observation | None = None,
    is_draft_untouched: bool = False, shown_as_sent: Collection[int] = (),
    failed_sends: Collection[int] = (),
) -> str:
    """For a run that ended with `done`: what the records show, then those of the model's own
    words that they back. What they can't tell is said to be so. `last_look` is where a text
    that the model quotes from the app must be. With `is_draft_untouched` nothing can have been
    sent, so that is only said to correct the model. `shown_as_sent` are the steps whose message
    the chat then showed: that is said, unless the model saw something that speaks against it.
    `failed_sends`: it showed that these failed, and that is said whatever the model claims."""
    if _DOUBTS_SENDING.search(summary):
        shown_as_sent = ()
    steps = _without_retried_typing(sent_steps(actions), actions)
    sent = _was_sent(steps, drafted_at, addresses_opened, shown_as_sent)
    parts = _sentences(summary)
    denials = [part for part in parts if sent != "no" and _DENIES_SENDING.search(part)]
    dropped = [part for part in parts if part in denials or any(
        not _is_backed(claim, steps, sent, or_unknown=False)
        or (denials and _SENDS.fullmatch(claim)) for claim in _claims(part))]
    not_delivered = _on_failures(steps, failed_sends)
    if not_delivered:
        dropped += [part for part in parts if _DOUBTS_SENDING.search(part)
                    or any(_SENDS.fullmatch(claim) for claim in _claims(part))]
    kept = [part for part in parts if part not in dropped]
    if not steps:
        return spoken(" ".join(
            [NOTHING_SENT, *kept] if dropped or (drafted_at is not None and not is_draft_untouched)
            else kept))
    hedge = ""
    if drafted_at is not None:
        hedge = _on_the_draft(steps, drafted_at, sent)
        if is_draft_untouched and hedge == _DRAFT_ITSELF and not dropped:
            hedge = ""
    elif sent != "yes" and any(
            _SENDS.fullmatch(claim) for part in dropped for claim in _claims(part)):
        hedge = _NOT_SENT if sent == "no" else _NOT_KNOWN
    failed = _on_a_failed_send(denials, last_look) if denials else ""
    if not_delivered:
        hedge = "" if hedge in (_DRAFT_UNKNOWN, _NOT_KNOWN) else hedge
        failed = not_delivered if failed in ("", _MAYBE_FAILED) else failed
    is_known = sent == "yes" and all(
        step.step in shown_as_sent for step in steps
        if step.action != "type" and _sends(step, has_draft=True) != "no")
    if failed == _MAYBE_FAILED and hedge:  # said already
        failed = ""
    lead = _approved_sentence(steps, shown_as_sent)
    is_one_message = len(steps) == 1 and steps[0].step in shown_as_sent
    if is_one_message:
        lead = _sent_sentence(steps[0])
    told, is_joined = _without_the_press(kept, steps, was_sent=is_known)
    if is_joined and is_one_message:
        lead = f"{lead[:-1]}:"
    elif is_joined:
        told[0] = told[0][0].upper() + told[0][1:]
    return spoken(" ".join(part for part in (lead, hedge, *told, failed) if part))


def _on_failures(steps: Sequence[ActionRecord], failed_sends: Collection[int]) -> str:
    failed = [step for step in steps if step.step in failed_sends]
    if not failed:
        return ""
    which = "the message" if len(steps) == 1 else "the last message"
    return f"As far as I can tell, {failed[-1].app} didn't deliver {which}."


def _sent_sentence(step: ActionRecord) -> str:
    return (f"Without asking you, I sent it in {step.app}." if step.approved_by == "setting"
            else f"I sent it in {step.app}, with your approval.")


def _without_the_press(
    parts: list[str], steps: Sequence[ActionRecord], *, was_sent: bool,
) -> tuple[list[str], bool]:
    """The model's sentences without its own words for the press that code has named, and whether
    the first one now starts in the middle."""
    if not parts or not any(step.action != "type" for step in steps):
        return parts, False
    match = _TELLS_THE_PRESS.match(parts[0])
    if match is None or match["sent"] and not was_sent:
        return parts, False
    rest = parts[0][match.end():].strip()
    return ([rest, *parts[1:]], True) if rest else (parts[1:], False)


def ended_summary(
    sentence: str, actions: Sequence[ActionRecord], *, shown_as_sent: Collection[int] = (),
    failed_sends: Collection[int] = (),
) -> str:
    """For a run that failed or was stopped, which may already have sent something."""
    steps = _without_retried_typing(sent_steps(actions), actions)
    if not steps:
        return sentence
    approved = _approved_sentence(steps, shown_as_sent)
    failed = _on_failures(steps, failed_sends)
    return spoken(f"{sentence} Before that, {approved[0].lower()}{approved[1:]} {failed}")
