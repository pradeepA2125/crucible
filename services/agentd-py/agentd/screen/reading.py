"""Questions about one look at a window: where the cursor is, what a field holds, which items
are selected. The look is a flat list in reading order, so what is inside an element is told
from the frames of the elements that follow it."""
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
_EDGE = 1.0  # points an element may stick out of the one it is in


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
        if not place.holds(inner) or (inner == place and element.role == outer.role):
            return
        yield element


def field_text(observation: Observation, field: Element) -> str:
    """What a field holds. Some web editors give no value, only text elements inside the field.
    A secure field reads as empty."""
    if field.secure:
        return ""
    if field.value:
        return field.value
    index = observation.elements.index(field)
    return "\n".join(
        element.value or element.label or ""
        for element in _elements_inside(observation, index)
        if element.role == "AXStaticText").strip()


def _item_text(observation: Observation, index: int) -> str:
    parts: list[str] = []
    for element in (observation.elements[index], *_elements_inside(observation, index)):
        if element.secure or element.role in _CONTROL_ROLES:
            continue
        text = one_line(element.label or element.value or "")
        if text and text not in parts:
            parts.append(text)
    return ", ".join(parts)


def selected_items(observation: Observation) -> list[str]:
    """The text of each selected item, empty for one without text. A selected row's own cells
    are part of it, not further items."""
    items: list[str] = []
    counted: set[str] = set()
    for index, element in enumerate(observation.elements):
        if (not element.selected or element.id in counted
                or element.role in _CONTROL_ROLES or is_editable(element)):
            continue
        counted.update(inner.id for inner in _elements_inside(observation, index))
        items.append(_item_text(observation, index))
    return items
