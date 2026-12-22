"""Questions about one look at a window: where the cursor is, what a field holds, which items
are selected, what holds what. The look is a flat list in reading order in which each element
names its parent. Whatever can't be told is reported as such instead of as empty."""
from __future__ import annotations

import math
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
_CLIPPING_ROLES = frozenset({"AXScrollArea", "AXWindow"})
_ATTACHMENT = "\ufffc"  # stands in a value for something that isn't text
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


def read_field(observation: Observation, field: Element) -> FieldText:
    """What a field holds, on screen or not. Some web editors give no value, only elements
    inside the field."""
    if field.secure:
        return FieldText("", is_complete=False)
    if field.value:
        return FieldText(field.value, not field.clipped and _ATTACHMENT not in field.value)
    inside = elements_inside(observation, field)
    is_readable = (
        not observation.truncated and place_of(field) is not None
        and (_knows_parents(observation) or not any(map(_text_of, inside)))
        and not any(_is_unread(part, inside) for part in inside))
    return FieldText(_joined_text(inside), is_readable)


def _is_unread(part: Element, inside: list[Element]) -> bool:
    """Whether a part of a field holds more than its text says: it was cut, or it is something
    like an attachment."""
    if part.clipped:
        return True
    if part.role == "AXStaticText" or (part.role in _TEXT_PARTS and _text_of(part)):
        return False
    return not any(other.parent == part.id for other in inside)


def _joined_text(inside: list[Element]) -> str:
    texts: list[str] = []
    link = ""
    for part in inside:
        text = _text_of(part) if part.role in _TEXT_PARTS else ""
        # A link's text is listed again inside it.
        if text and not (part.role == "AXStaticText" and text in link):
            texts.append(text)
            link = text if part.role == "AXLink" else ""
    return "\n".join(texts)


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


def _item_of(observation: Observation, element: Element) -> Item:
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
        items.append(_item_of(observation, element))
    return items
