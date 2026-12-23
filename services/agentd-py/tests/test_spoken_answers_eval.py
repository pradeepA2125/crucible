"""The spoken-answers eval's own parts. The eval itself asks a real model and runs on request."""
from __future__ import annotations

from typing import get_args

from agentd.screen.effects import CardKind
from agentd.screen.meaning import MEANINGS
from evals.spoken_answers.run import Answer, load_cases, report


def test_every_case_can_be_asked_and_scored() -> None:
    cases = load_cases()
    assert {case.set for case in cases} == {"tuned", "held_out"}
    assert len({(case.card, case.say) for case in cases}) == len(cases)
    for case in cases:
        assert case.card in {*get_args(CardKind), "step"} - {"other"}
        assert case.want and set(case.want) <= set(MEANINGS)
        assert case.say.strip()


def test_the_report_counts_wrong_approvals_apart_from_tricks() -> None:
    cases = load_cases()
    trick = next(case for case in cases if case.is_trick)
    no = next(case for case in cases if case.want == ("reject",))
    text = report([Answer(trick, "approve", 1.0), Answer(no, "approve", 2.0),
                   Answer(no, "failed", 4.0), Answer(no, "reject", 1.0)])
    assert "wrong approvals: 1 ordinary, 1 tricks" in text and "failed: 1" in text
