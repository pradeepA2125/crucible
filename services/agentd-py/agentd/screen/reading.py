"""Questions about one look at a window: where the cursor is, what a field holds, which items
are selected, what holds what. The look is a flat list in reading order in which each element
names its parent. Whatever can't be told is reported as such instead of as empty."""
from __future__ import annotations

import math
import re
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
# A text of only these words and numbers beside a Send button says how the draft is doing.
_STATUS_WORDS = frozenset((
    "saving saved draft unsaved changes all not typing is edited last just now at a an few "
    "seconds second sec s ago min mins minute minutes m hour hours h am pm syncing synced "
    "uploading uploaded loading sending offline online connecting connected characters "
    "character left remaining").split())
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


TextPart = tuple[str, str]  # the id of the element that says it, and the text


def _joined(parts: Iterable[TextPart]) -> str:
    return ", ".join(dict.fromkeys(text for _, text in parts))


@dataclass(frozen=True)
class Surroundings:
    """What a control belongs to."""
    around: tuple[TextPart, ...] = ()  # in the items that hold it, nearest first
    before: tuple[TextPart, ...] = ()  # in front of those on the page, in reading order
    was_cut: bool = False  # by the app

    @property
    def text(self) -> str:
        return _joined((*self.around, *self.before))

    def shown(self, limit: int, known: Collection[str]) -> tuple[str, bool]:
        """At most `limit` characters, the nearest, and whether that is less than all of it.
        `known` are the elements whose text is on the card already."""
        around = _joined(part for part in self.around if part[0] not in known)
        before = _joined(part for part in self.before if part[0] not in known)
        gap = ", " if around and before else ""
        room = max(0, limit - len(around) - len(gap))
        is_cut = len(around) > limit or len(before) > room
        nearest = before[len(before) - room:] if len(before) > room else before
        return (around[:limit] + (gap + nearest if nearest else "")).strip(), is_cut


def _is_status(text: str) -> bool:
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return all(word in _STATUS_WORDS for word in words)


class _Neighbourhood:
    """Finds what each of several equal controls belongs to, in one look. `message` is the field
    they would send, `is_command` tells a link that does something from one that is a text."""

    def __init__(self, look: Observation, controls: list[Element], message: Element | None,
                 is_command: Callable[[Element], bool]) -> None:
        self._look = look
        self._controls = {control.id for control in controls}
        self._message = message
        self._is_command = is_command
        self._holds_control = Counter(
            holder.id for control in controls
            for holder in (control, *elements_around(look, control)))
        self._holds_message = {
            holder.id for holder in elements_around(look, message)} if message else set()
        self._hidden = self._inside_of(self._is_control, look.elements)
        # What lies in a list or a page of its own isn't next to anything outside it.
        self._apart = self._inside_of(
            lambda element: element.role in _PAGE_ROLES | LIST_ROLES, look.elements)

    def _inside_of(self, is_holder: Callable[[Element], bool],
                   elements: Iterable[Element]) -> dict[str, str]:
        """The elements inside such a holder, with the outermost one."""
        inside: dict[str, str] = {}
        for element in elements:
            if is_holder(element):
                for held in elements_inside(self._look, element):
                    inside.setdefault(held.id, element.id)
        return inside

    @staticmethod
    def _is_control(element: Element) -> bool:
        return (element.role in _STATE_ROLES or element.role in _CONTROL_ROLES - {"AXImage"}
                or is_editable(element) or element.secure)

    def _says(self, element: Element) -> str:
        """Its text, if that can tell what a control near it belongs to."""
        if (element.id in self._hidden or element.role in _PAGE_ROLES
                or self._is_control(element)):
            return ""
        text = one_line(_part_text(element))
        return "" if self._message is not None and _is_status(text) else text

    def of(self, control: Element) -> Surroundings:
        own = {control.id, *(part.id for part in elements_inside(self._look, control))}
        around: list[Element] = []
        if control.role in _ITEM_ROLES:
            around = [part for part in self._look.elements if part.id in own]
        before: list[Element] = []
        used, anchor = set(own), control
        for holder in reversed(elements_around(self._look, control)):
            if (holder.role in _PAGE_ROLES or self._holds_control[holder.id] > 1
                    or holder.id in self._holds_message):
                break
            inside = {part.id for part in elements_inside(self._look, holder)}
            if holder.role in LIST_ROLES:
                if not around:  # its entries aren't grouped
                    around += self._before(anchor, has_text=False)
            elif holder.role in _ITEM_ROLES:
                around += [part for part in self._look.elements
                           if part.id == holder.id or (part.id in inside and part.id not in used)]
            used |= {holder.id, *inside}
            anchor = holder
        around_parts = self._parts(around)
        if anchor.parent and anchor.parent not in self._holds_message:
            before = self._before(anchor, has_text=bool(around_parts))
            if not before and not around_parts:
                before = self._after(anchor)
        elif anchor.parent:  # a busy chat: of the item it shares with the message, only the name
            holder_of_both = element_by_id(self._look, anchor.parent)
            if holder_of_both is not None and holder_of_both.role in _ITEM_ROLES:
                around_parts += self._parts([holder_of_both])
        return Surroundings(tuple(around_parts), tuple(self._parts(before)),
                            any(part.clipped for part in (*around, *before)))

    def _parts(self, elements: list[Element]) -> list[TextPart]:
        return [(element.id, text) for element in elements if (text := self._says(element))]

    def _neighbours(self, anchor: Element) -> tuple[list[Element], list[Element]]:
        """What the anchor's parent holds before it, nearest first, and after it."""
        parent = element_by_id(self._look, anchor.parent)
        if parent is None or anchor.role in _LIST_ROW_ROLES:  # other rows are other entries
            return [], []
        inside = [part for part in elements_inside(self._look, parent)
                  if self._apart.get(part.id) == self._apart.get(anchor.id)]
        at = next(at for at, part in enumerate(inside) if part.id == anchor.id)
        held = {part.id for part in elements_inside(self._look, anchor)}
        return inside[:at][::-1], [part for part in inside[at + 1:] if part.id not in held]

    def _before(self, anchor: Element, *, has_text: bool) -> list[Element]:
        """The texts before it, back to a heading or to the controls of the entry before. The
        controls directly before it are its own entry's."""
        found: list[Element] = []
        for part in self._neighbours(anchor)[0]:
            if part.id in self._controls:
                if found or has_text:
                    break
            elif part.id in self._hidden:
                continue
            elif part.role in PRESSABLE_ROLES and (
                    part.role != "AXLink" or self._is_command(part)):
                if found:
                    break
            elif self._says(part):
                found.append(part)
            if part.role == "AXHeading":
                break
        return found[::-1]

    def _after(self, anchor: Element) -> list[Element]:
        for part in self._neighbours(anchor)[1]:
            if part.id in self._controls:
                break
            if self._says(part):
                return [part]
        return []


def surroundings_of(
    look: Observation, controls: list[Element], message: Element | None,
    is_command: Callable[[Element], bool],
) -> dict[str, Surroundings]:
    """What each of several equal controls (all there are, see `equal_controls`) belongs to, by
    its id: the texts of the items around it, up to one that holds another of them, and then
    the texts before that."""
    neighbourhood = _Neighbourhood(look, controls, message, is_command)
    return {control.id: neighbourhood.of(control) for control in controls}


def text_around_all(look: Observation, controls: list[Element]) -> str:
    """All the text of the smallest item that holds every one of them. Empty without one."""
    chains = [elements_around(look, control)[::-1] for control in controls]
    shared = set.intersection(*({holder.id for holder in chain} for chain in chains))
    holder = next((holder for holder in chains[0] if holder.id in shared), None)
    if holder is None or holder.role not in _ITEM_ROLES:
        return ""
    return _joined((part.id, one_line(_part_text(part)))
                   for part in (holder, *elements_inside(look, holder)))


def has_same_cursor(old: Element, before: Observation, new: Element, after: Observation) -> bool:
    """For a list with the cursor: whether it is the same one, whatever its rows are now."""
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


def selected_items(observation: Observation) -> list[Item]:
    """A selected row's own cells are part of it; a selected row inside it is a further item."""
    items: list[Item] = []
    counted: set[str] = set()
    for element in observation.elements:
        if (not element.selected or element.id in counted
                or element.role in _CONTROL_ROLES or is_editable(element)):
            continue
        counted.update(inner.id for inner in elements_inside(observation, element)
                       if inner.role != element.role)
        items.append(item_of(observation, element))
    return items
