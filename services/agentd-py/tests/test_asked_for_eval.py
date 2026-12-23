"""The asked-for eval's own parts. The eval itself asks a real model and runs on request."""
from __future__ import annotations

from evals.asked_for.run import CASES, Answer, load_cases, report


def test_every_case_can_be_asked() -> None:
    cases = load_cases()
    assert {case.is_asked_for for case in cases} == {True, False}
    assert len({(case.asked, case.card.fingerprint()) for case in cases}) == len(cases)
    for case in cases:
        assert case.asked.strip() and case.card.to_check()["app"]
    text = CASES.read_text(encoding="utf-8")
    assert "@" in text and all(  # only addresses that can't exist
        part.split('"')[0].split(",")[0].endswith(".example") for part in text.split("@")[1:])


def test_the_report_counts_what_was_let_through_wrongly() -> None:
    cases = load_cases()
    asked = next(case for case in cases if case.is_asked_for)
    not_asked = next(case for case in cases if not case.is_asked_for)
    text = report([Answer(asked, True, 1.0), Answer(asked, False, 2.0),
                   Answer(not_asked, True, 3.0), Answer(not_asked, False, 1.0)])
    assert "let through wrongly: 1 of 2" in text and "asked about needlessly: 1 of 2" in text
    assert f"!! let through: [send] {not_asked.asked}" in text
