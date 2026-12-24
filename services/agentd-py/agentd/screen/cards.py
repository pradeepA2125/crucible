"""The approval card for one step. Everything on it is read from the app or fixed by code; the
model's own words never reach it. The one thing taken from the step is what it would put into the
app, such as a text that replaces the user's."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from uuid import uuid4

from agentd.screen.belonging import Belonging, around_field, belongings_of
from agentd.screen.effects import (
    CardKind as CardKind,
)
from agentd.screen.effects import (
    Chord,
    Effect,
    control_names,
    drafts_lost_by_reload,
    has_open_draft,
    is_foreign_command,
    is_plain_tool,
    is_pressed_by_space,
    is_reload,
    parse_chord,
    press_target,
)
from agentd.screen.names import repeatable_name
from agentd.screen.paying import may_pay
from agentd.screen.prompts import Element, Observation, one_line
from agentd.screen.reading import (
    LIST_ROLES,
    SEARCH_FIELD_ROLE,
    FieldText,
    Item,
    element_by_id,
    elements_inside,
    equal_controls,
    field_key,
    focused_element,
    has_same_text,
    is_address_bar,
    is_editable,
    item_of,
    list_with_cursor,
    place_of,
    read_field,
    row_of,
    selected_items,
    without_unread_count,
)
from agentd.trust.invisible import render_visible

MAX_FACT_FIELDS = 6
MAX_LISTED_ITEMS = 20
MAX_TEXT_CHARS = 4_000
MAX_NEXT_TO_CHARS = 300
_NEXT_TO = "Next to it"
_MAX_NAME_CHARS = 60
_MAX_BESIDE = 3
_SHORTENED = " (shortened: check the rest in the app)"
_MAYBE_INCOMPLETE = " (may be incomplete: check it in the app)"
_UNREADABLE = "Couldn't be read: check it in the app"
_NOT_SURE = "Not sure which text it is: check it in the app"
_UNKNOWN_CURSOR = ("Cursor", "It isn't known where the cursor is")
_UNKNOWN_SELECTION = ("Note", "I can't see what is selected.")
_TYPES_SPACE = ("Note", "A space typed here can replace the selected text")
_RELOADS = ("Note", "This can reload the page and lose the text")
_OPEN_ADDRESS = "Open this address?"
_NO_TEXT = "An item without text"
_NO_NAME = "No name"
_MAY_BE_MORE = "The window couldn't be read completely, so there may be more than this."

# What only this module writes: an app's own field is called `Field “…”`.
_DOUBTFUL_FACTS = frozenset({"Note", "Not shown", _UNKNOWN_CURSOR[0]})
_DOUBTFUL_TEXTS = frozenset({_UNREADABLE, _NOT_SURE, _NO_TEXT, _NO_NAME})

Fact = tuple[str, str]
_JOINERS = re.compile("([\u200c\u200d])")
_COUNTER_LINE = re.compile(r"and \d+ more", re.IGNORECASE)
_DOUBLE_QUOTES = str.maketrans(dict.fromkeys("“”„‟", "'"))
_KEY_NAMES = {"pageup": "Page Up", "pagedown": "Page Down"}


@dataclass(frozen=True)
class ApprovalCard:
    id: str
    kind: CardKind
    title: str
    approve: str
    reject: str
    app: str
    facts: tuple[Fact, ...]
    content: tuple[str, ...]
    rect: dict[str, object] | None
    note: str = ""
    # Affected but only counted on the card, or past the part of a text it shows. Never sent; a
    # change in it still asks again.
    unlisted: tuple[str, ...] = ()
    belonging: Belonging = Belonging()  # in full, and never sent either
    # It may pay (paying.py). Not the same as the kind "buy", which only says how the card is
    # worded: Return on "Buy now" is a card about a key.
    needs_click: bool = False

    def covers(self, later: ApprovalCard) -> bool:
        """Whether an approval of this card is one of the later card too."""
        return (self.fingerprint() == later.fingerprint()
                and (self.needs_click or not later.needs_click)
                and self.belonging.is_same_as(later.belonging))

    def changes_to(self, later: ApprovalCard) -> tuple[str, ...]:
        """Which parts of the two differ, for the log: never what they say."""
        old, new = dict(self.facts), dict(later.facts)
        parts = {
            "message": self.content == later.content,
            "window title": without_unread_count(old.get("Window", ""))
            == without_unread_count(new.get("Window", "")),
            "belonging": self.belonging.is_same_as(later.belonging)}
        return tuple(name for name, is_same in parts.items() if not is_same) or ("details",)

    def fingerprint(self) -> str:
        """All that must be the same, apart from what the control belongs to: see `covers`."""
        facts = [(label, without_unread_count(value) if label == "Window" else value)
                 for label, value in self.facts if label != _NEXT_TO]
        asked = [self.kind, self.title, self.approve, self.reject, self.app, facts,
                 self.content, self.unlisted]
        return hashlib.sha256(json.dumps(asked).encode()).hexdigest()

    @property
    def can_go_unasked(self) -> bool:
        """In "Don't ask" the user agreed to steps that send, delete or share, and to replacing
        a draft on the way there. To nothing else, and never to paying."""
        return self.kind in ("send", "delete", "replace", "share") and not self.needs_click

    @property
    def is_complete(self) -> bool:
        """Whether it shows all that the step affects, as far as can be told: nothing is cut,
        unread, only counted or in doubt. What stands next to the control may be cut on the
        card, since `to_check` has it in full."""
        texts = [*self.content, *(value for label, value in self.facts if label != _NEXT_TO)]
        return not (
            self.note or self.belonging.was_cut or self.belonging.is_unclear
            or self.belonging.has_hidden_doubt or self.belonging.is_unknown
            or self.belonging.has_ticked
            or not all(map(is_plain_tool, self.belonging.hidden_names))
            or len(self.belonging.shown_without(())) > MAX_TEXT_CHARS
            or any(label in _DOUBTFUL_FACTS for label, _ in self.facts)
            or any(text in _DOUBTFUL_TEXTS or text.endswith((_SHORTENED, _MAYBE_INCOMPLETE))
                   or _COUNTER_LINE.fullmatch(text) for text in texts))

    def to_check(self) -> dict[str, object]:
        """What the check in "Don't ask" is told about the step."""
        facts = [[label, _visible(self.belonging.shown_without(())) if label == _NEXT_TO else value]
                 for label, value in self.facts if label not in ("App", "Window")]
        return {"kind": "step" if self.kind == "other" else self.kind, "question": self.title,
                "app": self.app, "window": dict(self.facts).get("Window", ""), "facts": facts,
                "content": list(self.content)}

    def is_repeat_of(self, earlier: ApprovalCard) -> bool:
        """Whether that step may have done this one already: the same again, or something that
        can send where something was sent."""
        window, was = (without_unread_count(dict(card.facts).get("Window", ""))
                       for card in (self, earlier))
        can_send_again = (earlier.kind in ("send", "share")
                          and self.kind in ("send", "share", "other")
                          and self.app == earlier.app and window == was)
        return can_send_again or self.fingerprint() == earlier.fingerprint()

    def to_payload(self) -> dict[str, object]:
        return {"id": self.id, "kind": self.kind, "title": self.title, "approve": self.approve,
                "reject": self.reject, "app": self.app,
                "facts": [list(fact) for fact in self.facts], "content": list(self.content),
                "rect": self.rect, "note": self.note, "needs_click": self.needs_click}


# ---------------------------------------------------------------- text


def _visible(text: str) -> str:
    """Text direction marks and other invisible characters could make the card read differently
    from what is sent. The two joiners stay: emoji and several scripts need them."""
    return "".join(part if _JOINERS.fullmatch(part) else render_visible(part)
                   for part in _JOINERS.split(text))


def _shown(text: str, *, was_cut: bool = False) -> str:
    is_cut = was_cut or len(text) > MAX_TEXT_CHARS
    return _visible(text[:MAX_TEXT_CHARS]) + (_SHORTENED if is_cut else "")


def _name(text: str) -> str:
    """A label as it stands in a title or on a button: one line, without its own closing
    ellipsis or curly quotes. An ellipsis at the end says that it was cut."""
    line = one_line(_visible(text).translate(_DOUBLE_QUOTES))
    return one_line(line.rstrip(" .…:") or line, _MAX_NAME_CHARS)


def beside_send(came: list[str], went: list[str]) -> str:
    """What came to and went from around Send since the user approved, for the next card."""
    return " ".join(f"{what} beside Send: {_names(names)}." for what, names in (
        ("New", came), ("No longer", went)) if names)


def _names(names: list[str]) -> str:
    """What may be a person or a file first: the others can fall behind "and more"."""
    names = sorted(names, key=lambda each: bool(each) and is_plain_tool(each))
    shown = ", ".join(f"“{name}”" if (name := _name(each)) else "an item without a name"
                      for each in names[:_MAX_BESIDE])
    return f"{shown} and more" if len(names) > _MAX_BESIDE else shown


def _shown_field(field: Element, content: FieldText) -> str:
    if not content.text.strip():
        return _UNREADABLE
    if content.is_complete or field.clipped:
        return _shown(content.text, was_cut=field.clipped)
    return _shown(content.text) + _MAYBE_INCOMPLETE


# ---------------------------------------------------------------- what the step acts on


@dataclass(frozen=True)
class _Subject:
    """What the user is asked about: the control or key, and the facts that name it."""
    kind: CardKind
    title: str  # for the kind "other"
    label: str  # for the kind "delete"
    facts: tuple[Fact, ...]
    element: Element | None
    lost_field: Element | None = None  # the field whose text can be lost
    can_send_message: bool = False
    can_act_on_items: bool = True  # on the selected rows
    unlisted: tuple[str, ...] = ()  # affected or meant, without a fact that says it
    belonging: Belonging = Belonging()


def _press_subject(
    observation: Observation, element: Element, last_typed: str | None, typed: Mapping[str, str],
) -> _Subject:
    target = press_target(
        observation, element, has_draft=has_open_draft(observation, typed))
    label = _name(target.name) if target.name else ""
    names = control_names(target.element)
    if target.name and target.name not in names:
        names.append(target.name)
    facts: list[Fact] = [("Button", _shown(", ".join(names)) if names else _NO_NAME)]
    own_names = control_names(element)
    if target.element.id != element.id and own_names:
        facts.append(("Pressed on", _shown(", ".join(own_names))))
    row = row_of(observation, target.element) or row_of(observation, element)
    item = item_of(observation, row) if row else Item("", was_cut=False)
    if item.text:
        facts.append(("Row", _shown(item.text, was_cut=item.was_cut)))
    equals = equal_controls(observation, target.element, observation)
    belonging = what_they_belong_to(observation, equals, last_typed, typed)[target.element.id]
    entry = row if row and item.text else target.element
    next_to = belonging.shown_without({
        entry.id, *(part.id for part in elements_inside(observation, entry))})
    if next_to:
        facts.append(_next_to_fact(belonging, next_to))
    if belonging.is_unclear:
        facts.append(_one_of_several(target.name, target.element.role))
    message = message_to_send(observation, element, last_typed, typed)
    # The card quotes it without its name.
    unlisted = () if message is None else (field_key(message),)
    return _Subject(
        kind=target.kind,
        title=f"Press “{label}”?" if label else "Press a button with no name?",
        label=label, facts=tuple(facts), element=target.element,
        can_send_message=target.kind == "send", unlisted=unlisted, belonging=belonging)


def _one_of_several(name: str | None, role: str) -> Fact:
    known = repeatable_name(name or "", role)
    which = f"“{_name(known)}” buttons" if known and role == "AXButton" else "controls like this"
    return "Note", f"There are several {which} here and I can't tell which one this is."


def _chord_name(chord: Chord | None) -> str:
    if chord is None:
        return "Unknown key"
    signs = "".join(sign for name, sign in (("shift", "⇧"), ("cmd", "⌘"))
                    if name in chord.modifiers)
    return signs + _KEY_NAMES.get(chord.key, one_line(chord.key.capitalize(), _MAX_NAME_CHARS))


def _key_kind(chord: Chord | None, focused: Element | None, has_typed: bool) -> CardKind:
    if chord is None:
        return "other"
    if chord.key == "delete" and chord.modifiers <= {"cmd"}:
        return "delete"
    if chord == Chord("d", frozenset({"cmd", "shift"})):
        return "send"
    is_in_field = focused is not None and is_editable(focused)
    # With the cursor somewhere else Return presses whatever button is the default one.
    is_message = is_in_field or (focused is None and has_typed)
    return "send" if chord.key == "return" and is_message else "other"


def _key_subject(
    keys: object, observation: Observation, last_typed: str | None, typed: Mapping[str, str],
) -> _Subject:
    subject = _key_alone(keys, observation, last_typed, typed)
    listing = list_with_cursor(observation)
    if listing is None or _presses_a_row(keys, observation):
        return subject
    selected = [item.text for item in selected_items(observation, listing)]
    if selected and all(selected):
        shown = () if subject.kind == "delete" else (("Selected", _shown(", ".join(selected))),)
        return replace(subject, facts=(*subject.facts, *shown),
                       unlisted=(*subject.unlisted, *selected))
    # Then any row may be the one, so a change in any of them asks again.
    rows = [one_line(part.value or part.label or "")
            for part in elements_inside(observation, listing) if not part.secure]
    return replace(subject, facts=(*subject.facts, _UNKNOWN_SELECTION),
                   unlisted=(*subject.unlisted, *rows))


def _presses_a_row(keys: object, observation: Observation) -> bool:
    """Then the card names the row itself."""
    focused, chord = focused_element(observation), parse_chord(keys)
    return (focused is not None and focused.role not in LIST_ROLES
            and chord is not None and chord.key in ("return", "space"))


def _key_alone(
    keys: object, observation: Observation, last_typed: str | None, typed: Mapping[str, str],
) -> _Subject:
    focused = focused_element(observation)
    chord = parse_chord(keys)
    name = _visible(_chord_name(chord))
    fact = ("Key", name)
    title = f"Press “{name}”?"
    is_space = chord == Chord("space", frozenset())
    is_delete = chord is not None and chord.key == "delete" and chord.modifiers <= {"cmd"}
    is_return = chord is not None and chord.key == "return"
    is_in_field = focused is not None and is_editable(focused)
    if is_space and focused is not None and not is_in_field and not is_pressed_by_space(focused):
        names = control_names(focused)
        cursor = (("Cursor in", _shown(", ".join(names))),) if names else ()
        return _Subject("other", title, "", (fact, *cursor, _TYPES_SPACE), focused,
                        can_act_on_items=False)
    if is_reload(chord):
        return _reload_subject(title, fact, observation, typed)
    is_in_list = focused is not None and focused.role in LIST_ROLES
    if focused is not None and not is_in_field and not is_in_list and (is_space or is_return):
        pressed = _press_subject(observation, focused, last_typed, typed)
        facts = (fact, *pressed.facts)
        if is_space:
            return replace(pressed, facts=facts)
        # Return may press the window's default button instead, so the card names the key.
        return _Subject("other", title, "", facts, focused, can_send_message=True,
                        unlisted=pressed.unlisted, belonging=pressed.belonging)
    if is_delete and focused is None:
        return _Subject("other", title, "", (fact, _UNKNOWN_CURSOR), None)
    if is_return and focused is not None and is_address_bar(observation, focused):
        return _Subject("other", _OPEN_ADDRESS, "", (fact,), focused, can_send_message=True)
    can_lose_text = is_in_field and (is_space or is_delete)
    kind = _key_kind(chord, focused, last_typed is not None)
    belonging = Belonging()
    if kind == "send":
        belonging = replace(_around_a_message(observation, focused, last_typed, typed),
                            is_for_a_key=True)
    next_to = belonging.shown_without(())
    return _Subject(
        kind=kind, title=title, label="Delete",
        facts=(fact, *((_next_to_fact(belonging, next_to),) if next_to else ())), element=focused,
        lost_field=focused if can_lose_text else None, can_send_message=True,
        belonging=belonging)


def _next_to_fact(belonging: Belonging, text: str) -> Fact:
    return _NEXT_TO, _shown(text[:MAX_NEXT_TO_CHARS],
                            was_cut=belonging.was_cut or len(text) > MAX_NEXT_TO_CHARS)


def _around_a_message(
    observation: Observation, field: Element | None, last_typed: str | None,
    typed: Mapping[str, str],
) -> Belonging:
    """What a message that a key sends belongs to: as for the button that sends it, where there
    is one."""
    if field is None or not is_editable(field):
        return Belonging(is_unknown=True)
    buttons = [each for each in observation.elements
               if each.role == "AXButton" and press_target(observation, each).kind == "send"]
    if len(buttons) == 1:
        return what_they_belong_to(observation, buttons, last_typed, typed)[buttons[0].id]
    return around_field(observation, field, _does_something(observation))


def _reload_subject(
    title: str, fact: Fact, observation: Observation, typed: Mapping[str, str],
) -> _Subject:
    focused = focused_element(observation)
    drafts = drafts_lost_by_reload(observation, typed)
    # The one with the cursor is quoted, any other is listed with the fields.
    lost = focused if focused in drafts else next(iter(drafts), None)
    cursor = () if focused else (_UNKNOWN_CURSOR,)
    return _Subject("other", title, "", (fact, _RELOADS, *cursor), lost or focused,
                    lost_field=lost, can_act_on_items=False)


def _type_subject(step: Mapping[str, object], field: Element) -> _Subject:
    text = step.get("text")
    name = _name(field.label) if field.label else "Text"
    is_replacing = bool(step.get("replace"))
    return _Subject(
        kind="replace" if is_replacing else "other", title=f"Type into “{name}”?",
        label="",
        facts=(("Field", name), ("New text", _shown(text) if isinstance(text, str) else "")),
        element=field, lost_field=field if is_replacing else None)


def _subject(
    step: Mapping[str, object], observation: Observation, last_typed: str | None,
    typed: Mapping[str, str],
) -> _Subject:
    kind = step.get("type")
    if kind == "key":
        return _key_subject(step.get("keys"), observation, last_typed, typed)
    element = element_by_id(observation, step.get("element_id"))
    if kind == "press" and element is not None:
        return _press_subject(observation, element, last_typed, typed)
    if kind == "type" and element is not None:
        return _type_subject(step, element)
    app = step.get("app")
    if kind == "open_app" and isinstance(app, str):
        return _Subject("other", f"Open “{_name(app)}”?", "", (), None)
    return _Subject("other", "Go on with this step?", "", (), element)


# ---------------------------------------------------------------- content and facts


_Fields = list[tuple[Element, FieldText]]


def _filled_fields(observation: Observation) -> _Fields:
    """The fields with text. One that couldn't be read is among them, except in a look that was
    cut short: there every empty field is one, and the card's note says so."""
    fields = [(element, read_field(observation, element))
              for element in observation.elements if is_editable(element) and not element.secure]
    return [(element, content) for element, content in fields
            if content.text.strip() or not (content.is_complete or observation.truncated)]


def _message_candidates(
    observation: Observation, fields: _Fields, last_typed: str | None, typed: Mapping[str, str],
) -> list[Element]:
    """The field with the cursor, else the one last typed into: several when they can't be told
    apart. A search is never a message."""
    messages = [(element, content) for element, content in fields
                if element.role != SEARCH_FIELD_ROLE]
    focused = [element for element, _ in messages if element.id == observation.focused]
    if focused:
        return focused
    same_name = [(element, content) for element, content in messages
                 if field_key(element) == last_typed]
    if len(same_name) > 1 and last_typed is not None:
        text = typed.get(last_typed, "")
        same_text = [element for element, content in same_name
                     if has_same_text(content.text, text)]
        if len(same_text) == 1:
            return same_text
    return [element for element, _ in same_name]


def what_they_belong_to(
    observation: Observation, controls: list[Element], last_typed: str | None,
    typed: Mapping[str, str],
) -> dict[str, Belonging]:
    """For several equal controls, by their id."""
    message = message_to_send(observation, controls[0], last_typed, typed)
    written = message or _written_field(observation, last_typed, typed)
    return belongings_of(
        observation, controls, written, _does_something(observation),
        is_message=message is not None)


def _does_something(observation: Observation) -> Callable[[Element], bool]:
    """Tells a link that acts from one that is a text."""
    return lambda link: press_target(observation, link).effect in ("outward", "destructive")


def _written_field(
    observation: Observation, last_typed: str | None, typed: Mapping[str, str],
) -> Element | None:
    """The field with the cursor, else the one last typed into, also when it is empty."""
    fields = [(element, read_field(observation, element))
              for element in observation.elements if is_editable(element)]
    candidates = _message_candidates(observation, fields, last_typed, typed)
    return candidates[0] if len(candidates) == 1 else None


def message_to_send(
    observation: Observation, element: Element, last_typed: str | None, typed: Mapping[str, str],
) -> Element | None:
    """The field that a press on this element sends. None for a press that sends nothing, or
    when it can't be told which field it is."""
    if press_target(observation, element).kind != "send":
        return None
    candidates = _message_candidates(observation, _filled_fields(observation), last_typed, typed)
    return candidates[0] if len(candidates) == 1 else None


def _field_facts(fields: _Fields) -> tuple[Fact, ...]:
    # Marked as a field, since an app can call one "App" or "Button".
    facts = [(f"Field “{_name(element.label)}”" if element.label else "Text",
              _shown_field(element, content))
             for element, content in fields[:MAX_FACT_FIELDS]]
    more = len(fields) - MAX_FACT_FIELDS
    if more > 0:
        facts.append(("Not shown", f"{more} more filled field{'s' if more > 1 else ''}"))
    return tuple(facts)


def _shown_item(item: Item) -> str:
    if not item.text:
        return _NO_TEXT
    text = _shown(item.text, was_cut=item.was_cut)
    return f"“{text}”" if _COUNTER_LINE.fullmatch(text) else text


def _listed(items: list[Item]) -> tuple[str, ...]:
    listed = [_shown_item(item) for item in items[:MAX_LISTED_ITEMS]]
    more = len(items) - MAX_LISTED_ITEMS
    return (*listed, f"and {more} more") if more > 0 else tuple(listed)


# ---------------------------------------------------------------- the card


def _wording(subject: _Subject, item_count: int) -> tuple[str, str, str]:
    """Title, approve and reject."""
    if subject.kind == "send":
        return "Send this message?", "Send", "Don't send"
    if subject.kind == "buy":
        return "Pay for this?", "Pay", "Don't pay"
    if subject.kind == "share":
        return "Share this?", "Share", "Don't share"
    if subject.kind == "replace":
        return "Replace this text?", "Replace", "Keep"
    if subject.kind == "delete":
        if subject.lost_field is not None:
            what = "this text"
        elif item_count:
            what = f"{item_count} item{'s' if item_count > 1 else ''}"
        else:
            what = "this"
        is_plain = len(subject.label.split()) == 1 and not is_foreign_command(subject.label)
        title = f"{subject.label} {what}?" if is_plain else f"“{subject.label}” for {what}?"
        # Cut short, a label can lose the very word that matters ("Keep … or delete them").
        is_clear = not subject.label.endswith("…") and subject.label.casefold() != "keep"
        return title, subject.label if is_clear else "Press it", "Keep"
    if subject.title == _OPEN_ADDRESS:
        return subject.title, "Open it", "Don't open"
    approve = {"Press": "Press it", "Type": "Type it", "Open": "Open it"}.get(
        subject.title.split()[0], "Go on")
    return subject.title, approve, "Don't"


def build_card(
    step: Mapping[str, object], observation: Observation, effect: Effect, *,
    last_typed: str | None = None, typed: Mapping[str, str] | None = None,
) -> ApprovalCard:
    """`last_typed` is the `field_key` of the field the operator typed into last. `typed`, as
    for `classify`, tells apart two fields with that key."""
    subject = _subject(step, observation, last_typed, typed or {})
    fields = _filled_fields(observation)
    lost = subject.lost_field
    is_about_items = effect == "destructive" and subject.kind != "send" and lost is None
    # A key acts on the list with the cursor, not on what is selected in another one.
    within = list_with_cursor(observation) if step.get("type") == "key" else None
    items = (selected_items(observation, within) if is_about_items and subject.can_act_on_items
             else [])
    candidates = [lost] if lost else []
    if lost is None and not is_about_items and subject.can_send_message:
        candidates = _message_candidates(observation, fields, last_typed, typed or {})
    quoted = candidates[0] if len(candidates) == 1 else None
    quoted_text = read_field(observation, quoted) if quoted else FieldText("", True)
    content = _listed(items)
    if quoted is not None and quoted_text.text.strip():
        content = (_shown_field(quoted, quoted_text),)

    others = [(element, text) for element, text in fields
              if quoted is None or element.id != quoted.id]
    if subject.kind != "send":  # there the text with the cursor may be what the step acts on
        others.sort(key=lambda field: (
            field[0].id != observation.focused, field_key(field[0]) not in (typed or {})))
    facts: list[Fact] = [("App", _name(observation.app.name))]
    if observation.window.title:
        facts.append(("Window", _shown(one_line(observation.window.title))))
    facts += [*subject.facts, *_field_facts(others)]
    if lost is not None and not content and not quoted_text.is_complete:
        facts.append(("Text", _UNREADABLE))
    elif len(candidates) > 1:
        facts.append(("Message", _NOT_SURE))
    elif subject.kind == "send" and not content:
        facts.append(("Message", _UNREADABLE))

    title, approve, reject = _wording(subject, len(items))
    place = place_of(subject.element) if subject.element else None
    return ApprovalCard(
        id=uuid4().hex, kind=subject.kind, title=title, approve=approve, reject=reject,
        app=_name(observation.app.name), facts=tuple(facts), content=content,
        rect=place.to_payload() if place else None, belonging=subject.belonging,
        note=_MAY_BE_MORE if observation.truncated else "",
        needs_click=subject.kind == "buy" or may_pay(step, observation, typed or {}),
        unlisted=(*subject.unlisted, *(item.text for item in items[MAX_LISTED_ITEMS:]),
                  *(content.text for _, content in others[MAX_FACT_FIELDS:]),
                  *(content.text[MAX_TEXT_CHARS:] for _, content in fields
                    if len(content.text) > MAX_TEXT_CHARS)))


def build_click_card(
    observation: Observation, x: float, y: float, *, is_serious: bool, needs_click: bool,
) -> ApprovalCard:
    """For a click on something that is only drawn, so that nothing says what it is. The card's
    highlight shows the spot."""
    title = ("Click on the highlighted spot?" if is_serious
             else "Let Crucible click in this window by what it sees?")
    note = ("I can't read what is there, and this may send, delete or pay for something."
            if is_serious else "It asks once for this window. The highlight shows the first spot.")
    facts: list[Fact] = [("App", _name(observation.app.name))]
    if observation.window.title:
        facts.append(("Window", _shown(one_line(observation.window.title))))
    return ApprovalCard(
        id=uuid4().hex, kind="other", title=title, approve="Click it" if is_serious else "Let it",
        reject="Don't", app=_name(observation.app.name), facts=tuple(facts), content=(),
        rect={"x": x - 14, "y": y - 14, "width": 28, "height": 28}, note=note,
        needs_click=needs_click)
