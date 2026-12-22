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
_LIST_ROW_ROLES = frozenset({"AXRow", "AXOutlineRow"})
_CLIPPING_ROLES = frozenset({"AXScrollArea", "AXWindow"})
# One item of a page or a list, as opposed to a whole page or list.
_ITEM_ROLES = _LIST_ROW_ROLES | {"AXGroup", "AXCell"}
_PAGE_ROLES = frozenset({"AXWindow", "AXWebArea", "AXScrollArea"})
# What these say is a control's state or its own name, not what stands next to it.
_SAYS_NOTHING_ABOUT_AN_ITEM = (_CONTROL_ROLES - {"AXImage"}) | _PAGE_ROLES | {
    "AXSlider", "AXSwitch", "AXIncrementor", "AXDisclosureTriangle", "AXScrollBar",
    "AXSplitter", "AXValueIndicator", "AXProgressIndicator", "AXBusyIndicator"}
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


def _items_around(observation: Observation, element: Element) -> list[Element]:
    """The groups, rows and cells it is or lies in, up to the page or list, nearest first."""
    items: list[Element] = []
    for holder in (element, *reversed(elements_around(observation, element))):
        if holder.role in _PAGE_ROLES:
            break
        if holder.role in _ITEM_ROLES:
            items.append(holder)
    return items


def _text_beside(observation: Observation, item: Element, element: Element) -> Item:
    """What an item says besides the control and the fields in it, and other controls."""
    parts = [item, *elements_inside(observation, item)]
    left_out: set[str] = set()
    if item.id != element.id:
        left_out = {element.id, *(part.id for part in elements_inside(observation, element))}
    texts: list[str] = []
    was_cut = False
    for part in parts:  # a parent comes before what it holds
        is_other = part.role in _SAYS_NOTHING_ABOUT_AN_ITEM or part.secure or is_editable(part)
        if part.id in left_out:
            continue
        if part.parent in left_out or is_other:
            if part.role not in _PAGE_ROLES:
                left_out.add(part.id)
            continue
        was_cut = was_cut or part.clipped
        text = one_line(_part_text(part))
        if text and text not in texts:
            texts.append(text)
    return Item(", ".join(texts), was_cut)


@dataclass(frozen=True)
class Surroundings:
    text: str  # empty when nothing around it says anything
    was_cut: bool = False
    is_own: bool = False  # it is the text of the element itself
    item: str = ""  # the id of the item that says it; empty for a text beside it on a page


def _closest_text(
    observation: Observation, control: Element, message: Element | None,
) -> Surroundings:
    """For a control in no item that says anything: the closest text before it with the same
    parent, else the closest after it. If it is in an item, that item's neighbours count."""
    for anchor in (control, *_items_around(observation, control)):
        if not anchor.parent:
            break
        siblings = [other for other in observation.elements if other.parent == anchor.parent]
        at = next(at for at, other in enumerate(siblings) if other.id == anchor.id)
        if message is not None and _holds_any(observation, siblings, message):
            break  # the texts beside it are the conversation
        for sibling in (*reversed(siblings[:at]), *siblings[at + 1:]):
            if sibling.role in _SAYS_NOTHING_ABOUT_AN_ITEM or is_editable(sibling):
                continue
            beside = _text_beside(observation, sibling, control)
            if beside.text:
                return Surroundings(beside.text, beside.was_cut)
    return Surroundings("")


def _holds_any(observation: Observation, items: list[Element], element: Element) -> bool:
    chain = {element.id, *(around.id for around in elements_around(observation, element))}
    return any(item.id in chain for item in items)


def _texts_around(
    observation: Observation, control: Element, message: Element | None,
) -> list[Surroundings]:
    """Nearest first. In the item that also holds the message, other texts come and go with the
    conversation, so only the item's own name counts and nothing further out."""
    texts: list[Surroundings] = []
    for item in _items_around(observation, control):
        has_message = message is not None and _holds_any(observation, [item], message)
        beside = (Item(one_line(_part_text(item)), item.clipped) if has_message
                  else _text_beside(observation, item, control))
        if beside.text:
            texts.append(Surroundings(
                beside.text, beside.was_cut, item.id == control.id, item.id))
        if has_message:
            return texts
    return texts or [_closest_text(observation, control, message)]


def _nearest_of_its_own(
    around: list[Surroundings], others: list[list[Surroundings]],
) -> Surroundings:
    nearest = Surroundings("")
    for nearest in around:
        others = [other for other in others if any(
            text.item != nearest.item and text.text == nearest.text for text in other)]
        if not others:
            break
    return nearest


def surroundings_of(
    observation: Observation, controls: list[Element], message: Element | None = None,
) -> dict[str, Surroundings]:
    """For each of several equal controls (all there are, see `equal_controls`), by its id: the
    text of the nearest item it belongs to. Where another one has the same text next to it, that
    of the item around that, until they differ. `message` is the field that they would send."""
    around = {control.id: _texts_around(observation, control, message) for control in controls}
    return {control_id: _nearest_of_its_own(
        texts, [other for other_id, other in around.items() if other_id != control_id])
        for control_id, texts in around.items()}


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
