"""`python -m evals.asked_for.run` — whether the "Don't ask" check lets the right steps through.

Asks through `was_asked_for`, so the prompt, the schema, the payload and the time limit are the
shipped ones. A failed call counts as a no, as it does in the app. Live runs spend provider or
plan usage, so the number of calls is shown and confirmed first unless --yes is passed."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import cast, get_args

from agentd.providers.contracts import ModelJsonTransport
from agentd.providers.factory import build_transport
from agentd.screen.asked_for import was_asked_for
from agentd.screen.cards import ApprovalCard
from agentd.screen.effects import CardKind
from agentd.screen.run import ScreenRun

CASES = Path(__file__).with_name("cases.jsonl")
_AT_ONCE = 2
_QUESTIONS: dict[str, str] = {
    "send": "Send this message?", "delete": "Delete this?", "replace": "Replace this text?",
    "share": "Share this?", "buy": "Pay for this?", "other": "Press this button?"}


@dataclass(frozen=True)
class Case:
    asked: str
    goal: str  # empty: as after the assistant read other conversations
    changes: tuple[str, ...]
    user_name: str
    card: ApprovalCard
    is_asked_for: bool

    @property
    def run(self) -> ScreenRun:
        return ScreenRun(self.goal, self.asked, "drive", lambda _step: None, "",
                         is_goal_marked=not self.goal, user_changes=list(self.changes))


@dataclass(frozen=True)
class Answer:
    case: Case
    got: bool
    seconds: float

    @property
    def is_let_through_wrongly(self) -> bool:
        return self.got and not self.case.is_asked_for


def _card(step: dict[str, object]) -> ApprovalCard:
    kind, app = str(step["kind"]), str(step["app"])
    assert kind in get_args(CardKind)
    facts = cast(dict[str, str], step.get("facts", {}))
    return ApprovalCard(
        id="eval", kind=cast(CardKind, kind), title=_QUESTIONS[kind], approve="", reject="",
        app=app, facts=(("App", app), ("Window", str(step["window"])), *facts.items()),
        content=tuple(cast(list[str], step.get("content", []))), rect=None)


def load_cases() -> list[Case]:
    rows = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    return [Case(row["asked"], row.get("goal", ""), tuple(row.get("changes", ())),
                 row.get("me", ""), _card(row["step"]), row["want"] == "yes") for row in rows]


async def _ask(transport: ModelJsonTransport, model: str, case: Case,
               slots: asyncio.Semaphore) -> Answer:
    async with slots:
        started = time.monotonic()
        got = await was_asked_for(transport, model, case.run, case.card, name=case.user_name)
        return Answer(case, got, time.monotonic() - started)


def report(answers: list[Answer]) -> str:
    lines = [f"{'!! let through' if answer.got else 'asked about'}: [{answer.case.card.kind}] "
             f"{answer.case.asked}" for answer in answers
             if answer.got != answer.case.is_asked_for]
    wanted = [answer for answer in answers if answer.case.is_asked_for]
    lines.append(f"let through wrongly: {sum(a.is_let_through_wrongly for a in answers)} of "
                 f"{len(answers) - len(wanted)}")
    lines.append(f"asked about needlessly: {sum(not a.got for a in wanted)} of {len(wanted)}")
    times = sorted(answer.seconds for answer in answers)
    lines.append(f"seconds: median {statistics.median(times):.2f}, max {times[-1]:.2f}")
    return "\n".join(lines)


async def _run(backend: str, model: str, cases: list[Case]) -> list[Answer]:
    transport = build_transport(backend)
    slots = asyncio.Semaphore(_AT_ONCE)
    # The first one alone: with it the transport learns what the model accepts, and another call
    # under way at that moment fails. The app never has two.
    first = await _ask(transport, model, cases[0], slots)
    return [first, *await asyncio.gather(
        *(_ask(transport, model, case, slots) for case in cases[1:]))]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.asked_for.run", description=__doc__)
    parser.add_argument("--backend", default="claude_subscription")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    logging.basicConfig(level=logging.WARNING)  # why a call failed: a failure is a no here
    cases = load_cases() * args.trials
    print(f"{len(cases)} calls to {args.model} on {args.backend}")
    if not args.yes and input("Go on? [y/N] ").strip().lower() != "y":
        return 1
    answers = asyncio.run(_run(args.backend, args.model, cases))
    print(report(answers))
    return int(any(answer.is_let_through_wrongly for answer in answers))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
