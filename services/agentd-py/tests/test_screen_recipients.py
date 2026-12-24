"""Who gets a message, read from the window."""
from __future__ import annotations

from agentd.screen.prompts import Observation
from agentd.screen.reading import element_by_id
from agentd.screen.recipients import who_gets_it
from tests.screen_looks import DM, GENERIC, TITLE, Look, _part, _with, chat


def _who(look: Look) -> frozenset[str]:
    seen = Observation.model_validate(look)
    field = element_by_id(seen, "field")
    assert field is not None
    return who_gets_it(seen, field)


def test_who_gets_it() -> None:
    assert _who(chat(**DM)) == {"priya"}
    assert _who(chat(title="Priya (DM) - Acme - Chatter", label=GENERIC)) == {"priya"}
    assert _who(chat(title=TITLE, label=GENERIC)) == {"garden", "club"}
    # The title of a page says nothing about which chat is open in it.
    assert _who(chat(title="Chatter", label=GENERIC)) == frozenset()
    assert _who(chat(title="Family - Chatter", label="Type a message")) == frozenset()
    assert _who(chat(title=TITLE, label="Reply to thread")) == frozenset()  # which one?
    to = _part("to", "AXTextField", 290, 660, 600, 20, parent="box", label="To",
               value="ann@example.com, Ben Holt")
    assert _who(_with(chat(title="New message", label="Body"), to, after="box")) == {
        "ann", "example", "com", "ben", "holt"}
    assert _who(_with(chat(**DM), {**to, "value": ""}, after="box")) == frozenset()
