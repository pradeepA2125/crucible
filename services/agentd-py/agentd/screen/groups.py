"""What in a window belongs together, by the groups that the app itself draws."""
from __future__ import annotations

from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import element_by_id, elements_around, elements_inside, place_of

_PAGE_ROLES = frozenset({"AXWindow", "AXWebArea", "AXScrollArea"})
DIALOG_ROLES = frozenset({"AXSheet", "AXDialog", "AXSystemDialog"})
# They show a state, and are neither a text nor something to choose.
STATE_ROLES = frozenset({
    "AXSlider", "AXSwitch", "AXIncrementor", "AXDisclosureTriangle", "AXScrollBar",
    "AXSplitter", "AXValueIndicator", "AXProgressIndicator", "AXBusyIndicator"})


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


def _covers_half(look: Observation, holder: Element) -> bool:
    window, place = place_of(look.elements[0]), place_of(holder)
    if window is None or place is None:
        return False
    shared = window.shared_with(place)
    return shared is not None and 2 * shared.area > window.area
