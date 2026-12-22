"""Questions about one look at a window: where the cursor is, what a field holds, which items
are selected, what holds what. The look is a flat list in reading order in which each element
names its parent. Whatever can't be told is reported as such instead of as empty."""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass

from agentd.screen.prompts import Element, Observation, one_line

SEARCH_FIELD_ROLE = "AXSearchField"
EDITABLE_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", SEARCH_FIELD_ROLE})
# A press on one of these, or on anything in it, is a press of that control.
PRESSABLE_ROLES = frozenset({
    "AXButton", "AXLink", "AXMenuItem", "AXCheckBox", "AXPopUpButton", "AXMenuButton"})
# These can be selected without being an item that is worked on: a tab, a pressed toggle.
_CONTROL_ROLES = frozenset({
    "AXButton", "AXRadioButton", "AXCheckBox", "AXMenuItem", "AXMenuButton", "AXPopUpButton",
    "AXTab", "AXTabGroup", "AXImage"})
# Text shown by one of these inside a field is part of what the field holds.
_TEXT_PARTS = frozenset({"AXStaticText", "AXLink", "AXImage"})
_LIST_ROW_ROLES = frozenset({"AXRow", "AXOutlineRow"})
_CLIPPING_ROLES = frozenset({"AXScrollArea", "AXWindow"})
# One item of a page or a list, as opposed to a whole page or list.
_ITEM_ROLES = _LIST_ROW_ROLES | {"AXGroup", "AXCell"}
_PAGE_ROLES = frozenset({"AXWindow", "AXWebArea", "AXScrollArea"})
LIST_ROLES = frozenset({"AXTable", "AXOutline", "AXList", "AXGrid", "AXBrowser"})
# What these say is their own state, not what stands next to them.
_STATE_ROLES = frozenset({
    "AXSlider", "AXSwitch", "AXIncrementor", "AXDisclosureTriangle", "AXScrollBar",
    "AXSplitter", "AXValueIndicator", "AXProgressIndicator", "AXBusyIndicator"})
# A text of these words, fillers and numbers beside a Send button says how the draft is doing.
_STATUS_WORDS = frozenset((
    "saving saved draft unsaved typing edited syncing synced uploading uploaded loading offline "
    "online connecting connected characters character").split())
_STATUS_FILLERS = frozenset((
    "changes all not is last just now at a an few seconds second sec s ago min mins minute "
    "minutes m hour hours h am pm left remaining").split())
_ATTACHMENT = "\ufffc"  # stands in a value for something that isn't text
_TAKEN = "\0"
_EDGE = 1.0  # points neighbours may overlap, or an element stick out of the one it is in

Point = tuple[float, float]


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def holds(self, other: Rect) -> bool:
        return (other.x >= self.x - _EDGE and other.y >= self.y - _EDGE
                and other.x + other.width <= self.x + self.width + _EDGE
                and other.y + other.height <= self.y + self.height + _EDGE)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def centre(self) -> Point:
        return self.x + self.width / 2, self.y + self.height / 2

    def covers(self, point: Point) -> bool:
        x, y = point
        return self.x <= x <= self.x + self.width and self.y <= y <= self.y + self.height

    def shared_with(self, other: Rect) -> Rect | None:
        left, top = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        if right <= left or bottom <= top:
            return None
        return Rect(left, top, right - left, bottom - top)

    def overlaps(self, other: Rect) -> bool:
        shared = self.shared_with(other)
        return shared is not None and shared.width > _EDGE and shared.height > _EDGE

    def to_payload(self) -> dict[str, object]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value if math.isfinite(value) else None


def place_of(element: Element) -> Rect | None:
    """None when the app gave no usable frame."""
    x, y, width, height = (_number(element.frame.get(key))
                           for key in ("x", "y", "width", "height"))
    if x is None or y is None or width is None or height is None:
        return None
    return Rect(x, y, width, height) if width > 0 and height > 0 else None


def element_by_id(observation: Observation, element_id: object) -> Element | None:
    return next((element for element in observation.elements if element.id == element_id), None)


def focused_element(observation: Observation) -> Element | None:
    """None when it isn't known where the cursor is."""
    return element_by_id(observation, observation.focused)


def is_editable(element: Element) -> bool:
    return element.role in EDITABLE_ROLES


def field_key(element: Element) -> str:
    """How a field is recognised in a later look, where its id can differ."""
    return f"{element.role}|{element.label or ''}"


def _knows_parents(observation: Observation) -> bool:
    return all(element.parent for element in observation.elements[1:])


def _index_of(observation: Observation, element: Element) -> int:
    return next(at for at, other in enumerate(observation.elements) if other.id == element.id)


def _is_over(element: Element, other: Element) -> bool:
    """Stands in for "holds" in a look without parents: more rather than less."""
    place, inner = place_of(element), place_of(other)
    if place is None or inner is None or not place.overlaps(inner):
        return False
    # The next row of a list isn't in this one, even if the app gives both one frame.
    return element.role != other.role or (inner != place and place.holds(inner))


def elements_inside(observation: Observation, element: Element) -> list[Element]:
    later = observation.elements[_index_of(observation, element) + 1:]
    if not _knows_parents(observation):
        return [other for other in later if _is_over(element, other)]
    held = {element.id}
    inside: list[Element] = []
    for other in later:  # a parent is always listed before what it holds
        if other.parent in held:
            held.add(other.id)
            inside.append(other)
    return inside


def elements_around(observation: Observation, element: Element) -> list[Element]:
    """Everything that holds it, in reading order."""
    earlier = observation.elements[:_index_of(observation, element)]
    if not _knows_parents(observation):
        return [other for other in earlier if _is_over(other, element)]
    around: list[Element] = []
    parent = element.parent
    for other in reversed(earlier):
        if other.id == parent:
            around.append(other)
            parent = other.parent
    return around[::-1]


def _own_content(observation: Observation, element: Element) -> list[Element]:
    """What it holds, without what belongs to a button in it. A link's text counts: the subject
    of a mail often is one."""
    inside = elements_inside(observation, element)
    captions = {held.id for control in inside
                if control.role in PRESSABLE_ROLES and control.role != "AXLink"
                for held in elements_inside(observation, control)}
    return [other for other in inside if other.id not in captions]


def _text_of(element: Element) -> str:
    return "" if element.secure else (element.value or element.label or "").strip()


@dataclass(frozen=True)
class FieldText:
    text: str
    # False when there may be more than `text`, or when nothing could be read.
    is_complete: bool


def has_same_text(one: str, other: str) -> bool:
    """Spaces and blank lines aside: a web editor lists its paragraphs without them."""
    return _without_spaces(one) == _without_spaces(other)


def _without_spaces(text: str) -> str:
    return "".join(text.split())


def read_field(observation: Observation, field: Element) -> FieldText:
    """What a field holds, on screen or not. Some web editors give no value, only elements
    inside the field; and a value leaves out images and attachments."""
    if field.secure:
        return FieldText("", is_complete=False)
    parts = _field_parts(observation, field)
    is_readable = not any(_is_unread(part, parts) for part in parts)
    shown = _shown_parts(observation, field, parts)
    if field.value:
        extra, is_matched = _beside_value(field.value, shown)
        return FieldText(
            "\n".join([field.value, *extra]),
            is_readable and is_matched and not field.clipped and _ATTACHMENT not in field.value
            and not may_miss_children(observation, field))
    is_readable = (
        is_readable and not observation.truncated and place_of(field) is not None
        and (_knows_parents(observation) or not shown))
    return FieldText("\n".join(text for _, text in shown), is_readable)


def _field_parts(observation: Observation, field: Element) -> list[Element]:
    inside = elements_inside(observation, field)
    if field.role != SEARCH_FIELD_ROLE:
        return inside
    # Its magnifying glass and its clear button.
    return [part for part in inside if part.role not in PRESSABLE_ROLES]


def _is_unread(part: Element, parts: list[Element]) -> bool:
    """Whether a part of a field holds more than its text says: it was cut, or it is something
    like an attachment."""
    if part.clipped or part.secure:
        return True
    if part.role == "AXStaticText" or (part.role in _TEXT_PARTS and _text_of(part)):
        return False
    return not any(other.parent == part.id for other in parts)


def _part_text(part: Element) -> str:
    """Everything a part of a field says: a link or a pop-up can have a label and a value."""
    if part.role == "AXStaticText" or part.secure:
        return _text_of(part)
    texts = [text.strip() for text in (part.label, part.value) if text and text.strip()]
    return ": ".join(dict.fromkeys(texts))


def _shown_parts(
    observation: Observation, field: Element, parts: list[Element],
) -> list[tuple[Element, str]]:
    texts = {part.id: _part_text(part) for part in parts}
    return [(part, texts[part.id]) for part in parts
            if texts[part.id] and not _is_repeated(observation, part, texts)]


def _is_repeated(observation: Observation, part: Element, texts: dict[str, str]) -> bool:
    """Whether a text is listed again inside the link or other part that already says it."""
    if part.role != "AXStaticText":
        return False
    return any(texts[part.id] == texts[holder.id]
               or (holder.role == "AXLink" and texts[part.id] in texts[holder.id])
               for holder in elements_around(observation, part) if holder.id in texts)


def _beside_value(value: str, shown: list[tuple[Element, str]]) -> tuple[list[str], bool]:
    """The texts of a field that its value leaves out, and whether that could be told. Each text
    takes its own place in the value, since a file can be called like a word in it."""
    rest = _without_spaces(value)
    extra: list[str] = []
    has_matched_text = False
    for part, text in shown:
        wanted = _without_spaces(text)
        if part.role in ("AXStaticText", "AXLink") and wanted in rest:
            rest = rest.replace(wanted, _TAKEN, 1)
            has_matched_text = has_matched_text or part.role == "AXStaticText"
        else:
            extra.append(text)
    # Texts that cover only a part of the value may be the name of a file instead.
    return extra, not (has_matched_text and rest.strip(_TAKEN))


def click_point(observation: Observation, element: Element) -> Point | None:
    """Where a click on it lands: the middle of what the scroll areas and the window around it
    leave of it."""
    shown = place_of(element)
    for around in elements_around(observation, element):
        frame = place_of(around) if around.role in _CLIPPING_ROLES else None
        if shown is not None and frame is not None:
            shown = shown.shared_with(frame)
    return shown.centre if shown else None


def may_miss_children(observation: Observation, element: Element) -> bool:
    """Whether a look that was cut short may have ended inside this element."""
    inside = elements_inside(observation, element)
    last = inside[-1] if inside else element
    return observation.truncated and observation.elements[-1].id == last.id


def texts_inside(observation: Observation, element: Element) -> list[str]:
    """How an unlabelled button or row is captioned."""
    return [one_line(text) for inner in _own_content(observation, element)
            if inner.role == "AXStaticText" and (text := _text_of(inner))]


@dataclass(frozen=True)
class Item:
    text: str  # empty for an item without text
    was_cut: bool


def item_of(observation: Observation, element: Element) -> Item:
    parts: list[str] = []
    was_cut = False
    for part in (element, *_own_content(observation, element)):
        if part.secure or part.role in _CONTROL_ROLES:
            continue
        was_cut = was_cut or part.clipped
        text = one_line(part.label or part.value or "")
        if text and text not in parts:
            parts.append(text)
    return Item(", ".join(parts), was_cut)


def row_of(observation: Observation, element: Element) -> Element | None:
    """The row it is or lies in, or its cell in a table that lists no rows."""
    chain = [element, *reversed(elements_around(observation, element))]
    rows = [other for other in chain if other.role in _LIST_ROW_ROLES]
    cells = [other for other in chain if other.role == "AXCell"]
    return next(iter(rows + cells), None)


def _named_as(observation: Observation, element: Element) -> tuple[object, ...]:
    return (element.role, element.label, element.value, *texts_inside(observation, element))


def equal_controls(observation: Observation, element: Element, look: Observation) -> list[Element]:
    """Those in `look` that nothing about themselves tells apart from `element`."""
    alike = [other for other in look.elements if (other.role, other.label, other.value) == (
        element.role, element.label, element.value)]
    name = _named_as(observation, element)
    return [other for other in alike if _named_as(look, other) == name]


@dataclass(frozen=True)
class _Text:
    element: Element
    text: str
    is_status: bool


@dataclass(frozen=True)
class Belonging:
    """The texts that say what a control belongs to, nearest first."""
    texts: tuple[_Text, ...] = ()
    can_grow: bool = False  # whether a text more leaves it the same

    @property
    def _compared(self) -> list[tuple[str, str]]:
        return [(each.element.role, each.text) for each in self.texts if not each.is_status]

    def is_same_as(self, later: Belonging) -> bool:
        """The one comparison, for finding a control again and for its card. Beside a message
        new texts may come in, since a chat goes on (R59); every text that was there must still
        be there, unchanged and in its order. Where nothing was there, a new text can be the
        name of another chat, so that counts as a change."""
        if not (self.can_grow and later.can_grow and self._compared):
            return self._compared == later._compared
        rest = iter(later._compared)
        return all(text in rest for text in self._compared)

    @property
    def was_cut(self) -> bool:
        return any(each.element.clipped for each in self.texts)

    def shown_without(self, known: Collection[str]) -> str:
        """`known` are the elements whose text is on the card already."""
        return ", ".join(dict.fromkeys(
            each.text for each in self.texts if each.element.id not in known))


def _is_status(text: str) -> bool:
    if any(unicodedata.category(char) == "Sc" for char in text):
        return False
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return (any(word in _STATUS_WORDS for word in words)
            and all(word in _STATUS_WORDS | _STATUS_FILLERS for word in words))


class _Search:
    """What each of several equal controls belongs to, in one look. There is one rule, for every
    press and for both the card and the comparison (R56):

    Go outward from the control through the groups, rows and cells that hold it, and take the
    label and the texts of each. One that also holds another equal control is shared: of it take
    the label, the texts directly before the control's own entry, and those before the first
    entry. The search ends at a page, window or scroll area, at an item that covers more than
    half of the window, and at one that holds the field being written; of that last one it takes
    the label (not a page's) and the texts directly before.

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
        self._in_pages = self._ids_inside(lambda element: element.role in _PAGE_ROLES)

    def _ids_inside(self, is_holder: Callable[[Element], bool]) -> dict[str, str]:
        """The elements inside such a holder, with the innermost one."""
        inside: dict[str, str] = {}
        for element in self._look.elements:
            if is_holder(element):
                inside.update((held.id, element.id)
                              for held in elements_inside(self._look, element))
        return inside

    @staticmethod
    def _is_control(element: Element) -> bool:
        return (element.role in _STATE_ROLES or element.role in _CONTROL_ROLES - {"AXImage"}
                or is_editable(element) or element.secure)

    def _texts(self, elements: Iterable[Element]) -> list[_Text]:
        said = [(element, one_line(_part_text(element))) for element in elements
                if element.id not in self._in_controls and element.role not in _PAGE_ROLES
                and not self._is_control(element)]
        return [_Text(element, text, self._is_message and _is_status(text))
                for element, text in said if text]

    def of(self, control: Element) -> Belonging:
        inside = elements_inside(self._look, control)
        texts = self._texts([control, *inside]) if control.role in _ITEM_ROLES else []
        taken = {control.id, *(part.id for part in inside)}
        anchor = control
        for holder in reversed(elements_around(self._look, control)):
            is_item = holder.role in _ITEM_ROLES
            label = self._texts([holder]) if is_item else []
            inside = elements_inside(self._look, holder)
            if self._ends_at(holder):
                texts += self._before(anchor, holder, inside) + label
                texts += [] if texts else self._after(anchor, inside)
                break
            if self._is_shared(holder):
                texts += self._before(anchor, holder, inside) + label
                texts += self._before_entries(holder, inside)
            elif is_item:
                texts += label + self._texts(part for part in inside if part.id not in taken)
            else:  # such as a toolbar: its texts are those of the item around it
                continue
            taken |= {holder.id, *(part.id for part in inside)}
            anchor = holder
        return Belonging(tuple({each.element.id: each for each in texts}.values()),
                         can_grow=self._is_message)

    def _ends_at(self, holder: Element) -> bool:
        return (holder.role in _PAGE_ROLES or holder.id in self._holds_written
                or self._covers_half(holder))

    def _covers_half(self, holder: Element) -> bool:
        window, place = place_of(self._look.elements[0]), place_of(holder)
        if window is None or place is None:
            return False
        shared = window.shared_with(place)
        return shared is not None and 2 * shared.area > window.area

    def _is_shared(self, holder: Element) -> bool:
        return holder.role in LIST_ROLES or self._holds_control[holder.id] > 1

    def _entries(self, holder: Element, inside: list[Element]) -> dict[str, str]:
        """For all that lies in an entry of this holder: the id of the entry."""
        entries: dict[str, str] = {}
        for part in inside:
            if part.parent in entries:
                entries[part.id] = entries[part.parent]
            elif part.parent == holder.id and (self._holds_control[part.id] or (
                    holder.role in LIST_ROLES and part.role in _ITEM_ROLES)):
                entries[part.id] = part.id
        return entries

    def _before(self, anchor: Element, holder: Element, inside: list[Element]) -> list[_Text]:
        """The texts before it, nearest first, back to a heading, a command or another entry.
        Commands and entries directly before it are passed over: "Deny" before "Approve"
        belongs to the same entry, and the first entry has the name above both."""
        if not anchor.parent:  # not known what stands beside it
            return []
        entries = self._entries(holder, inside)
        page = self._in_pages.get(anchor.id)
        at = next(at for at, part in enumerate(inside) if part.id == anchor.id)
        found: list[_Text] = []
        for part in reversed(inside[:at]):
            own = part.id in entries and entries[part.id] == entries.get(anchor.id)
            if (part.id in entries and not own) or self._is_boundary(part):
                if found:
                    break
            elif self._in_pages.get(part.id) == page:
                found += self._texts([part])
                if part.role == "AXHeading":
                    break
        return found

    def _is_boundary(self, part: Element) -> bool:
        return (part.role in PRESSABLE_ROLES and part.id not in self._in_controls
                and (part.role != "AXLink" or self._is_command(part)))

    def _before_entries(self, holder: Element, inside: list[Element]) -> list[_Text]:
        entries = self._entries(holder, inside)
        first = next((at for at, part in enumerate(inside) if part.id in entries), 0)
        return self._texts(inside[:first])

    def _after(self, anchor: Element, inside: list[Element]) -> list[_Text]:
        """Only the closest, for a control with nothing else to go by."""
        at = next((at for at, part in enumerate(inside) if part.id == anchor.id), len(inside))
        if not anchor.parent:
            return []
        for part in inside[at + 1:]:
            if part.id in self._controls:
                break
            if texts := self._texts([part]):
                return texts
        return []


def belongings_of(
    look: Observation, controls: list[Element], written: Element | None,
    is_command: Callable[[Element], bool], *, is_message: bool,
) -> dict[str, Belonging]:
    """What each of several equal controls (all there are, see `equal_controls`) belongs to, by
    its id. `written` is the field being written, `is_message` whether a press on them sends it.
    `is_command` tells a link that does something from one that is a text."""
    search = _Search(look, controls, written, is_command, is_message=is_message)
    return {control.id: search.of(control) for control in controls}


def text_around_all(look: Observation, controls: list[Element]) -> str:
    """All the text of the smallest item that holds every one of them. Empty without one."""
    chains = [elements_around(look, control)[::-1] for control in controls]
    shared = set.intersection(*({holder.id for holder in chain} for chain in chains))
    holder = next((holder for holder in chains[0] if holder.id in shared), None)
    if holder is None or holder.role not in _ITEM_ROLES:
        return ""
    return ", ".join(one_line(_part_text(part))
                     for part in (holder, *elements_inside(look, holder)))


def is_same_list(old: Element, before: Observation, new: Element, after: Observation) -> bool:
    """Whether the list with the cursor is still the same one, whatever its rows are now."""
    def alike(look: Observation, element: Element) -> int:
        return sum(field_key(other) == field_key(element) for other in look.elements)
    if field_key(old) != field_key(new):
        return False
    is_only_one = alike(before, old) == 1 and alike(after, new) == 1
    return is_only_one or place_of(old) == place_of(new) is not None


def is_address_bar(observation: Observation, field: Element) -> bool:
    """A single-line field in the toolbar of a window that shows a web page. A toolbar on the
    page itself is not the browser's."""
    around = {other.role for other in elements_around(observation, field)}
    return (is_editable(field) and field.role != "AXTextArea"
            and "AXToolbar" in around and "AXWebArea" not in around
            and any(other.role == "AXWebArea" for other in observation.elements))


def selected_items(observation: Observation, within: Element | None = None) -> list[Item]:
    """A selected row's own cells are part of it; a selected row inside it is a further item."""
    items: list[Item] = []
    counted: set[str] = set()
    for element in elements_inside(observation, within) if within else observation.elements:
        if (not element.selected or element.id in counted
                or element.role in _CONTROL_ROLES or is_editable(element)):
            continue
        counted.update(inner.id for inner in elements_inside(observation, element)
                       if inner.role != element.role)
        items.append(item_of(observation, element))
    return items
