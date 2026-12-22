"""What a button belongs to: whose request it answers, which entry it removes, what amount it
pays. The approval card shows it, and an approval counts only while it stays the same.

A look leaves out unnamed groups and only says where they were; here they are put back. Many
apps and all web pages in Chrome give no groups at all, so where things stand counts as well."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from itertools import zip_longest
from typing import Literal

from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    CONTROL_ROLES,
    ITEM_ROLES,
    LIST_ROLES,
    PRESSABLE_ROLES,
    Rect,
    element_by_id,
    elements_around,
    elements_inside,
    is_editable,
    part_text,
    place_of,
    texts_inside,
)

_PAGE_ROLES = frozenset({"AXWindow", "AXWebArea", "AXScrollArea"})
# What these say is their own state, not what stands next to them.
_STATE_ROLES = frozenset({
    "AXSlider", "AXSwitch", "AXIncrementor", "AXDisclosureTriangle", "AXScrollBar",
    "AXSplitter", "AXValueIndicator", "AXProgressIndicator", "AXBusyIndicator"})
_DIALOG_ROLES = frozenset({"AXSheet", "AXDialog", "AXSystemDialog"})
_BULLET_ROLE = "AXListMarker"
# A text of these words, fillers and numbers beside a Send button says how the draft is doing.
_STATUS_WORDS = frozenset((
    "saving saved draft unsaved typing edited syncing synced uploading uploaded loading offline "
    "online connecting connected characters character").split())
_STATUS_FILLERS = frozenset((
    "changes all not is last just now at a an few seconds second sec s ago min mins minute "
    "minutes m hour hours h am pm left remaining").split())
_EDGE = 1.0  # points neighbours may overlap
_SAME_GAP = 2.0  # points two gaps may differ and still look equal

# Where the texts of an entry stand that aren't on the line of its button.
Side = Literal["above", "below"]


@dataclass(frozen=True)
class _Text:
    element: Element
    text: str
    is_status: bool
    is_after: bool = False  # below the line of the button
    # It may as well belong to the entry above or below: it counts, but is shown only when it
    # is after the button, and then as "below it".
    is_doubtful: bool = False
    is_tool: bool = False  # a button beside Send: it counts, but isn't shown

    @property
    def is_shown(self) -> bool:
        return not self.is_tool and (self.is_after or not self.is_doubtful)

    @property
    def shown(self) -> str:
        return f"{self.text} (below it)" if self.is_doubtful else self.text


@dataclass(frozen=True)
class Belonging:
    """The texts that say what a control belongs to, nearest first."""
    texts: tuple[_Text, ...] = ()
    can_grow: bool = False  # whether a text more leaves it the same
    is_unclear: bool = False  # whether an equal control may be meant just as well

    @property
    def _compared(self) -> list[tuple[str, str]]:
        return [(each.element.role, each.text) for each in self.texts if not each.is_status]

    def is_same_as(self, later: Belonging) -> bool:
        """The one comparison, for finding a control again and for its card. Beside a message
        new texts may come in, since a chat goes on; every text that was there must still
        be there, unchanged and in its order. Where nothing was there, a new text can be the
        name of another chat, so that counts as a change."""
        if not (self.can_grow and later.can_grow and self._compared):
            return self._compared == later._compared
        rest = iter(later._compared)
        return all(text in rest for text in self._compared)

    @property
    def has_hidden_doubt(self) -> bool:
        return any(each.is_doubtful and not each.is_after for each in self.texts)

    def says_no_more_than(self, other: Belonging) -> bool:
        own, others = ({each.text for each in belonging._shown if not each.is_doubtful}
                       for belonging in (self, other))
        return own <= others

    @property
    def _shown(self) -> list[_Text]:
        """From both sides in turn, so that a long text on one side can't push out an amount on
        the other. The names of buttons come last: beside a message most are tools."""
        shown = [each for each in self.texts if each.is_shown]
        starts_after = bool(shown) and shown[0].is_after
        sides = ([each for each in shown if each.is_after is is_after]
                 for is_after in (starts_after, not starts_after))
        nearest = [each for pair in zip_longest(*sides) for each in pair if each is not None]
        return sorted(nearest, key=lambda each: each.element.role in PRESSABLE_ROLES - {"AXLink"})

    @property
    def was_cut(self) -> bool:
        return any(each.element.clipped for each in self._shown)

    def shown_without(self, known: Collection[str]) -> str:
        """`known` are the elements whose text is on the card already."""
        return ", ".join(dict.fromkeys(
            each.shown for each in self._shown if each.element.id not in known))


def _with_groups(look: Observation) -> Observation:
    """The look with its unnamed groups as elements, each before the first thing it holds."""
    groups = {group.id: group for group in look.groups}
    placed: set[str] = set()
    elements: list[Element] = []

    def put(group_id: str) -> None:
        if group_id not in groups or group_id in placed:
            return
        placed.add(group_id)
        group = groups[group_id]
        put(group.parent)
        elements.append(Element(
            id=group.id, parent=group.parent, role="AXGroup", frame=group.frame))

    for element in look.elements:
        if element.group in groups:
            put(element.group)
            element = element.model_copy(update={"parent": element.group})
        elements.append(element)
    return look.model_copy(update={"elements": elements})


def _is_status(text: str) -> bool:
    if any(unicodedata.category(char) == "Sc" for char in text):
        return False
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return (any(word in _STATUS_WORDS for word in words)
            and all(word in _STATUS_WORDS | _STATUS_FILLERS for word in words))


def _is_on_line(one: Rect | None, other: Rect | None) -> bool:
    if one is None or other is None:
        return False
    overlap = min(one.y + one.height, other.y + other.height) - max(one.y, other.y)
    return 2 * overlap >= min(one.height, other.height)


def _gap(one: Rect, following: Rect) -> float:
    """From one thing to the next in reading order. Going back up starts a new column."""
    if _is_on_line(one, following):
        return max(following.x - one.x - one.width, one.x - following.x - following.width, 0)
    if following.y + following.height <= one.y + _EDGE:
        return float("inf")
    return max(following.y - one.y - one.height, 0)


def _around_both(one: Rect, other: Rect) -> Rect:
    left, top = min(one.x, other.x), min(one.y, other.y)
    return Rect(left, top, max(one.x + one.width, other.x + other.width) - left,
                max(one.y + one.height, other.y + other.height) - top)


@dataclass(frozen=True)
class _Part:
    """Something between two entries: a text, a heading, or a command."""
    element: Element
    texts: tuple[_Text, ...]
    is_command: bool

    @property
    def is_heading(self) -> bool:
        return self.element.role == "AXHeading"


_Parts = list[_Part]


def _said_by(parts: Iterable[_Part]) -> list[_Text]:
    return [text for part in parts for text in part.texts]


def _without_direct_commands(parts: _Parts) -> _Parts:
    """Commands right beside a button belong to the same entry: "Deny" before "Approve"."""
    first = next((at for at, part in enumerate(parts) if part.texts), len(parts))
    return parts[first:]


def _until_command(parts: _Parts) -> _Parts:
    end = next((at for at, part in enumerate(parts) if part.is_command), len(parts))
    return parts[:end]


def _through_heading(parts: _Parts) -> _Parts:
    end = next((at for at, part in enumerate(parts) if part.is_heading), len(parts))
    return parts[:end + 1]


def _before_heading(parts: _Parts) -> _Parts:
    end = next((at for at, part in enumerate(parts) if part.is_heading), len(parts))
    return parts[:end]


class _Run:
    """The entries of one holder in reading order, and what stands between them: `between[n]`
    comes before entry n, and the last one after them all. An entry is a button, or the group or
    row it is in."""

    def __init__(self, entries: list[Element], between: list[_Parts], *,
                 has_equals: bool) -> None:
        self._has_equals = has_equals
        self._places = [place_of(entry) for entry in entries]
        self._between = between
        self._before_line: list[_Parts] = []  # on the line of the entry, nearest first
        self._after_line: list[_Parts] = []
        for at in range(len(entries)):
            before = [part for part in reversed(between[at]) if self._is_beside(part, at, at - 1)]
            after = [part for part in between[at + 1] if self._is_beside(part, at, at + 1)]
            self._before_line.append(before)
            self._after_line.append(after)
        self._rest = [
            [part for part in parts
             if not (at < len(entries) and part in self._before_line[at])
             and not (at > 0 and part in self._after_line[at - 1])]
            for at, parts in enumerate(between)]
        self._side = self._find_side()

    def _is_beside(self, part: _Part, at: int, neighbour: int) -> bool:
        """On the line of this entry, and not also on that of the one next to it."""
        place = place_of(part.element)
        return _is_on_line(place, self._places[at]) and not (
            0 <= neighbour < len(self._places) and _is_on_line(place, self._places[neighbour]))

    def of(self, at: int, *, needs_after: bool) -> list[_Text]:
        """What the entry says itself comes from the caller; these are the texts around it. A
        text after the last entry counts only for one that says nothing itself."""
        line = self._on_line(at)
        if (not line and at > 0 and not _said_by(self._between[at])
                and _is_on_line(self._places[at], self._places[at - 1])):
            # Two buttons side by side, after one text.
            return self.of(at - 1, needs_after=needs_after)
        end = self._end_of_line(at)
        is_last = end + 1 == len(self._places)
        after = self._after(end, is_own=self._side == "below" or not self._has_equals)
        if self._side is None:
            doubtful = _said_by(part for parts in self._near(end) for part in parts)
            known = {text.element.id for text in after}
            return line + after + [replace(text, is_doubtful=True) for text in doubtful
                                   if text.element.id not in known]
        if self._side == "below":
            return line + after + self._above(0)
        # Above the next entry is what belongs to that one.
        return line + self._above(at) + (after if is_last and needs_after else [])

    def _end_of_line(self, at: int) -> int:
        """The last of the buttons side by side from this one on: what is below them is below
        each of them."""
        end = at
        while (end + 1 < len(self._places) and not _said_by(self._between[end + 1])
               and _is_on_line(self._places[end], self._places[end + 1])):
            end += 1
        return end

    def _near(self, at: int) -> list[_Parts]:
        """What stands before and right after an entry, without what is over the heading of the
        first entry or under a heading after the last one."""
        near = self._rest[:at + 2]
        near[0] = _through_heading(near[0][::-1])[::-1]
        if at + 1 == len(self._places):
            near[-1] = _before_heading(near[-1])
        return near

    def _after(self, at: int, *, is_own: bool) -> list[_Text]:
        """The texts below the line of the button, up to a heading, a command, or where the next
        entry may begin."""
        parts = self._rest[at + 1]
        if at + 1 == len(self._places):
            parts = _until_command(_without_direct_commands(parts))
        elif self._side is None:
            parts = parts[:self._first_break(at + 1)]
        own = _before_heading(parts)
        line = self._line(at)
        places = [place_of(part.element) for part in own]
        higher = next((n for n, place in enumerate(places) if line and place
                       and place.y + place.height <= line.y + _EDGE), len(own))
        return [replace(text, is_after=True, is_doubtful=not is_own)
                for text in _said_by(own[:higher])]

    def _first_break(self, at: int) -> int:
        """How many of the parts before an entry can still be of the one above it."""
        gaps = self._gaps(at)
        return next((n for n, gap in enumerate(gaps)
                     if n > 0 and gap >= max(gaps) - _SAME_GAP), 1)

    def _on_line(self, at: int) -> list[_Text]:
        """A text beyond another command on the line may be that one's, so it isn't shown."""
        before = _without_direct_commands(self._before_line[at])
        after = self._after_line[at]
        if not _said_by(before):
            return self._up_to_command(_without_direct_commands(after))
        own_after = self._up_to_command(after)
        # Between two buttons, with a text before the first: it may be the second one's.
        if self._has_equals and any(part.is_command for part in after):
            own_after = [replace(text, is_doubtful=True) for text in own_after]
        return self._up_to_command(before) + own_after

    @staticmethod
    def _up_to_command(parts: _Parts) -> list[_Text]:
        own = _until_command(parts)
        return _said_by(own) + [
            replace(text, is_doubtful=True) for text in _said_by(parts[len(own):])]

    def _above(self, at: int) -> list[_Text]:
        """Entries under one name have only the first of them right below it."""
        for entry in range(at, -1, -1):
            parts = self._rest[entry][::-1]
            if entry == 0:
                parts = _until_command(_without_direct_commands(parts))
            if texts := _said_by(_through_heading(parts)):
                return texts
        return []

    def _find_side(self) -> Side | None:
        """Whether the texts between two entries belong to the lower or the upper one. None when
        that can't be told, or isn't the same for all of them."""
        sides = {self._side_between(at) for at in range(1, len(self._places))
                 if _said_by(self._rest[at])}
        if len(sides) > 1:
            return None
        return next(iter(sides), "above")

    def _side_between(self, at: int) -> Side | None:
        parts = self._rest[at]
        upper = _before_heading(parts)
        if len(upper) < len(parts):  # what follows a heading is under it
            lower = [part for part in parts[len(upper):] if not part.is_heading]
            has_upper, has_lower = bool(_said_by(upper)), bool(_said_by(lower))
            if has_upper and has_lower:
                return None
            return "below" if has_upper else "above"
        gaps = self._gaps(at)
        widest = [gap >= max(gaps) - _SAME_GAP for gap in gaps] if gaps else []
        at_the_ends = self._side_at_the_ends()
        if widest.count(True) != 1 or not (widest[0] or widest[-1]):
            return at_the_ends
        side: Side = "above" if widest[0] else "below"
        return side if at_the_ends in (side, None) else None

    def _gaps(self, at: int) -> list[float]:
        places = [self._line(at - 1), *(place_of(part.element) for part in self._rest[at]),
                  self._line(at)]
        known = [place for place in places if place is not None]
        if len(known) < len(places):
            return []
        return [_gap(one, following) for one, following in zip(known, known[1:], strict=False)]

    def _line(self, at: int) -> Rect | None:
        line = self._places[at]
        for part in (*self._before_line[at], *self._after_line[at]):
            place = place_of(part.element)
            if line is not None and place is not None:
                line = _around_both(line, place)
        return line

    def _side_at_the_ends(self) -> Side | None:
        """The first entry has a text above it, or the last one below it, but not both."""
        first, last = self._rest[0][::-1], self._rest[-1]
        has_first, has_last = (
            bool(_said_by(_before_heading(_until_command(_without_direct_commands(parts)))))
            for parts in (first, last))
        if has_first == has_last:
            return None
        return "above" if has_first else "below"


class _Search:
    """What each of several equal controls belongs to, in one look. There is one rule, for every
    press and for both the card and the comparison:

    Go outward from the control through the groups, rows and cells that hold it, and take the
    label and the texts of each. One that also holds another equal control is shared, and so is
    a list: of it take the label and the texts around the control's own entry (`_Run`). The
    search ends at a page, window, scroll area, sheet or dialog, at an item that covers more
    than half of the window, and at one that holds the field being written; of that last one it
    also takes the texts around, and the label unless it is a page.

    Nothing in a look tells a name from a counter, so what stands in this range counts."""

    def __init__(self, look: Observation, controls: list[Element], written: Element | None,
                 is_command: Callable[[Element], bool], *, is_message: bool) -> None:
        self._look = look
        self._is_command = is_command
        self._is_message = is_message
        self._controls = {control.id for control in controls}
        self._holds_control = Counter(
            holder.id for control in controls
            for holder in (control, *elements_around(look, control)))
        self._holds_written = {
            holder.id for holder in elements_around(look, written)} if written else set()
        self._in_controls = self._ids_inside(self._is_control)
        self._in_pages = self._ids_inside(self._is_page)

    def _ids_inside(self, is_holder: Callable[[Element], bool]) -> dict[str, str]:
        """The elements inside such a holder, with the innermost one."""
        inside: dict[str, str] = {}
        for element in self._look.elements:
            if is_holder(element):
                inside.update((held.id, element.id)
                              for held in elements_inside(self._look, element))
        return inside

    @staticmethod
    def _is_page(element: Element) -> bool:
        return element.role in _PAGE_ROLES | _DIALOG_ROLES or element.dialog

    @staticmethod
    def _is_control(element: Element) -> bool:
        return (element.role in _STATE_ROLES or element.role in CONTROL_ROLES - {"AXImage"}
                or is_editable(element) or element.secure)

    def _text(self, element: Element) -> tuple[_Text, ...]:
        """In a chat the names of the senders can be buttons, so beside a message a button is
        read like a text."""
        if (element.id in self._in_controls or element.role in _PAGE_ROLES
                or element.role == _BULLET_ROLE):
            return ()
        if self._is_control(element):
            if not self._is_message or element.role not in PRESSABLE_ROLES:
                return ()
            text = part_text(element) or " ".join(texts_inside(self._look, element))
        elif element.role == "AXHeading":  # its value can be its level
            text = element.label or element.value or ""
        else:
            text = part_text(element)
        line = one_line(text)
        return (_Text(element, line, self._is_message and _is_status(line)),) if line else ()

    def _texts(self, elements: Iterable[Element]) -> list[_Text]:
        return [text for element in elements for text in self._text(element)]

    def of(self, control: Element) -> Belonging:
        inside = elements_inside(self._look, control)
        texts = self._texts([control, *inside]) if control.role in ITEM_ROLES else []
        taken = {control.id, *(part.id for part in inside)}
        for holder in reversed(elements_around(self._look, control)):
            is_last = self._ends_at(holder)
            if not is_last and holder.role not in ITEM_ROLES | LIST_ROLES:
                continue  # such as a toolbar: its texts are those of the item around it
            label = [] if holder.role in _PAGE_ROLES else self._texts([holder])
            inside = elements_inside(self._look, holder)
            if is_last or self._is_shared(holder):
                texts += self._around_entry(control, holder, inside, needs_after=not texts)
                texts += label
            else:
                texts += label + self._texts(part for part in inside if part.id not in taken)
            if is_last:
                break
            taken |= {holder.id, *(part.id for part in inside)}
        texts = [replace(text, is_tool=self._is_tool(text.element, control)) for text in texts]
        return Belonging(tuple({each.element.id: each for each in texts}.values()),
                         can_grow=self._is_message)

    def _is_tool(self, element: Element, control: Element) -> bool:
        return (self._is_message and element.role == "AXButton"
                and _is_on_line(place_of(element), place_of(control)))

    def _ends_at(self, holder: Element) -> bool:
        return (self._is_page(holder) or holder.id in self._holds_written
                or self._covers_half(holder))

    def _covers_half(self, holder: Element) -> bool:
        window, place = place_of(self._look.elements[0]), place_of(holder)
        if window is None or place is None:
            return False
        shared = window.shared_with(place)
        return shared is not None and 2 * shared.area > window.area

    def _is_shared(self, holder: Element) -> bool:
        return holder.role in LIST_ROLES or self._holds_control[holder.id] > 1

    def _around_entry(self, control: Element, holder: Element, inside: list[Element],
                      *, needs_after: bool) -> list[_Text]:
        entry_of = self._entries(holder, inside)
        own = entry_of.get(control.id)
        if own is None:  # not known what stands beside it
            return []
        page = self._in_pages.get(own)
        entries: list[Element] = []
        between: list[_Parts] = [[]]
        for part in inside:
            if entry_of.get(part.id) == part.id:
                entries.append(part)
                between.append([])
            elif (part.id not in entry_of and not self._is_page(part)
                  and self._in_pages.get(part.id) == page):
                between[-1] += self._part(part)
        run = _Run(entries, between, has_equals=max(len(self._controls), len(entries)) > 1)
        at = next(at for at, entry in enumerate(entries) if entry.id == own)
        return run.of(at, needs_after=needs_after)

    def _entries(self, holder: Element, inside: list[Element]) -> dict[str, str]:
        """For all that lies in an entry of this holder: the id of the entry."""
        entry_of: dict[str, str] = {}
        plain = {holder.id}  # it, and what in it is no item of its own, such as a toolbar
        for part in inside:
            if part.parent in entry_of:
                entry_of[part.id] = entry_of[part.parent]
            elif part.parent in plain:
                is_item = part.role in ITEM_ROLES | LIST_ROLES
                has_control = bool(self._holds_control[part.id])
                if has_control and self._is_page(part):
                    continue  # another page, with its own buttons
                if (has_control and (is_item or part.id in self._controls)) or (
                        holder.role in LIST_ROLES and part.role in ITEM_ROLES):
                    entry_of[part.id] = part.id
                elif not is_item:
                    plain.add(part.id)
        return entry_of

    def _part(self, element: Element) -> _Parts:
        texts = self._text(element)
        is_command = (not self._is_message and element.id not in self._in_controls
                      and element.role in PRESSABLE_ROLES
                      and (element.role != "AXLink" or self._is_command(element)))
        if not texts and not is_command:
            return []
        return [_Part(element, () if is_command else texts, is_command)]


def belongings_of(
    look: Observation, controls: list[Element], written: Element | None,
    is_command: Callable[[Element], bool], *, is_message: bool,
) -> dict[str, Belonging]:
    """What each of several equal controls (all there are, see `equal_controls`) belongs to, by
    its id. `written` is the field being written, `is_message` whether a press on them sends it.
    `is_command` tells a link that does something from one that is a text."""
    look = _with_groups(look)
    ids = {control.id for control in controls}
    controls = [element for element in look.elements if element.id in ids]
    if written is not None:
        written = element_by_id(look, written.id)
    search = _Search(look, controls, written, is_command, is_message=is_message)
    found = {control.id: search.of(control) for control in controls}
    return {id: replace(own, is_unclear=_is_unclear(own, [
        other for other_id, other in found.items() if other_id != id]))
        for id, own in found.items()}


def _is_unclear(own: Belonging, others: list[Belonging]) -> bool:
    return bool(others) and (
        own.has_hidden_doubt or any(own.says_no_more_than(other) for other in others))


def text_around_all(look: Observation, controls: list[Element]) -> str:
    """All the text of the smallest item that holds every one of them. Empty without one."""
    look, ids = _with_groups(look), {control.id for control in controls}
    chains = [elements_around(look, element)[::-1] for element in look.elements
              if element.id in ids]
    shared = set.intersection(*({holder.id for holder in chain} for chain in chains))
    holder = next((holder for holder in chains[0] if holder.id in shared), None)
    if holder is None or holder.role not in ITEM_ROLES:
        return ""
    return ", ".join(one_line(part_text(part))
                     for part in (holder, *elements_inside(look, holder)))
