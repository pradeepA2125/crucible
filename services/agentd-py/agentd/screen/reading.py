"""Questions about one look at a window: where the cursor is, what a field holds, which items
are selected. The look is a flat list in reading order without parents, so what is inside an
element is told from frames. That can never prove that nothing is missing, and whatever can't be
told is reported as such instead of as empty."""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

from agentd.screen.prompts import Element, Observation, one_line

SEARCH_FIELD_ROLE = "AXSearchField"
EDITABLE_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", SEARCH_FIELD_ROLE})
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


def _elements_inside(observation: Observation, index: int) -> Iterator[Element]:
    outer = observation.elements[index]
    place = place_of(outer)
    if place is None:
        return
    for element in observation.elements[index + 1:]:
        inner = place_of(element)
        if inner is None:
            continue
        # The next row of a list can't be inside this one, even if the app gives both one frame.
        is_next = element.role == outer.role and (inner == place or not place.holds(inner))
        if is_next or not place.overlaps(inner):
            return
        yield element


def _text_of(element: Element) -> str:
    return "" if element.secure else (element.value or element.label or "").strip()


def index_of(observation: Observation, element: Element) -> int:
    return next(at for at, other in enumerate(observation.elements) if other.id == element.id)


@dataclass(frozen=True)
class FieldText:
    text: str
    # False when there may be more than `text`, or when nothing could be read.
    is_complete: bool


def read_field(observation: Observation, field: Element) -> FieldText:
    """What a field holds. Some web editors give no value, only elements inside the field. Which
    those are is a guess from a flat list, so such a text never counts as complete."""
    if field.secure:
        return FieldText("", is_complete=False)
    if field.value:
        return FieldText(field.value, not field.clipped and _ATTACHMENT not in field.value)
    place = place_of(field)
    if place is None:
        return FieldText("", is_complete=False)
    index = index_of(observation, field)
    is_empty = not observation.truncated and not any(
        _text_of(element) and place.overlaps(inner)
        for element in observation.elements[index + 1:]
        if (inner := place_of(element)) is not None)
    if is_empty:
        return FieldText("", is_complete=True)
    return FieldText(_text_in_parts(observation, index, place), is_complete=False)


def _text_in_parts(observation: Observation, index: int, place: Rect) -> str:
    """Scrolled paragraphs lie above or below the field, in its column. They are taken up to the
    last element that shows in the field: after that a text can be anything below it."""
    parts: list[str] = []
    shown = 0
    link = ""
    for element in observation.elements[index + 1:]:
        inner = place_of(element)
        if inner is None:
            continue
        is_showing = place.overlaps(inner)
        is_in_column = inner.x < place.x + place.width and place.x < inner.x + inner.width
        if not is_showing and not (is_in_column and element.role in _TEXT_PARTS):
            break
        text = _text_of(element) if element.role in _TEXT_PARTS else ""
        # A link's text is listed again inside it.
        if text and not (element.role == "AXStaticText" and text in link):
            parts.append(text)
            link = text if element.role == "AXLink" else ""
        if is_showing:
            shown = len(parts)
    return "\n".join(parts[:shown])


def click_points(observation: Observation, element: Element) -> tuple[Point, ...]:
    """Where a click on it can land: its middle, or the middle of what a scroll area or the
    window leaves of it. Which of those hold it isn't known, so each is tried, and all together."""
    place = place_of(element)
    if place is None:
        return ()
    points = [place.centre]
    left: Rect | None = place
    for other in observation.elements[:index_of(observation, element)]:
        around = place_of(other) if other.role in _CLIPPING_ROLES else None
        shown = place.shared_with(around) if around else None
        if around is None or shown is None:
            continue
        points.append(shown.centre)
        left = left.shared_with(around) if left else None
    return (*points, left.centre) if left else tuple(points)


def may_miss_children(observation: Observation, element: Element) -> bool:
    """Whether a look that was cut short may have ended inside this element: nothing listed
    after it lies elsewhere."""
    place = place_of(element)
    if not observation.truncated or place is None:
        return False
    later = observation.elements[index_of(observation, element) + 1:]
    return not any(not place.overlaps(other) for other in map(place_of, later) if other)


def text_inside(observation: Observation, element: Element) -> str:
    """The static texts in it on one line: how an unlabelled button or row is captioned."""
    inside = _elements_inside(observation, index_of(observation, element))
    return " ".join(one_line(_text_of(inner)) for inner in inside
                    if inner.role == "AXStaticText").strip()


@dataclass(frozen=True)
class Item:
    text: str  # empty for an item without text
    was_cut: bool


def _item_at(observation: Observation, index: int) -> Item:
    parts: list[str] = []
    was_cut = False
    for element in (observation.elements[index], *_elements_inside(observation, index)):
        if element.secure or element.role in _CONTROL_ROLES:
            continue
        was_cut = was_cut or element.clipped
        text = one_line(element.label or element.value or "")
        if text and text not in parts:
            parts.append(text)
    return Item(", ".join(parts), was_cut)


def selected_items(observation: Observation) -> list[Item]:
    """A selected row's own cells
    are part of it, not further items."""
    items: list[Item] = []
    counted: set[str] = set()
    for index, element in enumerate(observation.elements):
        if (not element.selected or element.id in counted
                or element.role in _CONTROL_ROLES or is_editable(element)):
            continue
        counted.update(inner.id for inner in _elements_inside(observation, index))
        items.append(_item_at(observation, index))
    return items
