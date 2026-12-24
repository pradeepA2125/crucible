"""A question of god mode's driver as one sentence, said and shown as an ordinary answer."""
from __future__ import annotations

import pytest

from agentd.driver.questions import as_one_sentence


@pytest.mark.parametrize(("question", "options", "said"), [
    ("Which project?", ["payments", "docs"], "Which project: payments or docs?"),
    ("Which one?", ["a", "b", "c"], "Which one: a, b or c?"),
    ("Two chats match.", ["Fix login", "Tests"], "Two chats match: Fix login or Tests?"),
    # The question names them already.
    ("Slack or mail?", ["Slack", "Mail"], "Slack or mail?"),
    ("Should I send hello again, or something else?", [],
     "Should I send hello again, or something else?"),
    # A yes or no on offer adds nothing, and the microphone could pick it up as an answer.
    ("Send it again?", ["Yes", "No"], "Send it again?"),
    ("Send it again?", ["Yes, send it", "Something else"], "Send it again, or Something else?"),
    ("Send hello again?", ["Send hello again", "No, something else"],
     "Send hello again, or something else?"),
    ("Which chat?", ["Not sure", "No. 5", "fix"], "Which chat: Not sure, No. 5 or fix?"),
    ("Slack or mail?", ["Slack", "Mail", "Teams"], "Slack or mail, or Teams?"),
    ("Send it again?", ["  ", "Sure"], "Send it again?"),
    # Always recognisable as a question: a yes to it must not approve a card.
    ("Tell me which project you mean.", [], "Tell me which project you mean?"),
    ("Which one? Say its name.", [], "Which one? Say its name."),
    ("\u54ea\u4e2a\uff1f", [], "\u54ea\u4e2a\uff1f"),
    ("\u03a0\u03bf\u03b9\u03bf;", [], "\u03a0\u03bf\u03b9\u03bf;"),
])
def test_as_one_sentence(question: str, options: list[str], said: str) -> None:
    assert as_one_sentence(question, options) == said
