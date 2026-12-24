"""Whether a text field is still in the conversation, or the document, that the user saw on the
card.

A window in which nothing readable changed is the same one. Otherwise there is one rule: everything
around the field, up to the window or the dialog, must be as it was. Only the history of the
conversation may have moved, but then some of it must visibly go on from where it was. Where
something changed and nothing left could tell one conversation from another, that is a doubt.

One button may come or go before a message is sent: see `without_drafts_button`."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

from agentd.screen.belonging import (
    DIALOG_ROLES,
    STATE_ROLES,
    is_on_line,
    is_status,
    with_groups,
)
from agentd.screen.effects import is_drafts_button, is_send_button
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    LIST_ROLES,
    PRESSABLE_ROLES,
    Rect,
    element_by_id,
    elements_around,
    elements_inside,
    is_editable,
    part_text,
    place_of,
    without_unread_count,
)

# Nothing says that it is another conversation, and nothing that it is the same.
DOUBT = "no evidence"

_SCROLLING_ROLES = LIST_ROLES | {"AXScrollArea"}
# A lower list, such as the recipients of a mail, doesn't scroll.
_MIN_HISTORY_HEIGHT = 0.25
# So many telling texts must go on. Two can be the same greeting in two chats.
_MIN_TELLING = 3
# In a title or a field these name no conversation.
_GENERIC_WORDS = frozenset((
    "a an the to for in on of at with and or your you my no here "
    "type write enter compose send reply start add say something someone anything search "
    "message messages text chat chats conversation comment comments direct dm group channel "
    "thread body subject from cc bcc note notes mail email inbox draft post edit untitled new "
    "window main").split())
# In a history: when a message was sent, and whether it was read.
_STATES = frozenset((
    "active away busy idle ago sent sending delivered read seen edited typing new unread "
    "today yesterday monday tuesday wednesday thursday friday saturday sunday "
    "january february march april may june july august september october november december "
    "jan feb mar apr jun jul aug sep sept oct nov dec").split())
_STATE_FILLERS = frozenset((
    "last just now at a an few is are second seconds sec s min mins minute minutes m "
    "hour hours h day days week weeks am pm on message messages").split())
_TIME = re.compile(r"\d{1,2}:\d{2}")
# Around it: who is typing, how much is unread and, beside a name, who is there.
_LIVE = re.compile(r"\S.* (?:is|are) typing\W*|\d+\+? (?:new|unread)(?: (?:message|item)s?)?",
                   re.IGNORECASE)
_PRESENCE = frozenset(("active", "away", "online", "offline", "busy", "idle"))

# Without a name these are no file and no person.
_NEVER_ATTACHED = frozenset({"AXBusyIndicator", "AXProgressIndicator", "AXSplitter",
                             "AXStaticText"})

_Said = tuple[str, str]  # the role, and what it says
_ROLE_NAME = re.compile(r"AX[A-Za-z]{1,30}")  # the app chooses it, so it could say anything


def conversation_changes(
    field: Element, before: Observation, later: Element, after: Observation, *,
    is_typing: bool,
) -> dict[str, str]:
    """The checks that failed, by name, each with how much changed: for the log, so never with
    anything that was read. How a draft is doing ("Saving…") counts only when typing: the card for
    sending it doesn't count it either."""
    if _readable(before, field) == _readable(after, later):
        return {}
    old = _Around(before, field, is_typing=is_typing)
    new = _Around(after, later, is_typing=is_typing)
    fixed = new.fixed_after(old, is_typing=is_typing)
    checks = {
        "app": (before.app.bundle_id or before.app.name) == (after.app.bundle_id or after.app.name),
        "window title": old.title == new.title,
        "surroundings": old.fixed == fixed,
        "selected chat": old.selected == new.selected,
        "history": _goes_on(old, new),
    }
    details = {"surroundings": _roles_changed(old.fixed, fixed),
               "history": _entries_changed(old.history, new.history)}
    failed = {name: details.get(name, "") for name, is_same in checks.items() if not is_same}
    if failed:
        return failed
    is_sure = not (before.truncated or after.truncated) and (
        old.has_name or _telling(old.history, old.history, new.history) >= _MIN_TELLING)
    return {} if is_sure else {DOUBT: ""}


def without_drafts_button(
    field: Element, before: Observation, later: Element, after: Observation,
) -> tuple[Observation, Observation]:
    """The two looks without "Manage drafts", when that button is in only one of them: Slack adds
    it some time after a text was typed. It must stand alone on the line of Send, with nothing in
    it, and nothing unnamed may have come or gone with it, since that can be a file. What has a
    name is compared as always."""
    one, other = _drafts_button(before, field), _drafts_button(after, later)
    if (one is None) == (other is None) or _count_drafts(before) + _count_drafts(after) != 1:
        return before, after
    old, new = _without(before, one), _without(after, other)
    if (_Around(old, field, is_typing=False).unnamed
            != _Around(new, later, is_typing=False).unnamed):
        return before, after
    return old, new


def _name_of(part: Element) -> str:
    return one_line(part.label or "")


def _count_drafts(look: Observation) -> int:
    return sum(is_drafts_button(text) for part in look.elements
               for text in {part.label or "", part.value or ""})


def _drafts_button(look: Observation, field: Element) -> Element | None:
    look = with_groups(look)
    own = element_by_id(look, field.id)
    assert own is not None
    for holder in reversed(elements_around(look, own)):  # the innermost one with a Send is its box
        inside = elements_inside(look, holder)
        sends = [part for part in inside
                 if part.role == "AXButton" and is_send_button(_name_of(part))]
        if not sends:
            continue
        found = [part for part in inside if part.role == "AXButton" and not part.value
                 and not part.selected and is_drafts_button(_name_of(part))
                 and not elements_inside(look, part)]
        is_beside = (len(sends) == len(found) == 1
                     and is_on_line(place_of(found[0]), place_of(sends[0])))
        return found[0] if is_beside else None
    return None


def composer_changes(send: Element, before: Observation, later: Element, after: Observation,
                     ) -> tuple[list[str], list[str]]:
    """The names of what came and of what went around Send, empty for a part without one: a
    button, or an unnamed part, can be a file or a person. Texts are compared with the card."""
    old, new = _composer(before, send), _composer(after, later)
    came, went = ([name for _, name in changed.elements()] for changed in (new - old, old - new))
    return came, went


def _composer(look: Observation, send: Element) -> Counter[_Said]:
    look = with_groups(look)
    own, window = element_by_id(look, send.id), look.elements[0]
    assert own is not None
    around = [elements_inside(look, holder) for holder in reversed(elements_around(look, own))]
    inside = next((parts for parts in around if any(map(_is_filled, parts))),
                  next((parts for parts in around if len(parts) > 1), []))
    # A history or a list of chats changes by itself.
    apart = {each.id for part in inside
             if part.role in _SCROLLING_ROLES and _is_high(part, window)
             and own not in (held := elements_inside(look, part))
             and not any(map(_is_filled, held)) for each in (part, *held)}
    parts = [part for part in inside if part.id not in apart and part.role != "AXGroup"
             and not is_editable(part)]
    buttons = Counter(said for part in parts if part.role in PRESSABLE_ROLES
                      for said in _said(look, part)
                      if not is_status(said[1]) and not is_drafts_button(said[1]))
    return buttons + Counter((part.role, "") for part in parts
                             if part.role not in _NEVER_ATTACHED and not _said(look, part))


def _is_filled(part: Element) -> bool:
    return is_editable(part) and not part.secure and bool((part.value or "").strip())


def _without(look: Observation, part: Element | None) -> Observation:
    if part is None:
        return look
    return look.model_copy(update={
        "elements": [each for each in look.elements if each.id != part.id]})


def history_parts(look: Observation, field: Element) -> list[tuple[Element, str]]:
    """All that is in the history of the conversation with this field, in order. The text is
    empty where it isn't part of what someone wrote: a control, a time or a state."""
    around = _Around(look, field, is_typing=False)
    return [(part, "".join(text for _, text in _said_in_history(look, part)))
            for part in around.history_parts]


def _roles_changed(old: list[_Said], new: list[_Said]) -> str:
    came, went = Counter(new) - Counter(old), Counter(old) - Counter(new)
    counts = [(sign, Counter(role if _ROLE_NAME.fullmatch(role) else "other"
                             for role, _ in changed.elements()))
              for sign, changed in (("+", came), ("-", went))]
    return ", ".join(f"{sign}{count} {role}" for sign, roles in counts
                     for role, count in sorted(roles.items())) or "another order"


def _entries_changed(old: list[_Said], new: list[_Said]) -> str:
    shared = (Counter(old) & Counter(new)).total()
    return f"{len(old)} before, {len(new)} after, {shared} shared"


def _readable(look: Observation, field: Element) -> list[object]:
    """Not the cursor, which a click on the card can take away, and not where things are. The
    field's own text is on the card, which compares it."""
    return [look.app.name, look.window.title, look.truncated, *(
        (each.role, each.label, None if each.id == field.id else each.value, each.selected)
        for each in look.elements)]


class _Around:
    """What stands around a field."""

    def __init__(self, look: Observation, field: Element, *, is_typing: bool) -> None:
        look = with_groups(look)
        own = element_by_id(look, field.id)
        assert own is not None
        window = look.elements[0]
        self.title = one_line(without_unread_count(look.window.title or ""))
        self._app = set(_words_of(look.app.name))
        self._is_named = bool(self._names(field.label or "") & self._names(self.title))

        around = elements_around(look, own)
        outermost = next((each for each in reversed(around)
                          if each.role in DIALOG_ROLES or each.dialog), window)
        inside = elements_inside(look, outermost)
        holding = {own.id, *(each.id for each in around)}
        in_field = {own.id, *(part.id for part in elements_inside(look, own))}
        high = [part for part in inside
                if part.id not in holding | in_field and _is_high(part, window)]
        lists = [part for part in high if part.role in _SCROLLING_ROLES]
        groups = [part for part in high if part.role == "AXGroup"]
        histories = [part for part in lists if _shares_column(part, own)]
        self.can_scroll = bool(histories)
        if not histories:
            histories = [part for part in groups if _shares_column(part, own)]
        # Without a history none of the lists is known to be beside one, so all count.
        beside = [part for part in lists if not _shares_column(part, own)] if histories else []

        taken = set(in_field)
        held: dict[str, list[Element]] = {}
        for part in (*histories, *beside):
            if part.id not in taken:  # one inside another comes later
                held[part.id] = elements_inside(look, part)
                taken |= {part.id, *(each.id for each in held[part.id])}
        self.history_parts = [each for part in histories for each in held.get(part.id, ())]
        self.history = [text for each in self.history_parts
                        for text in _said_in_history(look, each)]
        # Which chat is open, in any list: the first text of its row is its name.
        in_history = {each.id for each in self.history_parts}
        self.selected = [next((text for inner in (row, *elements_inside(look, row))
                               for _, text in _said(look, inner)), "")
                         for row in inside if row.selected and row.id not in in_history | in_field]
        # Groups say nothing, but what is in them does.
        self.unnamed = Counter(part.role for part in inside if part.id not in taken
                               and part.role != "AXGroup" and not _said(look, part))
        fixed = [(part, said) for part in (outermost, *inside)
                 if part.id not in taken and part.role != "AXWindow"
                 for said in _said(look, part) if not (_is_plain(look, part) and (
                     _is_live(said[1], self._is_named) or not is_typing and is_status(said[1])))]
        self.fixed = [said for _, said in fixed]
        # What lies over the history without being in it.
        places = [place for part in histories if (place := place_of(part))]
        self._floating = {said for part, said in fixed
                          if part.role == "AXButton" and (own_place := place_of(part))
                          and any(place.holds(own_place) for place in places)}
        names = [*self.selected, *(text for part, (_, text) in fixed if part.role == "AXHeading"
                                   or is_editable(part) and part.value
                                   or _is_in_a_list(look, part))]
        self.has_name = self._is_named or any(self._names(name) for name in names)

    def fixed_after(self, old: _Around, *, is_typing: bool) -> list[_Said]:
        """When typing in a named chat, without a button that has come over the history: "Jump to
        latest" appears whenever the user scrolls."""
        if not (is_typing and self._is_named):
            return self.fixed
        new = self._floating - set(old.fixed)
        return [said for said in self.fixed if said not in new]

    def _names(self, text: str) -> set[str]:
        return {word for word in _words_of(text) if len(word) > 1 and not word.isdecimal()
                } - _GENERIC_WORDS - self._app


def _is_high(part: Element, window: Element) -> bool:
    place, whole = place_of(part), place_of(window)
    return (place is not None and whole is not None
            and place.height >= _MIN_HISTORY_HEIGHT * whole.height)


def _shares_column(part: Element, field: Element) -> bool:
    place, own = place_of(part), place_of(field)
    if place is None or own is None:
        return False
    shared = min(_right(place), _right(own)) - max(place.x, own.x)
    return 2 * shared >= own.width


def _right(place: Rect) -> float:
    return place.x + place.width


def _is_in_a_list(look: Observation, part: Element) -> bool:
    return any(holder.role in LIST_ROLES for holder in elements_around(look, part))


def _said(look: Observation, part: Element) -> list[_Said]:
    if part.secure or part.role in STATE_ROLES - {"AXSwitch", "AXSlider"}:
        return []
    text = (" ".join(filter(None, (part.label, part.value)))
            if is_editable(part) or part.role in PRESSABLE_ROLES else part_text(part))
    # The page has the title of the window.
    line = one_line(without_unread_count(text) if part.role == "AXWebArea" else text)
    return [(part.role, line)] if line else []


def _said_in_history(look: Observation, part: Element) -> list[_Said]:
    """The names of the senders can be links; buttons are the same in every chat, and a recording
    that plays moves its slider."""
    if part.role in (PRESSABLE_ROLES | STATE_ROLES) - {"AXLink"}:
        return []
    return [said for said in _said(look, part) if not is_state(said[1])]


def _is_plain(look: Observation, part: Element) -> bool:
    """A heading, a control or a recipient can have the name of a state."""
    return part.role == "AXStaticText" and not _is_in_a_list(look, part)


def _is_live(text: str, is_named: bool) -> bool:
    """Whether a text outside the history changes on its own. Never a date or a time."""
    return bool(_LIVE.fullmatch(text)) or is_named and text.casefold() in _PRESENCE


def is_state(text: str) -> bool:
    has_time = bool(_TIME.search(text))
    words = [word for word in _words_of(_TIME.sub(" ", text)) if not word.isdecimal()]
    return (all(word in _STATES | _STATE_FILLERS for word in words)
            and (has_time or any(word in _STATES for word in words)))


def _goes_on(old: _Around, new: _Around) -> bool:
    """Whether the one history is the other moved up or down: what both show is the same without a
    gap, enough of it is telling, and it is more than half of what there is. In a group that is no
    list, a header or a recipient can stand as well: there texts may only come at the end."""
    one, other = old.history, new.history
    if one == other:
        return True
    is_list = old.can_scroll and new.can_scroll
    for shift in range(1 - len(other), len(one)) if is_list else (0,):
        shared = one[max(shift, 0):shift + len(other)]
        start = max(-shift, 0)
        if (shared == other[start:start + len(shared)]
                and _telling(shared, one, other) >= _MIN_TELLING
                and 2 * len(shared) > min(len(one), len(other))
                and (is_list or len(shared) == len(one))):
            return True
    return False


def _telling(shared: list[_Said], old: list[_Said], new: list[_Said]) -> int:
    """How many of the shared texts tell one chat from another: neither a single word ("Thanks")
    nor one that comes again and again, such as the name of a sender."""
    in_old, in_new = Counter(old), Counter(new)
    return sum(in_old[said] == in_new[said] == 1 and _word_count(said[1]) > 1 for said in shared)


def _words_of(text: str) -> list[str]:
    """Words and numbers. Vowel signs belong to their word, as in Hindi."""
    marked = "".join(char if unicodedata.category(char)[0] in "LMN" else " " for char in text)
    return marked.casefold().split()


def _word_count(text: str) -> int:
    """Chinese, Japanese and Thai have no spaces; there two signs count as a word."""
    return sum(max(1, sum(_has_no_spaces(char) for char in word) // 2)
               for word in _words_of(text))


def _has_no_spaces(char: str) -> bool:
    return any(first <= char <= last for first, last in (
        ("\u0e00", "\u0eff"), ("\u3040", "\u30ff"), ("\u3400", "\u9fff")))
