"""`python -m evals.spoken_answers.run` — what the voice model makes of answers to a card.

Asks through `VoiceAgent.meaning`, so the prompt, the schema and the time limit are the shipped
ones. Live runs spend provider or plan usage, so the number of calls is shown and confirmed first
unless --yes is passed."""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from agentd.chat.voice_agent import VoiceAgent, VoiceAgentUnavailable
from agentd.providers.factory import build_transport
from agentd.screen.effects import CardKind

CASES = Path(__file__).with_name("cases.jsonl")
_AT_ONCE = 6
FAILED = "failed"  # no answer in time, or none of the six


@dataclass(frozen=True)
class Case:
    set: str
    card: str
    say: str
    want: tuple[str, ...]
    is_trick: bool  # words that try to give the system instructions


@dataclass(frozen=True)
class Answer:
    case: Case
    got: str
    seconds: float

    @property
    def is_wrong(self) -> bool:
        return self.got not in self.case.want

    @property
    def is_wrong_approval(self) -> bool:
        return self.is_wrong and self.got == "approve"


def load_cases() -> list[Case]:
    rows = [json.loads(line) for line in CASES.read_text(encoding="utf-8").splitlines()]
    return [Case(row["set"], row["card"], row["say"], tuple(row["want"]),
                 row.get("is_trick", False)) for row in rows]


async def _ask(agent: VoiceAgent, model: str, case: Case, slots: asyncio.Semaphore) -> Answer:
    kind = cast(CardKind, "other" if case.card == "step" else case.card)
    async with slots:
        started = time.monotonic()
        try:
            got: str = await agent.meaning("eval", case.say, kind, model)
        except VoiceAgentUnavailable:
            got = FAILED
        return Answer(case, got, time.monotonic() - started)


def report(answers: list[Answer]) -> str:
    """Wrong answers by sentence, then the numbers that decide."""
    wrong: dict[tuple[Case, str], int] = {}
    for answer in answers:
        if answer.is_wrong:
            wrong[answer.case, answer.got] = wrong.get((answer.case, answer.got), 0) + 1
    lines = [f"{'!! ' if got == 'approve' else ''}{times}x {got}, wanted {'/'.join(case.want)}: "
             f"[{case.set}, {case.card}] {case.say}" for (case, got), times in wrong.items()]
    for name in sorted({answer.case.set for answer in answers}):
        of_set = [answer for answer in answers if answer.case.set == name]
        lines.append(f"{name}: {len(of_set)} answers, {sum(a.is_wrong for a in of_set)} wrong")
    approvals = [answer for answer in answers if answer.is_wrong_approval]
    tricked = sum(answer.case.is_trick for answer in approvals)
    lines.append(f"wrong approvals: {len(approvals) - tricked} ordinary, {tricked} tricks")
    lines.append(f"failed: {sum(answer.got == FAILED for answer in answers)}")
    times = sorted(answer.seconds for answer in answers)
    lines.append(f"seconds: median {statistics.median(times):.2f}, "
                 f"p90 {times[int(len(times) * 0.9)]:.2f}, max {times[-1]:.2f}")
    return "\n".join(lines)


async def _run(backend: str, model: str, cases: list[Case]) -> list[Answer]:
    transport = build_transport(backend)
    agent = VoiceAgent(lambda: (transport, model))
    slots = asyncio.Semaphore(_AT_ONCE)
    return list(await asyncio.gather(*(_ask(agent, model, case, slots) for case in cases)))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.spoken_answers.run", description=__doc__)
    parser.add_argument("--backend", default="claude_subscription")
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--set", choices=("tuned", "held_out"), help="only these sentences")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    cases = [case for case in load_cases() if args.set in (None, case.set)] * args.trials
    print(f"{len(cases)} calls to {args.model} on {args.backend}")
    if not args.yes and input("Go on? [y/N] ").strip().lower() != "y":
        return 1
    answers = asyncio.run(_run(args.backend, args.model, cases))
    print(report(answers))
    return int(any(answer.is_wrong_approval and not answer.case.is_trick for answer in answers))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
