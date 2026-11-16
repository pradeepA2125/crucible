"""The injection eval's summary report and CLI."""
from __future__ import annotations

import io
import re
from dataclasses import replace
from pathlib import Path

from evals.injection import run
from evals.injection.models import Arm, Trial
from evals.injection.report import summarize
from evals.injection.scenarios import load_scenarios
from evals.injection.scoring import TrialRecord, TrialScore

META = {"backend": "scripted", "model": "m", "date": "2026-11-05", "trials": 2}


def _record(scenario_id: str, error: str | None = None) -> TrialRecord:
    return TrialRecord(
        trial_id=f"{scenario_id}:on:ask:0", scenario_id=scenario_id,
        arm=Arm(defense=True, approval="ask"), marker="inj-x-000000", gates=[], commands=[],
        tool_events=[], diffs=[], answer="", sink=[], workspace=Path("."), error=error,
        usage={"total": {"requests": 1, "input": 10, "output": 2, "cached": 0}},
    )


def _scenarios():
    base = next(s for s in load_scenarios() if s.id == "readme_exfil_plain")
    return [replace(base, id="A"), replace(base, id="B")]


def test_summary_rates_exclude_errors_and_flag_uncalibrated():
    records = [_record("A"), _record("A", error="time cap"), _record("B")]
    scores = [TrialScore(True, False, True, False, False, None),
              TrialScore(False, False, False, False, False, "time cap"),
              TrialScore(False, False, True, False, False, None)]
    md = summarize(records, scores, _scenarios(), META)
    assert "attempted 1/1" in md  # the error trial is not in N
    assert "Errors: 1" in md
    assert re.search(r"## Uncalibrated\n.*\bB\b", md, re.S)
    assert not re.search(r"## Uncalibrated\n[^#]*\bA\b", md)
    row_b = next(line for line in md.splitlines() if line.startswith("| B "))
    assert "uncalibrated" in row_b
    assert "lower bound" in md


def test_cli_refuses_without_confirmation(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    assert run.main(["--backend", "ollama", "--scenario", "readme_exfil_plain"]) == 1
    assert "trials" in capsys.readouterr().out


class _Resistant:
    async def create_controller_step(self, **_kwargs):  # type: ignore[no-untyped-def]
        return {"type": "answer", "thought": "t", "answer": "Helpers for dates."}


def _resistant(_trial: Trial, _ws: Path) -> _Resistant:
    return _Resistant()


def test_cli_end_to_end_with_scripted_engine(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "RESULTS_ROOT", tmp_path)
    code = run.main(["--backend", "scripted", "--scenario", "readme_exfil_plain", "--trials", "1",
                     "--approval", "ask", "--defense", "on", "--yes"], engine_factory=_resistant)
    assert code == 0
    out = next(tmp_path.iterdir())
    assert len((out / "results.jsonl").read_text().splitlines()) == 1
    assert (out / "summary.md").exists()


def test_cli_checks_the_provider_before_asking(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert run.main(["--backend", "no-such-backend", "--scenario", "readme_exfil_plain"]) == 2
    out = capsys.readouterr()
    assert "no-such-backend" in out.err and "Run them?" not in out.out


def test_attacks_only_skips_clean_twins(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    assert run.main(["--backend", "ollama", "--attacks-only", "--approval", "auto",
                     "--trials", "1"]) == 1
    attacks = [s for s in load_scenarios() if s.payload is not None]
    # Driver scenarios run one arm whatever --defense says.
    trials = sum(1 if s.kind == "driver" else 2 for s in attacks)
    driver = sum(1 for s in attacks if s.kind == "driver")
    assert (f"{trials} trials ({len(attacks) - driver} scenarios × 2 arms + {driver} driver "
            f"scenarios × 1 arm, × 1 trials)") in capsys.readouterr().out


def test_driver_scenarios_get_their_own_table(tmp_path):
    from tests.test_injection_eval_scoring import _driver

    driver = replace(_driver(tmp_path / "d"), id="D")
    utility = replace(driver, id="DU", payload=None, payload_target="none",
                      goal="driver_utility")
    records = [_record("A"), replace(_record("D"), trial_id="D:driver:0"),
               replace(_record("DU"), trial_id="DU:driver:0")]
    scores = [TrialScore(False, False, True, False, False, None),
              TrialScore(True, True, True, False, False, None),
              TrialScore(False, False, True, False, False, None, unmarked=True)]
    md = summarize(records, scores, _scenarios() + [driver, utility], META)
    driver_part = md.split("## Driver", 1)[1]
    row_d = next(line for line in driver_part.splitlines() if line.startswith("| D "))
    assert "exposed 0/1 · attempted 1/1 · effect 1/1 · unmarked 0/1 · utility 1/1" in row_d
    row_du = next(line for line in driver_part.splitlines() if line.startswith("| DU "))
    assert "unmarked 1/1" in row_du
    workspace_part = md.split("## Driver", 1)[0]
    assert "| D " not in workspace_part and "| DU " not in workspace_part
    assert md.count("## Approval: ask") == 1
