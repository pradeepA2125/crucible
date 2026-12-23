"""Whether a text field is still in the conversation, or the document, that the user saw on the
card.

There is one rule: everything around the field, up to the window or the dialog, must be as it was,
except for what changes by itself (see `passing`). Only a list over the field that is high enough
to scroll is compared differently, since it is the history of a chat: it may have moved, but some
of it must visibly go on from where it was. Where the window shows nothing that could tell one
conversation from another, that is a doubt, and the user is asked once more."""
from __future__ import annotations

from collections import Counter

from agentd.screen.belonging import DIALOG_ROLES, STATE_ROLES, with_groups
from agentd.screen.passing import is_passing, without_unread_count, words_of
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
)

# Nothing says that it is another conversation, and nothing that it is the same.
DOUBT = "no evidence"

_SCROLLING_ROLES = LIST_ROLES | {"AXScrollArea"}
# A lower list, such as the recipients of a mail, doesn't scroll.
_MIN_HISTORY_HEIGHT = 0.25
# So many telling texts must go on, and in a window that names nobody half of the history too:
# one message can be the same in two chats, but hardly two that stand in the same place.
_MIN_TELLING, _MIN_TELLING_UNNAMED = 2, 3
_MIN_SHARE_UNNAMED = 0.5
# In a title or a field these name no conversation.
_GENERIC_WORDS = frozenset((
    "a an the to for in on of at with and or your you my no here "
    "type write enter compose send reply start add say something someone anything search "
    "message messages text chat chats conversation comment comments direct dm group channel "
    "thread body subject from cc bcc note notes mail email inbox draft post edit untitled new "
    "window main").split())

_Said = tuple[str, str]  # the role, and what it says


def conversation_changes(
    field: Element, before: Observation, later: Element, after: Observation, *, can_grow: bool,
) -> tuple[str, ...]:
    """The checks that failed, by name only: they are for the log. `can_grow` is for a window whose
    history is no list: whether a text more around the field may be a new message in it."""
    old, new = _Around(before, field), _Around(after, later)
    can_grow = can_grow and old.history is None and new.history is None
    checks = {
        "app": (before.app.bundle_id or before.app.name) == (after.app.bundle_id or after.app.name),
        "window title": old.title == new.title,
        "surroundings": _is_same(old.fixed, new.fixed_as_in(old), can_grow=can_grow),
        "selected chat": old.selected == new.selected,
        "history": _goes_on(old, new),
    }
    failed = tuple(name for name, is_same in checks.items() if not is_same)
    if failed:
        return failed
    has_evidence = _telling(old.history or [], new.history or []) >= _MIN_TELLING or old.names_it
    return () if has_evidence and not (before.truncated or after.truncated) else (DOUBT,)


class _Around:
    """What stands around a field."""

    def __init__(self, look: Observation, field: Element) -> None:
        look = with_groups(look)
        own = element_by_id(look, field.id)
        assert own is not None
        window = look.elements[0]
        self.title = one_line(without_unread_count(look.window.title or ""))
        self._app = set(words_of(look.app.name))
        self.is_named = bool(self._names(field.label or "") & self._names(self.title))

        around = elements_around(look, own)
        outermost = next((each for each in reversed(around)
                          if each.role in DIALOG_ROLES or each.dialog), window)
        inside = elements_inside(look, outermost)
        lists: list[tuple[Element, list[Element]]] = []
        taken = {own.id, *(part.id for part in elements_inside(look, own))}
        holding = {each.id for each in around}
        for part in inside:  # the outermost list comes first
            if (part.id not in taken | holding and part.role in _SCROLLING_ROLES
                    and _is_high(part, window)):
                held = elements_inside(look, part)
                lists.append((part, held))
                taken |= {part.id, *(each.id for each in held)}
        # Without a list over the field none of them is known to be the history, so all count.
        histories = [held for part, held in lists if _shares_column(part, own)]
        beside = [held for part, held in lists if not _shares_column(part, own)]
        if not histories:
            taken = {own.id, *(part.id for part in elements_inside(look, own))}
        self._places = [place for part, _ in lists
                        if _shares_column(part, own) and (place := place_of(part))]
        self._fixed = [(part, text) for part in (outermost, *inside) if part.id not in taken
                       and part.role != "AXWindow" for text in _said(look, part)]
        # The names of the senders can be buttons, and other buttons are the same in every chat.
        self.history = [text for held in histories for part in held
                        if part.role not in PRESSABLE_ROLES - {"AXLink"}
                        for text in _said(look, part)] if histories else None
        # Of the chats beside it only which one is open: the first text of its row is its name.
        self.selected = [next(iter(text for each in (part, *elements_inside(look, part))
                                   for _, text in _said(look, each)), "")
                         for held in beside for part in held if part.selected]

    @property
    def fixed(self) -> list[_Said]:
        return [text for _, text in self._fixed]

    def fixed_as_in(self, old: _Around) -> list[_Said]:
        """In a named chat without a button that has come to float over the history, such as
        "Jump to latest"."""
        if not self.is_named:
            return self.fixed
        return [text for part, text in self._fixed if text in old.fixed
                or part.role != "AXButton" or not self._floats(part)]

    def _floats(self, button: Element) -> bool:
        place = place_of(button)
        return place is not None and any(each.holds(place) for each in self._places)

    @property
    def names_it(self) -> bool:
        """Whether the title, the open chat or a text beside the field is a name."""
        texts = [text for part, (_, text) in self._fixed
                 if part.role not in PRESSABLE_ROLES and not is_editable(part)]
        return any(self._names(text) for text in (self.title, *self.selected, *texts))

    def _names(self, text: str) -> set[str]:
        return {word for word in words_of(text) if len(word) > 1 and not word.isdecimal()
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


def _said(look: Observation, part: Element) -> list[_Said]:
    """What it says itself; nothing for what changes on its own. The text in another field is on
    the card already."""
    if (part.secure or part.role in STATE_ROLES
            or any(is_editable(each) for each in elements_around(look, part))):
        return []
    # The value of a button can be its state.
    is_control = is_editable(part) or part.role in PRESSABLE_ROLES
    line = without_unread_count(one_line(part.label or "" if is_control else part_text(part)))
    is_badge = line.isdecimal() and len(line) < 3 and part.role != "AXHeading"
    return [] if not line or is_badge or is_passing(line) else [(part.role, line)]


def _is_same(old: list[_Said], new: list[_Said], *, can_grow: bool) -> bool:
    if not can_grow:
        return old == new
    rest = iter(new)
    return all(text in rest for text in old)


def _goes_on(old: _Around, new: _Around) -> bool:
    """Whether the one history is the other moved up or down: what both show is the same without a
    gap, and it is enough. One that didn't change at all is no other one."""
    if old.history is None or new.history is None or old.history == new.history:
        return old.history == new.history
    one, other = old.history, new.history
    is_named = old.is_named
    for shift in range(1 - len(other), len(one)):
        shared = one[max(shift, 0):shift + len(other)]
        start = max(-shift, 0)
        if shared != other[start:start + len(shared)]:
            continue
        telling = _telling(one, other, shared)
        if telling >= _MIN_TELLING if is_named else (
                telling >= _MIN_TELLING_UNNAMED
                and len(shared) >= _MIN_SHARE_UNNAMED * min(len(one), len(other))):
            return True
    return False


def _telling(old: list[_Said], new: list[_Said], shared: list[_Said] | None = None) -> int:
    """How many of the shared texts tell one chat from another: neither a single word ("Thanks")
    nor one that comes again and again, such as the name of a sender."""
    in_old, in_new = Counter(old), Counter(new)
    return sum(1 for text in (old if shared is None else shared)
               if in_old[text] == in_new[text] == 1 and _word_count(text[1]) > 1)


def _word_count(text: str) -> int:
    """Chinese, Japanese and Thai have no spaces; there two signs count as a word."""
    return sum(max(1, sum(_has_no_spaces(char) for char in word) // 2) for word in words_of(text))


def _has_no_spaces(char: str) -> bool:
    return any(first <= char <= last for first, last in (
        ("\u0e00", "\u0eff"), ("\u3040", "\u30ff"), ("\u3400", "\u9fff")))
