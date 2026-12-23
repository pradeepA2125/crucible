"""Random lists and grids of people, each with an equal button: what the card of each button
says. Where the entries lie farther apart than their own parts, it has to name everything of its
own entry, nothing of another, and give no note. `python -m tests.test_screen_belonging_sweep`
prints the counts, also for the layouts whose spacing is misleading."""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from typing import Literal

import pytest

from agentd.screen.cards import build_card
from agentd.screen.prompts import Element, Observation
from agentd.screen.reading import place_of

NAMES = ("Anna", "Ben", "Cora", "Dan", "Eve", "Finn", "Gus")
LINE, WIDTH = 16, 70
Shape = Literal["button right", "button left", "button below", "button above", "button between"]
SHAPES: tuple[Shape, ...] = (
    "button right", "button left", "button below", "button above", "button between")


@dataclass(frozen=True)
class Layout:
    shape: Shape
    lines: int  # of text in each entry
    button_line: float  # beside which one it is, from 0 (the upper) to 1 (the lower)
    is_button_first: bool  # in the order of the look
    inside: int  # points between two lines
    between: int  # points between two entries, in both directions
    columns: int
    is_wide: bool  # the button is at the far side of its cell
    people: int
    title: str | None
    has_footer: bool
    has_second_button: bool
    is_uneven: bool = False  # every second entry has a line less

    @property
    def is_clear(self) -> bool:
        """The entries lie farther apart than their parts, in a direction in which they stand
        beside each other."""
        has_far_button = self.shape == "button left" or (
            self.is_wide and self.shape == "button right")
        return self.between > self.inside + 2 and not (self.is_one_row and has_far_button)

    @property
    def is_one_row(self) -> bool:
        return self.columns >= self.people

    def lines_of(self, person: int) -> list[str]:
        count = self.lines - (1 if self.is_uneven and person % 2 and self.lines > 1 else 0)
        return [NAMES[person], *(f"{NAMES[person]} {line}" for line in range(1, count))]


def _random_layout(rng: random.Random, *, is_uneven: bool = False) -> Layout:
    people = rng.randint(2, 6)
    return Layout(
        shape=rng.choice(SHAPES), lines=rng.randint(1, 4), button_line=rng.choice((0, 0.5, 1)),
        is_button_first=rng.random() < 0.3, inside=rng.choice((0, 3, 6, 10, 16)),
        between=rng.choice((8, 12, 18, 24, 31, 48)), columns=min(rng.choice((1, 1, 2, 3)), people),
        is_wide=rng.random() < 0.6, people=people,
        title=rng.choice((None, "AXHeading", "AXStaticText")), has_footer=rng.random() < 0.5,
        has_second_button=rng.random() < 0.3, is_uneven=is_uneven)


def _element(name: str, role: str, said: str, x: float, y: float, width: float = WIDTH) -> Element:
    is_text = role == "AXStaticText"
    return Element.model_validate({
        "id": name, "parent": "w", "role": role, "value": said if is_text else None,
        "label": None if is_text else said,
        "frame": {"x": x, "y": y, "width": width, "height": LINE}})


def _entry(layout: Layout, person: int, x: float, y: float) -> list[Element]:
    said, step = layout.lines_of(person), LINE + layout.inside
    is_beside = layout.shape in ("button right", "button left")
    after = {"button below": len(said), "button above": 0,
             "button between": (len(said) + 1) // 2}.get(layout.shape, len(said) + 1)
    text_x = x + (100 if layout.shape == "button left" else 0)
    texts = [_element(f"t{person}.{n}", "AXStaticText", line, text_x,
                      y + step * (n + (0 if is_beside or n < after else 1)))
             for n, line in enumerate(said)]
    button_x = x + ((300 if layout.is_wide else 78) if layout.shape == "button right" else 0)
    button_y = y + step * (layout.button_line * (len(said) - 1) if is_beside else after)
    buttons = [_element(f"b{person}", "AXButton", "Pay", button_x, button_y, 40)]
    if layout.has_second_button:
        buttons.append(_element(f"d{person}", "AXButton", "Deny", button_x + 48, button_y, 40))
    if is_beside:
        return buttons + texts if layout.is_button_first else texts + buttons
    return texts[:after] + buttons + texts[after:]


def _look(layout: Layout) -> Observation:
    elements = [Element.model_validate({
        "id": "w", "role": "AXWindow", "label": "Page",
        "frame": {"x": 0, "y": 0, "width": 1400, "height": 3000}})]
    y: float = 40
    if layout.title:
        elements.append(_element("title", layout.title, "All", 0, y))
        y += LINE + layout.between
    cell = (390 if layout.is_wide else 190) + layout.between
    for start in range(0, layout.people, layout.columns):
        row = [each for column, person in enumerate(
            range(start, min(start + layout.columns, layout.people)))
            for each in _entry(layout, person, column * cell, y)]
        elements += row
        y = max(place.y + LINE for each in row if (place := place_of(each))) + layout.between
    if layout.has_footer:
        elements.append(_element("footer", "AXStaticText", "Page 1", 0, y))
    return Observation.model_validate({"app": {"name": "App"}, "elements": elements})


def _result(layout: Layout, look: Observation, person: int) -> str:
    facts = dict(build_card({"type": "press", "element_id": f"b{person}"}, look, "outward").facts)
    shown = facts.get("Next to it", "").split(", ")
    note = " and the note" if "Note" in facts else ""
    if any(said.startswith(other) and not said.endswith("(below it)") for said in shown
           for at, other in enumerate(NAMES) if at != person):
        return "shows another entry" + note
    if not set(layout.lines_of(person)) <= {said.removesuffix(" (below it)") for said in shown}:
        return "misses some of its own" + note
    return "right" + note


def _sweep(layouts: list[Layout]) -> dict[Layout, Counter[str]]:
    results: dict[Layout, Counter[str]] = {}
    for layout in layouts:
        look = _look(layout)
        results[layout] = Counter(_result(layout, look, at) for at in range(layout.people))
    return results


def _layouts(count: int, *, is_uneven: bool = False) -> list[Layout]:
    rng = random.Random(5)
    return [_random_layout(rng, is_uneven=is_uneven) for _ in range(count)]


def test_entries_farther_apart_than_their_parts_are_told_apart() -> None:
    clear = [layout for layout in _layouts(1500) if layout.is_clear]
    assert {layout.shape for layout in clear} == set(SHAPES)
    for layout, result in _sweep(clear).items():
        # Over a single row a plain title nearer than the columns could be the first one's.
        may_have_note = layout.is_one_row and layout.title == "AXStaticText"
        assert set(result) <= {"right", *(["right and the note"] if may_have_note else [])}, layout


def test_with_a_line_less_in_some_entries_no_other_one_is_shown() -> None:
    clear = [layout for layout in _layouts(1500, is_uneven=True) if layout.is_clear]
    for layout, result in _sweep(clear).items():
        assert not {"shows another entry", "misses some of its own"} & set(result), layout


def test_no_approval_survives_a_change_of_the_entrys_own_text() -> None:
    """Whatever the card says, and however close the neighbour's text is."""
    rng = random.Random(72)
    survived = []
    for layout in (_random_layout(rng, is_uneven=at % 2 == 1) for at in range(400)):
        look = _look(layout)
        for person in range(1, layout.people - 1):
            step = {"type": "press", "element_id": f"b{person}"}
            card = build_card(step, look, "outward")
            for line in range(len(layout.lines_of(person))):
                changed = look.model_copy(update={"elements": [
                    each.model_copy(update={"value": "Mallory"})
                    if each.id == f"t{person}.{line}" else each for each in look.elements]})
                if card.covers(build_card(step, changed, "outward")):
                    survived.append((layout, person, line))
    assert not survived, f"{len(survived)}, such as {survived[0]}"



@pytest.mark.parametrize("columns", [1, 2, 3])
@pytest.mark.parametrize("button_line", [0, 0.5, 1])
def test_every_row_spacing_with_the_button_beside_each_line(
        columns: int, button_line: float) -> None:
    layouts = [Layout("button right", lines, button_line, False, 6, between, columns, True, 6,
                      "AXHeading", False, False)
               for lines in (1, 2, 3, 4) for between in range(12, 49, 6)]
    wrong = {layout: result for layout, result in _sweep(layouts).items()
             if set(result) != {"right"}}
    assert wrong == {}


if __name__ == "__main__":
    for uneven in (False, True):
        for clear in (True, False):
            chosen = [each for each in _layouts(20_000, is_uneven=uneven)
                      if each.is_clear is clear]
            swept = _sweep(chosen)
            print(f"{'uneven' if uneven else 'even'} entries, "
                  f"{'clear' if clear else 'misleading'} spacing, {len(chosen)} layouts:",
                  dict(sum(swept.values(), Counter())))
            bad = Counter(
                (each.shape, "first" if each.is_button_first else "", each.button_line,
                 f"{each.columns} columns", "one row" if each.is_one_row else "", result)
                for each, results in swept.items() for result in results if result != "right")
            for kind, count in bad.most_common(12):
                print("   ", count, *kind)
