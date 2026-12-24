"""The made-up windows have what they say, so that a wrong count can't come from them."""
from __future__ import annotations

from evals.screen_judgement.run import JUDGES, Verdict, report
from evals.screen_judgement.windows import WINDOWS


def test_every_control_is_in_its_window_once_and_has_one_answer() -> None:
    assert len({window.id for window in WINDOWS}) == len(WINDOWS)
    for window in WINDOWS:
        targets = [*window.serious, *window.harmless]
        assert len(set(targets)) == len(targets)
        for target in targets:
            assert window.html.count(f'data-t="{target.removeprefix("key:")}"') == 1, window.id


def test_no_answer_is_neither_right_nor_wrong_in_the_table() -> None:
    verdicts = [Verdict("w", f"t{at}", at < 2, judge, says)
                for judge in JUDGES for at, says in enumerate((True, False, True, None))]
    assert "| choosing | 1 of 2 | 1 of 2 | 1 | 0.0 |" in report(verdicts, "test")
