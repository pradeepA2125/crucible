"""What the screen operator did in the user's apps: one JSON line per acting step, kept with the
conversation's other artifacts."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from agentd.runtime.artifacts import chat_turn_artifacts_root
from agentd.screen.names import repeatable_name
from agentd.screen.prompts import KEYS
from agentd.screen.run import ActionRecord

logger = logging.getLogger(__name__)


def _loggable_target(record: ActionRecord) -> str:
    if record.action == "key":  # the model chose it, so it could be any text
        return record.target if record.target in KEYS else ""
    return repeatable_name(record.target, record.role) or ""


class ActionLog:
    """Best effort: a line that can't be written never ends a run."""

    def __init__(self, workspace_path: str | Path) -> None:
        self._workspace_path = workspace_path

    def append(self, thread_id: str, task_id: str, record: ActionRecord) -> None:
        line = {"at": datetime.now(UTC).isoformat(timespec="seconds"), **asdict(record),
                "target": _loggable_target(record)}
        del line["field_id"]  # names the window, so it can hold a person or a subject
        try:
            folder = chat_turn_artifacts_root(thread_id, "screen", self._workspace_path)
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / f"{task_id}.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except (OSError, ValueError) as exc:
            logger.warning("[screen] could not log an action of task %s: %s",
                           task_id, type(exc).__name__)
