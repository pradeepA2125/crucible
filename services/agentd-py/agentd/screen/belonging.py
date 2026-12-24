"""What a button belongs to: whose request it answers, which entry it removes, what amount it
pays. The approval card shows it, and an approval counts only while it stays the same.

A look leaves out unnamed groups and only says where they were; here they are put back. Many
apps and all web pages in Chrome give no groups at all, so where things stand counts as well."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from itertools import zip_longest

from agentd.screen.effects import is_formatting, is_known_tool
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
STATE_ROLES = frozenset({
    "AXSlider", "AXSwitch", "AXIncrementor", "AXDisclosureTriangle", "AXScrollBar",
    "AXSplitter", "AXValueIndicator", "AXProgressIndicator", "AXBusyIndicator"})
# What the user can tick. What one that is ticked does is not known.
_OPTION_ROLES = frozenset({"AXCheckBox", "AXRadioButton", "AXSwitch"})
DIALOG_ROLES = frozenset({"AXSheet", "AXDialog", "AXSystemDialog"})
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
    is_ticked: bool = False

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
    # The other texts up to the equal controls before and after it. How they divide among the
    # controls is a guess, so they are never shown, but a change in them counts.
    nearby: tuple[_Text, ...] = ()
    is_unknown: bool = False  # what it belongs to could not be read
    # A key acts on the field with the cursor, and conversation.py compares what is around that.
    is_for_a_key: bool = False

    def is_same_as(self, later: Belonging) -> bool:
        """Whether an approval for the one is one for the other: nothing changed in what it
        belongs to, nor in what may belong to it as well."""
        if self.is_for_a_key and later.is_for_a_key:
            return self._options == later._options
        can_grow = self.can_grow and later.can_grow
        return self.says_the_same_as(later) and _is_same(
            _compared(self.nearby), _compared(later.nearby), can_grow=can_grow)

    def says_the_same_as(self, later: Belonging) -> bool:
        """The same without the texts nearby: such controls can't be told apart by what they
        belong to. Where nothing was beside a message, a new text can be the name of another
        chat, so that counts as a change."""
        can_grow = self.can_grow and later.can_grow and bool(_compared(self.texts))
        own, others = self._but_known_tools, later._but_known_tools
        # The rest beside Send may be a person or a file, so there nothing may come in.
        return ([each.text for each in own if each.is_tool]
                == [each.text for each in others if each.is_tool]
                and _is_same(_compared(own), _compared(others), can_grow=can_grow))

    @property
    def _but_known_tools(self) -> list[_Text]:
        """Known tools beside Send come and go while one types."""
        return [each for each in self.texts if not (each.is_tool and is_known_tool(each.text))]

    @property
    def has_hidden_doubt(self) -> bool:
        return any(each.is_doubtful and not each.is_after for each in self.texts)

    @property
    def has_ticked(self) -> bool:
        return any(each.is_ticked for each in (*self.texts, *self.nearby))

    @property
    def _options(self) -> list[str]:
        return [each.text for each in self.texts if each.element.role in _OPTION_ROLES]

    @property
    def hidden_names(self) -> list[str]:
        """The names of the buttons beside Send, which `shown_without` leaves out."""
        return [each.text for each in self.texts if each.is_tool]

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


def _compared(texts: Iterable[_Text]) -> list[tuple[str, str]]:
    return [(each.element.role, each.text) for each in texts if not each.is_status]


def _is_same(own: list[tuple[str, str]], later: list[tuple[str, str]], *, can_grow: bool) -> bool:
    """Beside a message new texts may come in, since a chat goes on; every text that was there
    must still be there, unchanged and in its order."""
    if not can_grow:
        return own == later
    rest = iter(later)
    return all(text in rest for text in own)


def with_groups(look: Observation) -> Observation:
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
    return look.model_copy(update={"elements": elements, "groups": []})


def is_status(text: str) -> bool:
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


def _until_command(parts: _Parts) -> _Parts:
    """Commands right beside a button belong to the same entry: "Deny" before "Approve"."""
    first = next((at for at, part in enumerate(parts) if part.texts), len(parts))
    end = next((at for at, part in enumerate(parts) if at > first and part.is_command),
               len(parts))
    return parts[first:end]


def _heading_at(parts: _Parts) -> int | None:
    return next((at for at, part in enumerate(parts) if part.is_heading), None)


_Span = tuple[float, float]


def _spans(places: list[Rect]) -> tuple[list[_Span], list[_Span]]:
    """What they cover across and down."""
    return ([(place.x, place.x + place.width) for place in places],
            [(place.y, place.y + place.height) for place in places])


def _widest_gap(spans: list[_Span]) -> float:
    widest, end = 0.0, min(start for start, _ in spans)
    for start, stop in sorted(spans):
        widest, end = max(widest, start - end), max(end, stop)
    return widest


class _Box:
    """What one entry covers, and how far apart its parts are, across and down."""

    def __init__(self, places: list[Rect]) -> None:
        self._sides = [
            (min(start for start, _ in spans), max(end for _, end in spans), _widest_gap(spans))
            for spans in _spans(places)]

    def distances(self, other: _Box) -> list[float]:
        return [max(there[0] - here[1], here[0] - there[1])
                for here, there in zip(self._sides, other._sides, strict=True)]

    def margin(self, other: _Box) -> float:
        """How much farther apart the two are than their own parts, in the better direction."""
        return max(distance - max(here[2], there[2]) for distance, here, there in zip(
            self.distances(other), self._sides, other._sides, strict=True))

    def overlaps(self, other: _Box) -> bool:
        return max(self.distances(other)) < -_EDGE


@dataclass
class _Entry:
    """One control, or some side by side with nothing between, and the texts it may have. What
    stands above the first entry of a section and below the last one can be more than its own."""
    places: list[Rect | None]
    above: _Parts = field(default_factory=list)
    below: _Parts = field(default_factory=list)
    headings: _Parts = field(default_factory=list)  # over the section
    is_first: bool = False
    is_last: bool = False


@dataclass(frozen=True)
class _Division:
    """One way to divide the run: the texts above and below each control."""
    above: list[_Parts]
    below: list[_Parts]
    most_above: int  # that an entry inside the run has
    left_over: int
    boxes: list[_Box] | None  # None without places
    margin: float

    def own(self, at: int) -> _Parts:
        return self.above[at] + self.below[at]

    def is_beaten_by(self, other: _Division) -> bool:
        is_as_good = (other.left_over <= self.left_over
                      and other.margin >= self.margin - _SAME_GAP)
        return is_as_good and (other.left_over < self.left_over
                               or other.margin > self.margin + _SAME_GAP)


def _over_and_under(count: int, others: list[int]) -> int:
    """How many texts more than all of the others, or fewer than any."""
    return max(count - max(others), min(others) - count, 0) if others else 0


class _Run:
    """The entries of one holder in reading order, and what stands between them: `between[n]`
    comes before entry n, and the last one after them all.

    The run is divided as a whole. Every control has the same number of texts below it, or the
    same number above it, whatever that number is. Of these divisions the ones count whose
    entries don't overlap. The best leaves the fewest texts over at the ends, and its entries
    lie farthest apart compared with the parts inside them. When no division is best in both,
    only what all of the good ones say is known."""

    def __init__(self, controls: list[list[Rect | None]], between: list[_Parts], *,
                 has_equals: bool) -> None:
        self._has_equals = has_equals
        self._entries = [_Entry(places) for places in controls]
        self._between = between
        first, last = self._entries[0], self._entries[-1]
        first.is_first = last.is_last = True
        gaps = between[1:-1]
        self._is_named_by_headings = bool(gaps) and all(
            _heading_at(gap) is not None for gap in gaps)
        self._set_above(first, _until_command(between[0][::-1])[::-1])
        self._set_below(last, self._until_back_up(_until_command(between[-1])))
        self._inner: dict[int, _Parts] = {}  # by the entry above
        for at, gap in enumerate(gaps):
            texts = [part for part in gap if part.texts]
            if _heading_at(texts) is None or self._is_named_by_headings:
                self._inner[at] = texts
                continue
            self._entries[at].is_last = self._entries[at + 1].is_first = True
            self._set_below(self._entries[at], texts)
            self._set_above(self._entries[at + 1], texts)
        self._divisions = self._best_divisions() if gaps else []

    def _until_back_up(self, parts: _Parts) -> _Parts:
        """Up to a text that is again above the last control, such as the title of the window,
        which can come last in a look."""
        line = self._entries[-1].places[0]
        places = [line, *(place_of(part.element) for part in parts)]
        for at, (before, place) in enumerate(zip(places[1:], places[2:], strict=False), 1):
            if (line and before and place
                    and place.y + place.height <= min(before.y, line.y) + _EDGE):
                return parts[:at]
        return parts

    def _set_above(self, entry: _Entry, parts: _Parts) -> None:
        from_end = _heading_at(parts[::-1])
        start = 0 if from_end is None else len(parts) - from_end
        if self._is_named_by_headings:
            entry.above = parts[max(start - 1, 0):]
            return
        entry.above, entry.headings = parts[start:], parts[max(start - 1, 0):start]

    def _set_below(self, entry: _Entry, parts: _Parts) -> None:
        end = _heading_at(parts)
        if end is not None and self._is_named_by_headings:
            after = _heading_at(parts[end + 1:])
            end = None if after is None else end + 1 + after
        entry.below = parts[:end]

    def _best_divisions(self) -> list[_Division]:
        most = max(len(gap) for gap in self._inner.values())
        sizes = [len(gap) for gap in self._inner.values()]
        cuts = {cut for count in range(most + 1) for cut in (
            tuple(min(size, count) for size in sizes),
            tuple(max(size - count, 0) for size in sizes))}
        found = [division for cut in sorted(cuts)
                 if (division := self._divide(dict(zip(self._inner, cut, strict=True))))]
        return [one for one in found if not any(one.is_beaten_by(other) for other in found)]

    def _divide(self, cuts: dict[int, int]) -> _Division | None:
        """`cuts` has for each gap how many of its texts belong to the entry above it."""
        counts_below = list(cuts.values())
        counts_above = [len(self._inner[at]) - cut for at, cut in cuts.items()]
        most_above, most_below = max(counts_above), max(counts_below)
        above, below, left_over = [], [], 0
        for at, entry in enumerate(self._entries):
            if entry.is_first:
                above.append(entry.above[max(len(entry.above) - most_above, 0):])
                left_over += _over_and_under(len(entry.above), counts_above)
            else:
                above.append(self._inner[at - 1][cuts[at - 1]:])
            if entry.is_last:
                below.append(entry.below[:most_below])
                left_over += _over_and_under(len(entry.below), counts_below)
            else:
                below.append(self._inner[at][:cuts[at]])
        boxes = self._boxes(above, below)
        if boxes is None:
            return _Division(above, below, most_above, left_over, None, 0)
        pairs = [(one, other) for at, one in enumerate(boxes) for other in boxes[at + 1:]]
        if any(one.overlaps(other) for one, other in pairs):
            return None
        return _Division(above, below, most_above, left_over, boxes,
                         min(one.margin(other) for one, other in pairs))

    def _boxes(self, above: list[_Parts], below: list[_Parts]) -> list[_Box] | None:
        boxes = []
        for entry, *parts in zip(self._entries, above, below, strict=True):
            places = entry.places + [place_of(part.element) for own in parts for part in own]
            known = [place for place in places if place is not None]
            if len(known) < len(places):
                return None
            boxes.append(_Box(known))
        return boxes

    def of(self, at: int, *, needs_below: bool) -> list[_Text]:
        """What the entry says itself comes from the caller; these are the texts around it. A
        text below the last entry that is more than its own counts only for one that says
        nothing itself."""
        entry = self._entries[at]
        if len(self._entries) == 1:
            return self._of_the_only_one(entry, needs_below=needs_below)
        if len(self._divisions) != 1:
            return self._of_an_unclear_one(at)
        division = self._divisions[0]
        shared, doubtful = self._shared(at, division)
        more = entry.below[len(division.below[at]):] if entry.is_last and needs_below else []
        return (self._in_order(entry, division.above[at], division.below[at])
                + _said_by(shared) + _doubtful(doubtful) + _doubtful(more, is_after=True))

    def _of_the_only_one(self, entry: _Entry, *, needs_below: bool) -> list[_Text]:
        line = self._line(entry)
        beside = [part for part in entry.below if _is_on_line(place_of(part.element), line)]
        below = [part for part in entry.below if part not in beside] if needs_below else []
        own = self._in_order(entry, entry.above, beside + ([] if self._has_equals else below))
        rest = [part for parts in self._between for part in parts
                if part not in entry.above and part not in beside
                and _is_on_line(place_of(part.element), line)]
        return (own + _said_by(entry.headings)
                + (_doubtful(below, is_after=True) if self._has_equals else [])
                + _doubtful(rest))

    def _of_an_unclear_one(self, at: int) -> list[_Text]:
        entry, divisions = self._entries[at], self._divisions
        known = [part for part in (divisions[0].own(at) if divisions else [])
                 if all(part in division.own(at) for division in divisions)]
        below = [part for part in (entry.below if entry.is_last else self._inner[at])
                 if part not in known and any(part in each.below[at] for each in divisions)]
        near = [part for one in self._entries[:at + 1] for part in one.headings + one.above]
        near += [part for gap in range(at + 1) for part in self._inner.get(gap, [])]
        near += entry.below
        return (self._in_order(entry, known, []) + _doubtful(below, is_after=True)
                + _doubtful(part for part in near if part not in known and part not in below))

    def _shared(self, at: int, division: _Division) -> tuple[_Parts, _Parts]:
        """What stands over all entries of the section, and what may be over this one but may as
        well be a line more of another entry."""
        start = next(n for n in range(at, -1, -1) if self._entries[n].is_first)
        first = self._entries[start]
        more = first.above[:len(first.above) - len(division.above[start])][::-1]
        if at == start:
            return more + first.headings, []
        doubtful: _Parts = []
        if more and not self._is_apart(more[0], start, division):
            more, doubtful = [], more
        if not division.above[at] and division.most_above:
            doubtful += next((above for above in division.above[at - 1::-1] if above), [])[::-1]
        return more + first.headings, doubtful

    @staticmethod
    def _is_apart(part: _Part, start: int, division: _Division) -> bool:
        """Whether a text over the first entry is as far from it as the entries are apart."""
        place, boxes = place_of(part.element), division.boxes
        if boxes is None or place is None or not division.most_above:
            return True
        nearest = min(max(boxes[start].distances(box)) for box in boxes if box is not boxes[start])
        return max(_Box([place]).distances(boxes[start])) + _SAME_GAP >= nearest

    @staticmethod
    def _line(entry: _Entry) -> Rect | None:
        return entry.places[0]

    def _in_order(self, entry: _Entry, above: _Parts, below: _Parts) -> list[_Text]:
        """First what is on the line of the control, then the rest, nearest first."""
        line = self._line(entry)
        parts = [(part, False) for part in reversed(above)] + [(part, True) for part in below]
        beside = [part for part, _ in parts if _is_on_line(place_of(part.element), line)]
        return _said_by(beside) + [
            replace(text, is_after=is_after) for part, is_after in parts if part not in beside
            for text in part.texts]


def _doubtful(parts: Iterable[_Part], *, is_after: bool = False) -> list[_Text]:
    return [replace(text, is_doubtful=True, is_after=is_after) for text in _said_by(parts)]


def _covers_half(look: Observation, holder: Element) -> bool:
    window, place = place_of(look.elements[0]), place_of(holder)
    if window is None or place is None:
        return False
    shared = window.shared_with(place)
    return shared is not None and 2 * shared.area > window.area


class _Search:
    """What each of several equal controls belongs to, in one look. There is one rule, for every
    press and for both the card and the comparison:

    Go outward from the control through the groups, rows and cells that hold it, and take the
    label and the texts of each. One that also holds another equal control is shared, and so is
    a list: of it take the label and the texts around the control's own entry (`_Run`). The
    search ends at a page, window, scroll area, sheet or dialog, at an item that covers more
    than half of the window, and at one that holds the field being written; of that last one it
    also takes the texts around, and the label unless it is a page.

    Nothing in a look tells a name from a counter, so what stands in this range counts.

    The comparison also has all that stands between the control and the equal ones next to it
    (`_nearby`), since a list can be divided wrongly."""

    def __init__(self, look: Observation, controls: list[Element], written: Element | None,
                 is_command: Callable[[Element], bool], *, is_message: bool) -> None:
        self._look = look
        self._is_command = is_command
        self._is_message = is_message
        self._controls = {control.id for control in controls}
        self._in_order = controls
        self._holds_control = Counter(
            holder.id for control in controls
            for holder in (control, *elements_around(look, control)))
        self._holds_written = {
            holder.id for holder in elements_around(look, written)} if written else set()
        self._in_controls = self._ids_inside(self._is_control)
        self._in_pages = self._ids_inside(self._is_page)
        self._in_headings = self._ids_inside(  # which say it all themselves
            lambda element: element.role == "AXHeading" and bool(self._text(element)))
        self._places = {element.id: at for at, element in enumerate(look.elements)}
        self._runs: dict[tuple[str, str | None], tuple[_Run, dict[str, int]]] = {}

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
        return element.role in _PAGE_ROLES | DIALOG_ROLES or element.dialog

    @staticmethod
    def _is_control(element: Element) -> bool:
        return (element.role in STATE_ROLES or element.role in CONTROL_ROLES - {"AXImage"}
                or is_editable(element) or element.secure)

    def _text(self, element: Element) -> tuple[_Text, ...]:
        """In a chat the names of the senders can be buttons, so beside a message a button is
        read like a text."""
        if (element.id in self._in_controls or element.role in _PAGE_ROLES
                or element.role == _BULLET_ROLE):
            return ()
        if element.role in _OPTION_ROLES and not element.secure:
            return self._option(element)
        if self._is_control(element):
            if not self._is_message or element.role not in PRESSABLE_ROLES:
                return ()
            text = part_text(element) or " ".join(texts_inside(self._look, element))
        elif element.role == "AXHeading":  # its value can be its level
            text = element.label or element.value or ""
        else:
            text = part_text(element)
        line = one_line(text)
        return (_Text(element, line, self._is_message and is_status(line)),) if line else ()

    def _option(self, element: Element) -> tuple[_Text, ...]:
        is_ticked = element.selected or (element.value or "0").casefold() not in ("0", "false", "")
        if not self._is_message and not is_ticked:
            return ()  # every row of a list can have one
        name = one_line(element.label or " ".join(texts_inside(self._look, element)))
        state = "ticked" if is_ticked else "not ticked"
        return (_Text(element, f"{name or 'An option'} ({state})", is_status=False,
                      is_ticked=is_ticked and not (self._is_message and is_formatting(name))),)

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
                texts += self._around_entry(control, holder, inside, needs_below=not texts)
                texts += label
            else:
                texts += label + self._texts(part for part in inside if part.id not in taken)
            if is_last:
                break
            taken |= {holder.id, *(part.id for part in inside)}
        texts = [replace(text, is_tool=self._is_tool(text.element, control)) for text in texts]
        own = {each.element.id: each for each in texts}
        return Belonging(
            tuple(own.values()), can_grow=self._is_message,
            nearby=tuple(each for each in self._nearby(control) if each.element.id not in own))

    def _nearby(self, control: Element) -> list[_Text]:
        """The texts between the equal control before and the one after, on the same page. What
        is in an item together with only one of those two is that one's."""
        page = self._in_pages.get(control.id)
        equals = [each for each in self._in_order if self._in_pages.get(each.id) == page]
        at = next(n for n, each in enumerate(equals) if each.id == control.id)
        before, after = equals[max(at - 1, 0)], equals[min(at + 1, len(equals) - 1)]
        theirs = {held for each in (before, after) if each is not control
                  for held in self._item_apart_from(each, control)}
        start, end = self._places[before.id], self._places[after.id]
        return self._texts(
            part for part in self._look.elements[start + 1:end]
            if part.id not in theirs and part.id not in self._in_headings
            and self._in_pages.get(part.id) == page)

    def _item_apart_from(self, other: Element, control: Element) -> set[str]:
        """The largest item that holds the other control and not this one, with all in it."""
        around = {holder.id for holder in elements_around(self._look, control)}
        item = next((holder for holder in elements_around(self._look, other)
                     if holder.id not in around and holder.role in ITEM_ROLES | LIST_ROLES), None)
        if item is None:
            return set()
        return {item.id, *(part.id for part in elements_inside(self._look, item))}

    def _is_tool(self, element: Element, control: Element) -> bool:
        return (self._is_message and element.role == "AXButton"
                and _is_on_line(place_of(element), place_of(control)))

    def _ends_at(self, holder: Element) -> bool:
        return (self._is_page(holder) or holder.id in self._holds_written
                or _covers_half(self._look, holder))

    def _is_shared(self, holder: Element) -> bool:
        return holder.role in LIST_ROLES or self._holds_control[holder.id] > 1

    def _around_entry(self, control: Element, holder: Element, inside: list[Element],
                      *, needs_below: bool) -> list[_Text]:
        own = self._entries(holder, inside).get(control.id)
        if own is None:  # not known what stands beside it
            return []
        page = self._in_pages.get(own)
        if (holder.id, page) not in self._runs:
            self._runs[holder.id, page] = self._run(holder, inside, page)
        run, entry_at = self._runs[holder.id, page]
        return run.of(entry_at[own], needs_below=needs_below)

    def _run(self, holder: Element, inside: list[Element], page: str | None,
             ) -> tuple[_Run, dict[str, int]]:
        """The run of this holder on one page, and where each entry is in it."""
        entry_of = self._entries(holder, inside)
        entries: list[Element] = []
        places: list[list[Rect | None]] = []
        entry_at: dict[str, int] = {}
        between: list[_Parts] = [[]]
        for part in inside:
            if self._in_pages.get(part.id) != page or self._is_page(part):
                continue
            if entry_of.get(part.id) == part.id:
                if (entries and not _said_by(between[-1])
                        and self._are_side_by_side(entries[-1], part)):
                    places[-1].append(place_of(part))
                    between.pop()
                else:
                    places.append([place_of(part)])
                entries.append(part)
                entry_at[part.id] = len(places) - 1
                between.append([])
            elif part.id not in entry_of and part.id not in self._in_headings:
                between[-1] += self._part(part)
        has_equals = max(len(self._controls), len(entries)) > 1
        return _Run(places, between, has_equals=has_equals), entry_at

    def _are_side_by_side(self, one: Element, other: Element) -> bool:
        return ({one.id, other.id} <= self._controls
                and _is_on_line(place_of(one), place_of(other)))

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
        is_ticked = any(text.is_ticked for text in texts)  # that is about the step itself
        is_command = (not self._is_message and not is_ticked and element.id not in self._in_controls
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
    look = with_groups(look)
    ids = {control.id for control in controls}
    controls = [element for element in look.elements if element.id in ids]
    if written is not None:
        written = element_by_id(look, written.id)
    search = _Search(look, controls, written, is_command, is_message=is_message)
    found = {control.id: search.of(control) for control in controls}
    return {id: replace(own, is_unclear=_is_unclear(own, [
        other for other_id, other in found.items() if other_id != id]))
        for id, own in found.items()}


def groups_around(look: Observation, field: Element) -> list[list[Element]]:
    """The groups that hold more than the field, the smallest first, each with all that is in it.
    None that is a page or most of the window: that says nothing about the field."""
    grouped = with_groups(look)
    own = element_by_id(grouped, field.id)
    if own is None:
        return []
    holders = elements_around(grouped, own)[::-1]
    is_field = {own.id, *(each.id for each in (*holders, *elements_inside(grouped, own)))}
    groups = []
    for holder in holders:
        inside = elements_inside(grouped, holder)
        if all(part.id in is_field for part in inside):
            continue
        if holder.role in _PAGE_ROLES or _covers_half(grouped, holder):
            break
        groups.append([holder, *inside])
    return groups


def around_field(
    look: Observation, field: Element, is_command: Callable[[Element], bool],
) -> Belonging:
    """What stands around a field that a key sends, in the smallest group that holds more than
    the field. Where that is most of the window, it is unknown what belongs to the message."""
    grouped = with_groups(look)
    own = element_by_id(grouped, field.id)
    assert own is not None
    control, groups = own, {group[0].id for group in groups_around(look, field)}
    for holder in elements_around(grouped, own)[::-1]:
        if holder.id in groups:
            return belongings_of(
                grouped, [control], field, is_command, is_message=True)[control.id]
        control = holder
    return Belonging(is_unknown=True)


def _is_unclear(own: Belonging, others: list[Belonging]) -> bool:
    return bool(others) and (
        own.has_hidden_doubt or any(own.says_no_more_than(other) for other in others))


def text_around_all(look: Observation, controls: list[Element]) -> str:
    """All the text of the smallest item that holds every one of them. Empty without one."""
    look, ids = with_groups(look), {control.id for control in controls}
    chains = [elements_around(look, element)[::-1] for element in look.elements
              if element.id in ids]
    shared = set.intersection(*({holder.id for holder in chain} for chain in chains))
    holder = next((holder for holder in chains[0] if holder.id in shared), None)
    if holder is None or holder.role not in ITEM_ROLES:
        return ""
    return ", ".join(one_line(part_text(part))
                     for part in (holder, *elements_inside(look, holder)))
