from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentd.chat.models import (
    AgentRecord,
    CapturedFile,
    ChatMessage,
    ChatThread,
    Checkpoint,
    LastTurn,
    NoticeRecord,
    PendingGate,
    is_voice_message,
)
from agentd.providers.usage import Usage
from agentd.teams.store import TeamStore

# v2 columns (spec §3.1), added with the same ALTER-on-open pattern as chat_threads.
_AGENT_V2_COLUMNS: tuple[tuple[str, str], ...] = (
    ("history_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("definition_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("activation_count", "INTEGER NOT NULL DEFAULT 0"),
    ("last_seq", "INTEGER NOT NULL DEFAULT 0"),
    ("on_finish", "TEXT"),
    ("team_id", "TEXT"),
    ("dispatcher_id", "TEXT"),
    ("checkpoint_seq", "INTEGER NOT NULL DEFAULT -1"),
    ("report_delivered_at", "TEXT"),
    ("inherited_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("stop_reason", "TEXT"),
    ("activation_started_at", "TEXT"),
    ("activation_ended_at", "TEXT"),
    # Usage (spec §3.11), summed over every activation.
    ("requests", "INTEGER NOT NULL DEFAULT 0"),
    ("prompt_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("completion_tokens", "INTEGER NOT NULL DEFAULT 0"),
    ("limiter_wait_ms", "INTEGER NOT NULL DEFAULT 0"),
    ("cached_tokens", "INTEGER NOT NULL DEFAULT 0"),
)
_USAGE_COLUMNS: tuple[str, ...] = (
    "requests", "prompt_tokens", "completion_tokens", "limiter_wait_ms", "cached_tokens")
_JUDGE_USAGE_COLUMNS: tuple[str, ...] = (
    "judge_requests", "judge_prompt_tokens", "judge_completion_tokens", "judge_cached_tokens")


class ChatThreadStore:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._migrate()
        # Team tables (sub-agents v2 §7.4) share this connection.
        self.teams = TeamStore(self._conn)

    def _migrate(self) -> None:
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS chat_threads (
                thread_id TEXT PRIMARY KEY,
                workspace_path TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT 'New Chat',
                created_at TEXT NOT NULL,
                messages_json TEXT NOT NULL DEFAULT '[]',
                touched_files_json TEXT NOT NULL DEFAULT '[]'
            );
        """)
        # active_task_id was added after the table shipped; ALTER existing DBs.
        # IF NOT EXISTS on the table create above won't add a column to pre-existing rows.
        existing = {row["name"] for row in self._conn.execute("PRAGMA table_info(chat_threads)")}
        if "last_activity_at" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN last_activity_at TEXT")
        if "recap" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN recap TEXT NOT NULL DEFAULT ''")
        if "memory_state_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN memory_state_json TEXT")
        if "active_task_id" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN active_task_id TEXT")
        # Controller-turn gate (mode/edit), added after the table shipped.
        if "controller_gate_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN controller_gate_json TEXT")
        if "gate_receipts_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN gate_receipts_json TEXT")
        # Durable controller conversation history (seed_history substrate), added later.
        if "controller_history_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN controller_history_json TEXT")
        # Pinned retrieval seed (cache-prefix head), added later.
        if "controller_seed_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN controller_seed_json TEXT")
        # Request-scoped todo ledger (survives DECIDE->EDIT + clarify resume), added later.
        if "controller_todo_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN controller_todo_json TEXT")
        # Thread-scoped active skill (survives every turn boundary), added later.
        # The main agent's usage per thread (spec §3.11).
        for column in _USAGE_COLUMNS:
            if column not in existing:
                self._conn.execute(  # noqa: S608 — fixed list
                    f"ALTER TABLE chat_threads ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        # The Auto judge's usage per thread, kept apart from the main agent's.
        for column in _JUDGE_USAGE_COLUMNS:
            if column not in existing:
                self._conn.execute(  # noqa: S608 — fixed list
                    f"ALTER TABLE chat_threads ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
        if "controller_active_skill_json" not in existing:
            self._conn.execute(
                "ALTER TABLE chat_threads ADD COLUMN controller_active_skill_json TEXT")
        if "last_turn_json" not in existing:
            self._conn.execute("ALTER TABLE chat_threads ADD COLUMN last_turn_json TEXT")
        # Rewind checkpoints: one row per turn, holding the thread state from just
        # before it started. File bytes live on disk under .crucible/state/rewind/.
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_checkpoints (
                thread_id                     TEXT NOT NULL,
                seq                           INTEGER NOT NULL,
                anchor_message_id             TEXT NOT NULL,
                turn_id                       TEXT NOT NULL,
                created_at                    TEXT NOT NULL,
                files_json                    TEXT NOT NULL DEFAULT '[]',
                controller_history_json       TEXT,
                controller_seed_json          TEXT,
                controller_todo_json          TEXT,
                controller_active_skill_json  TEXT,
                memory_anchor_md              TEXT,
                recap                         TEXT NOT NULL DEFAULT '',
                memory_state_json             TEXT,
                PRIMARY KEY (thread_id, seq)
            );
        """)
        checkpoint_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(chat_checkpoints)")
        }
        if "recap" not in checkpoint_columns:
            self._conn.execute(
                "ALTER TABLE chat_checkpoints ADD COLUMN recap TEXT NOT NULL DEFAULT ''",
            )
        if "memory_state_json" not in checkpoint_columns:
            self._conn.execute("ALTER TABLE chat_checkpoints ADD COLUMN memory_state_json TEXT")
        # Sub-agents (spec §11.3): one row per dispatched agent, its transcript inline.
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_agents (
                agent_id            TEXT PRIMARY KEY,
                thread_id           TEXT NOT NULL,
                turn_id             TEXT NOT NULL,
                parent_agent_id     TEXT,
                depth               INTEGER NOT NULL,
                name                TEXT NOT NULL,
                label               TEXT NOT NULL,
                prompt              TEXT NOT NULL,
                status              TEXT NOT NULL,
                report              TEXT NOT NULL DEFAULT '',
                files_changed_json  TEXT NOT NULL DEFAULT '[]',
                stale_refusals      INTEGER NOT NULL DEFAULT 0,
                transcript_json     TEXT NOT NULL DEFAULT '[]',
                started_at          TEXT,
                ended_at            TEXT
            );
        """)
        agent_columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(chat_agents)")}
        added = [name for name, _ in _AGENT_V2_COLUMNS if name not in agent_columns]
        for name, decl in _AGENT_V2_COLUMNS:
            if name in added:
                self._conn.execute(f"ALTER TABLE chat_agents ADD COLUMN {name} {decl}")  # noqa: S608 — fixed list
        if "dispatcher_id" in added:
            self._backfill_v1_agents()
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS chat_agents_by_turn ON chat_agents(thread_id, turn_id)")
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_notices (
                notice_id               TEXT PRIMARY KEY,
                thread_id               TEXT NOT NULL,
                source_kind             TEXT NOT NULL,
                source_id               TEXT NOT NULL,
                kind                    TEXT NOT NULL,
                payload_json            TEXT NOT NULL,
                delivery                TEXT NOT NULL,
                created_at              TEXT NOT NULL,
                claimed_turn_id         TEXT,
                claimed_checkpoint_seq  INTEGER,
                delivered_at            TEXT
            );
        """)
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS agent_notices_by_thread ON agent_notices(thread_id)")
        # An agent's row as it stood before each resumed activation (spec §8.10): a rewind
        # past the activation's checkpoint restores it, so the agent forgets a follow-up the
        # user rewound away. Activation 1 needs none — rewinding past it deletes the agent.
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_activation_snapshots (
                agent_id        TEXT NOT NULL,
                activation      INTEGER NOT NULL,
                checkpoint_seq  INTEGER NOT NULL,
                state_json      TEXT NOT NULL,
                PRIMARY KEY (agent_id, activation)
            );
        """)
        self._conn.commit()

    def _backfill_v1_agents(self) -> None:
        """v1 rows predate dispatcher_id and checkpoint_seq (spec §3.1). A v1 main-dispatched
        row has parent_agent_id NULL; its rewind stamp is the latest checkpoint opened at or
        before it started (turn_id would miss rows from continuation turns, which open no
        checkpoint). A row stopped while still queued has no started_at and takes a
        sibling's value from the same turn; children inherit their parent's; anything left
        is -1 ("before every checkpoint")."""
        self._conn.execute(
            "UPDATE chat_agents SET dispatcher_id = COALESCE(parent_agent_id, 'main')")
        self._conn.execute(
            "UPDATE chat_agents SET checkpoint_seq = COALESCE(("
            " SELECT MAX(c.seq) FROM chat_checkpoints c"
            " WHERE c.thread_id = chat_agents.thread_id"
            " AND c.created_at <= chat_agents.started_at), -1) "
            "WHERE parent_agent_id IS NULL AND started_at IS NOT NULL")
        self._conn.execute(
            "UPDATE chat_agents SET checkpoint_seq = COALESCE(("
            " SELECT MAX(s.checkpoint_seq) FROM chat_agents s"
            " WHERE s.thread_id = chat_agents.thread_id AND s.turn_id = chat_agents.turn_id"
            " AND s.parent_agent_id IS NULL AND s.started_at IS NOT NULL), -1) "
            "WHERE parent_agent_id IS NULL AND started_at IS NULL")
        max_depth = self._conn.execute(
            "SELECT COALESCE(MAX(depth), 1) AS d FROM chat_agents").fetchone()["d"]
        for depth in range(2, int(max_depth) + 1):
            self._conn.execute(
                "UPDATE chat_agents SET checkpoint_seq = COALESCE(("
                " SELECT p.checkpoint_seq FROM chat_agents p"
                " WHERE p.agent_id = chat_agents.parent_agent_id), -1) "
                "WHERE depth = ?", (depth,))

    @staticmethod
    def _history_from_row(row: sqlite3.Row) -> list[dict] | None:
        raw = row["controller_history_json"]
        return json.loads(raw) if raw else None

    @staticmethod
    def _seed_from_row(row: sqlite3.Row) -> dict | None:
        raw = row["controller_seed_json"]
        return json.loads(raw) if raw else None

    @staticmethod
    def _todos_from_row(row: sqlite3.Row) -> list[dict] | None:
        raw = row["controller_todo_json"]
        return json.loads(raw) if raw else None

    @staticmethod
    def _active_skill_from_row(row: sqlite3.Row) -> dict | None:
        raw = row["controller_active_skill_json"]
        return json.loads(raw) if raw else None

    @staticmethod
    def _gates_from_row(row: sqlite3.Row) -> list[PendingGate]:
        """The column holds a JSON list of gates. A row written before multi-gate holds a
        single gate object: read it as a one-item list with the deterministic id
        "legacy-{kind}", so repeated reads (and a decision route) agree on its id."""
        raw = row["controller_gate_json"]
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            data.setdefault("gate_id", f"legacy-{data.get('kind', 'gate')}")
            return [PendingGate.model_validate(data)]
        return [PendingGate.model_validate(g) for g in data]

    def _write_gates(self, thread_id: str, gates: list[PendingGate]) -> None:
        raw = json.dumps([g.model_dump(mode="json") for g in gates]) if gates else None
        self._conn.execute(
            "UPDATE chat_threads SET controller_gate_json = ? WHERE thread_id = ?",
            (raw, thread_id),
        )
        self._conn.commit()

    def _read_gates(self, thread_id: str) -> list[PendingGate]:
        row = self._conn.execute(
            "SELECT controller_gate_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return self._gates_from_row(row) if row is not None else []

    def create_thread(self, workspace_path: str, title: str = "New Chat") -> ChatThread:
        if not workspace_path.strip():
            # A chat with no workspace makes project activity unknown, which locks the
            # project (trust and sending fail closed); see adopt_unscoped_threads.
            raise ValueError("A chat needs a workspace.")
        thread_id = f"chat-{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(UTC).isoformat()
        self._conn.execute(
            "INSERT INTO chat_threads (thread_id, workspace_path, title, created_at) "
            "VALUES (?, ?, ?, ?)",
            (thread_id, workspace_path, title, created_at),
        )
        self._conn.commit()
        return ChatThread(
            thread_id=thread_id,
            workspace_path=workspace_path,
            title=title,
            created_at=datetime.fromisoformat(created_at),
        )

    def activity_threads(self) -> list[dict[str, object]] | None:
        """Bounded metadata only; do not parse transcripts or mutate gate/session state."""
        orphan = self._conn.execute(
            "SELECT 1 FROM chat_agents a LEFT JOIN chat_threads t ON t.thread_id=a.thread_id "
            "WHERE t.thread_id IS NULL AND a.status NOT IN "
            "('completed','awaiting_peer','partial','failed','failed_transient','stopped') LIMIT 1",
        ).fetchone()
        if orphan is not None:
            raise ValueError("Unbound live agent activity")
        rows = self._conn.execute(
            "SELECT t.thread_id, t.workspace_path, "
            "(SELECT COUNT(*) FROM chat_agents a WHERE a.thread_id=t.thread_id "
            "AND a.status IN ('queued','running','waiting')) AS agents_running, "
            "(SELECT COUNT(*) FROM chat_agents a WHERE a.thread_id=t.thread_id "
            "AND a.status NOT IN ('queued','running','waiting','completed','awaiting_peer',"
            "'partial','failed','failed_transient','stopped')) AS agents_unknown "
            "FROM chat_threads t ORDER BY t.thread_id LIMIT 1001",
        ).fetchall()
        return [dict(row) for row in rows] if len(rows) <= 1000 else None

    def lifecycle_metadata(self) -> tuple[list[dict], list[dict], list[dict]]:
        """Bounded metadata only, without loading any conversation or model history."""
        threads = self._conn.execute(
            "SELECT thread_id, workspace_path, substr(title,1,200) AS title, "
            "CASE WHEN length(controller_gate_json)>65536 THEN 'invalid' "
            "ELSE controller_gate_json END AS controller_gate_json "
            "FROM chat_threads ORDER BY thread_id LIMIT 1001"
        ).fetchall()
        agents = self._conn.execute(
            "SELECT agent_id, thread_id, substr(label,1,200) AS label, status FROM chat_agents "
            "WHERE status NOT IN ('completed','awaiting_peer','partial','failed','failed_transient','stopped') "
            "ORDER BY agent_id LIMIT 1025"
        ).fetchall()
        teams = self._conn.execute(
            "SELECT team_id,thread_id,substr(name,1,200) AS name,phase,pending_lead_request_seq "
            "FROM teams WHERE phase NOT IN ('DONE','DISBANDED','FAILED') "
            "OR pending_lead_request_seq IS NOT NULL ORDER BY team_id LIMIT 1025"
        ).fetchall()
        return ([dict(row) for row in threads], [dict(row) for row in agents], [dict(row) for row in teams])

    def list_threads(self, workspace_path: str, *, light: bool = False) -> list[ChatThread]:
        """`light` leaves out what only a running turn needs (model history, retrieval seed,
        todos, active skill, memory state): a status list reads every chat of a project."""
        rows = self._conn.execute(
            "SELECT * FROM chat_threads WHERE workspace_path = ? ORDER BY created_at DESC",
            (workspace_path,),
        ).fetchall()
        return [
            ChatThread(
                thread_id=row["thread_id"],
                workspace_path=row["workspace_path"],
                title=row["title"],
                recap=row["recap"] or "",
                last_activity_at=(datetime.fromisoformat(row["last_activity_at"])
                                  if row["last_activity_at"] else None),
                memory_state={} if light else json.loads(row["memory_state_json"] or "{}"),
                created_at=datetime.fromisoformat(row["created_at"]),
                messages=[ChatMessage.model_validate(m) for m in json.loads(row["messages_json"])],
                touched_files=json.loads(row["touched_files_json"]),
                active_task_id=row["active_task_id"],
                pending_controller_gates=self._gates_from_row(row),
                controller_conversation_history=None if light else self._history_from_row(row),
                controller_retrieval_seed=None if light else self._seed_from_row(row),
                controller_todos=None if light else self._todos_from_row(row),
                controller_active_skill=None if light else self._active_skill_from_row(row),
                last_turn=self._last_turn_from_row(row),
            )
            for row in rows
        ]

    def get_thread(self, thread_id: str) -> ChatThread | None:
        row = self._conn.execute(
            "SELECT * FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return None
        return ChatThread(
            thread_id=row["thread_id"],
            workspace_path=row["workspace_path"],
            title=row["title"],
            recap=row["recap"] or "",
            last_activity_at=(datetime.fromisoformat(row["last_activity_at"])
                              if row["last_activity_at"] else None),
            memory_state=json.loads(row["memory_state_json"] or "{}"),
            created_at=datetime.fromisoformat(row["created_at"]),
            messages=[ChatMessage.model_validate(m) for m in json.loads(row["messages_json"])],
            touched_files=json.loads(row["touched_files_json"]),
            active_task_id=row["active_task_id"],
            pending_controller_gates=self._gates_from_row(row),
            controller_conversation_history=self._history_from_row(row),
            controller_retrieval_seed=self._seed_from_row(row),
            controller_todos=self._todos_from_row(row),
            controller_active_skill=self._active_skill_from_row(row),
            last_turn=self._last_turn_from_row(row),
        )

    @staticmethod
    def _last_turn_from_row(row: sqlite3.Row) -> LastTurn | None:
        raw = row["last_turn_json"]
        if not raw:
            return None
        try:
            return LastTurn.model_validate_json(raw)
        except ValueError:
            return None  # a damaged record is no record; the chat still lists

    def set_last_turn(self, thread_id: str, last_turn: LastTurn) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET last_turn_json = ? WHERE thread_id = ?",
            (last_turn.model_dump_json(), thread_id))
        self._conn.commit()

    def clear_last_turn(self, thread_id: str) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET last_turn_json = NULL WHERE thread_id = ?", (thread_id,))
        self._conn.commit()

    def adopt_unscoped_threads(self, workspace: str) -> int:
        """Startup only: give chats stored with an empty workspace (older builds created
        them) to this project, so its activity is known again. Only when this database is
        the project's own: a shared one may hold other projects' chats. Returns how many."""
        root = Path(workspace).resolve()
        if not self._db_path.resolve().is_relative_to(root / ".crucible"):
            return 0
        cursor = self._conn.execute(
            "UPDATE chat_threads SET workspace_path=? WHERE trim(workspace_path)=''",
            (str(root),))
        self._conn.commit()
        return cursor.rowcount

    def fail_running_turns(self, ended_at: datetime) -> int:
        """Startup only: no turn survives a restart, so one still marked running died with
        the last process. Returns how many were corrected."""
        rows = self._conn.execute(
            "SELECT thread_id, last_turn_json FROM chat_threads "
            "WHERE last_turn_json LIKE '%running%'").fetchall()
        fixed = 0
        for row in rows:
            last = self._last_turn_from_row(row)
            if last is None or last.outcome != "running":
                continue
            self.set_last_turn(row["thread_id"], LastTurn(
                outcome="failed", started_at=last.started_at, ended_at=ended_at))
            fixed += 1
        return fixed

    def set_controller_seed(self, thread_id: str, seed: dict | None) -> None:
        """Pin the thread's retrieval seed (frozen cache-prefix head). Written once on
        first compute; replayed verbatim thereafter so the KV prefix survives restart."""
        raw = json.dumps(seed) if seed else None
        self._conn.execute(
            "UPDATE chat_threads SET controller_seed_json = ? WHERE thread_id = ?",
            (raw, thread_id),
        )
        self._conn.commit()

    def set_recap(self, thread_id: str, recap: str) -> None:
        from agentd.memory.recap import validate_recap

        self._conn.execute(
            "UPDATE chat_threads SET recap=? WHERE thread_id=?", (validate_recap(recap), thread_id),
        )
        self._conn.commit()

    def get_memory_state(self, thread_id: str) -> dict:
        row = self._conn.execute(
            "SELECT memory_state_json FROM chat_threads WHERE thread_id=?", (thread_id,),
        ).fetchone()
        return json.loads(row[0] or "{}") if row else {}

    def set_memory_state(self, thread_id: str, state: dict) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET memory_state_json=? WHERE thread_id=?",
            (json.dumps(state), thread_id),
        )
        self._conn.commit()

    def set_controller_history(
        self, thread_id: str, history: list[dict] | None
    ) -> None:
        """Persist the controller loop's verbatim turn history. Mirrors
        set_controller_seed: an in-place durable update the next turn rehydrates
        seed_history from (parity with TaskRecord.planning_conversation_history)."""
        raw = json.dumps(history) if history else None
        self._conn.execute(
            "UPDATE chat_threads SET controller_history_json = ?, last_activity_at = ? "
            "WHERE thread_id = ?",
            (raw, datetime.now(UTC).isoformat(), thread_id),
        )
        self._conn.commit()

    # Gate list mutations (spec §4.5). Each is a synchronous read-modify-write with no
    # await, so it is race-safe in single-process asyncio: two concurrent raise/resolve
    # sites can never interleave inside one of these.
    def add_controller_gate(self, thread_id: str, gate: PendingGate) -> PendingGate:
        """Append a gate; assigns a uuid when gate_id is "" (not yet stored). Returns
        the stored gate (with its id)."""
        stored = gate if gate.gate_id else gate.model_copy(update={"gate_id": uuid.uuid4().hex})
        self._write_gates(thread_id, [*self._read_gates(thread_id), stored])
        return stored

    def remove_controller_gate(self, thread_id: str, gate_id: str) -> bool:
        """Remove one gate by id. False when no such gate is pending."""
        gates = self._read_gates(thread_id)
        kept = [g for g in gates if g.gate_id != gate_id]
        if len(kept) == len(gates):
            return False
        self._write_gates(thread_id, kept)
        return True

    def gate_receipt(self, thread_id: str, request_id: str) -> dict[str, object] | None:
        """SELECT only. Absence (including eviction) is not proof of rejection."""
        row = self._conn.execute(
            "SELECT gate_receipts_json FROM chat_threads WHERE thread_id = ?", (thread_id,),
        ).fetchone()
        records = json.loads(row["gate_receipts_json"] or "[]") if row is not None else []
        return next((r for r in records if r["request_id"] == request_id), None)

    def claim_controller_gate(
        self, thread_id: str, gate: PendingGate, identity: dict[str, object],
    ) -> tuple[dict[str, object], bool]:
        """CAS the exact observed gate bytes and bounded receipts in one SQL write.

        The WHERE comparison detects replacement by another SQLite connection. It
        does not claim to serialize unrelated project work or legacy gate writers.
        """
        from agentd.chat.gate_claims import GateClaimError, matches

        row = self._conn.execute(
            "SELECT controller_gate_json, gate_receipts_json FROM chat_threads WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        if row is None:
            raise GateClaimError("thread_missing")
        records = json.loads(row["gate_receipts_json"] or "[]")
        prior = next((r for r in records if r["request_id"] == identity["request_id"]), None)
        if prior is not None:
            if matches(prior, identity):
                return prior, False
            raise GateClaimError("request_conflict")
        gates = self._gates_from_row(row)
        if sum(g.gate_id == gate.gate_id for g in gates) != 1 or not any(
            g.model_dump() == gate.model_dump() for g in gates
        ):
            raise GateClaimError("gate_changed")
        kept = [g.model_dump(mode="json") for g in gates if g.gate_id != gate.gate_id]
        receipt = {**identity, "status": "accepted"}
        # Private column is absent from ChatThread and normal thread/list JSON.
        with self._conn:
            changed = self._conn.execute(
                "UPDATE chat_threads SET controller_gate_json = ?, gate_receipts_json = ? "
                "WHERE thread_id = ? AND controller_gate_json IS ? AND gate_receipts_json IS ?",
                (json.dumps(kept) if kept else None, json.dumps([*records, receipt][-64:]),
                 thread_id, row["controller_gate_json"], row["gate_receipts_json"]),
            ).rowcount
            if changed != 1:
                raise GateClaimError("gate_changed")
        return receipt, True

    def mark_gate_launch_failed(self, thread_id: str, request_id: str) -> None:
        # Lock this receipt update before reading, so a concurrent receipt append
        # cannot silently defeat launch-failure accounting. No project-work lock.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT gate_receipts_json FROM chat_threads WHERE thread_id = ?", (thread_id,),
            ).fetchone()
            if row is None:
                return
            records = json.loads(row["gate_receipts_json"] or "[]")
            for record in records:
                if record["request_id"] == request_id:
                    record["status"] = "launch_failed"
            self._conn.execute(
                "UPDATE chat_threads SET gate_receipts_json = ? WHERE thread_id = ?",
                (json.dumps(records), thread_id),
            )

    def clear_controller_gates(self, thread_id: str, *, agent_id: str | None = None) -> None:
        """Clear every gate, or only the gates one sub-agent raised."""
        if agent_id is None:
            self._write_gates(thread_id, [])
            return
        kept = [g for g in self._read_gates(thread_id)
                if g.agent is None or g.agent.id != agent_id]
        self._write_gates(thread_id, kept)


    def clear_main_gates(self, thread_id: str) -> None:
        """A new user turn supersedes only the main agent's cards; a sub-agent's or a
        team's gate belongs to work that keeps running (spec §3.8)."""
        self._write_gates(thread_id, [g for g in self._read_gates(thread_id) if not g.is_main()])

    def remove_team_gates(self, thread_id: str, team_id: str) -> None:
        """An ended team's cards can never be answered (spec v2 §8.9)."""
        self._write_gates(thread_id, [g for g in self._read_gates(thread_id)
                                      if g.team is None or g.team.id != team_id])

    def set_controller_todos(self, thread_id: str, raw: str | None) -> None:
        """Persist (raw = TodoLedger.to_json()) or clear (raw = None) the request's todo
        ledger. Mirrors set_controller_history: an in-place durable update the next loop
        run (mode-gate / clarify resume) rehydrates via TodoLedger.from_json."""
        self._conn.execute(
            "UPDATE chat_threads SET controller_todo_json = ? WHERE thread_id = ?",
            (raw, thread_id),
        )
        self._conn.commit()

    def set_controller_active_skill(self, thread_id: str, raw: str | None) -> None:
        """Persist (raw = json.dumps({"name","body"})) or clear (raw = None) the thread's
        single active skill. Deliberately survives every turn boundary including "answer"
        outcomes (unlike set_controller_todos) — a skill's mid-flow step can itself be an
        answer awaiting open-ended reply, so clearing on outcome kind would drop it right
        when the next turn needs it. Eviction happens naturally when read_skill next
        activates a DIFFERENT skill (SkillToolSource replaces, never accumulates)."""
        self._conn.execute(
            "UPDATE chat_threads SET controller_active_skill_json = ? WHERE thread_id = ?",
            (raw, thread_id),
        )
        self._conn.commit()

    def get_controller_active_skill(self, thread_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT controller_active_skill_json FROM chat_threads WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        return row["controller_active_skill_json"] if row else None

    def get_controller_todos(self, thread_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT controller_todo_json FROM chat_threads WHERE thread_id = ?",
            (thread_id,),
        ).fetchone()
        return row["controller_todo_json"] if row else None

    def set_active_task(self, thread_id: str, task_id: str) -> None:
        """Point the thread at its current task. Resume churns the id (parent→child);
        this is the durable link the UI follows so gate/plan views survive that churn."""
        self._conn.execute(
            "UPDATE chat_threads SET active_task_id = ? WHERE thread_id = ?",
            (task_id, thread_id),
        )
        self._conn.commit()

    def append_message(self, thread_id: str, message: ChatMessage) -> str | None:
        """Append a message, stamping it with a rewind anchor id. Returns that id."""
        if message.id is None:
            message = message.model_copy(update={"id": uuid.uuid4().hex})
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        messages = json.loads(row["messages_json"])
        messages.append(message.model_dump(mode="json"))
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ?, last_activity_at = ? WHERE thread_id = ?",
            (json.dumps(messages), datetime.now(UTC).isoformat(), thread_id),
        )
        self._conn.commit()
        return message.id

    def upsert_inflight_pills(
        self,
        thread_id: str,
        turn_id: str,
        tool_events: list[dict],
        thinking_log: list[str] | None = None,
    ) -> None:
        """Append-or-update the in-flight turn's pills-only agent message (finding 5).

        Mid-turn the controller has no durable pill record — only live SSE + the bounded
        replay buffer, both lost on a thread switch / panel reopen before the turn
        completes. This writes a durable pills-only message tagged with
        ``metadata.inflight_turn_id`` and updates it in place on each tool result, so
        getChatThread reconstructs the partial pills. ``_finish`` later finalizes the
        SAME message (matched by turn id), so there is no duplicate."""
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return
        messages: list[dict] = json.loads(row["messages_json"])
        metadata: dict = {"inflight_turn_id": turn_id, "tool_events": tool_events}
        if thinking_log:
            metadata["thinking_log"] = thinking_log
        existing = next(
            (m for m in messages
             if (m.get("metadata") or {}).get("inflight_turn_id") == turn_id),
            None,
        )
        if existing is not None:
            existing["metadata"] = metadata
        else:
            messages.append(
                ChatMessage(role="agent", content="", metadata=metadata).model_dump(mode="json")
            )
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
            (json.dumps(messages), thread_id),
        )
        self._conn.commit()

    def finalize_inflight_pills(
        self,
        thread_id: str,
        turn_id: str,
        content: str,
        tool_events: list[dict],
        thinking_log: list[str] | None = None,
        *,
        system_notice: bool = False,
    ) -> bool:
        """Finalize the in-flight pills message at turn end: set the final content +
        pills and DROP the ``inflight_turn_id`` marker so it becomes a normal message.
        Returns True if an in-flight message existed (so the caller skips appending a
        duplicate). False when the turn produced no tool calls (no in-flight message)."""
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return False
        messages: list[dict] = json.loads(row["messages_json"])
        existing = next(
            (m for m in messages
             if (m.get("metadata") or {}).get("inflight_turn_id") == turn_id),
            None,
        )
        if existing is None:
            return False
        metadata: dict = {}
        if system_notice:
            metadata["system_notice"] = True
        if tool_events:
            metadata["tool_events"] = tool_events
        if thinking_log:
            metadata["thinking_log"] = thinking_log
        existing["content"] = content
        existing["metadata"] = metadata
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
            (json.dumps(messages), thread_id),
        )
        self._conn.commit()
        return True

    def seal_inflight_pills(self, thread_id: str, turn_id: str) -> None:
        """Freeze THIS turn's in-flight pills message in place (finding 1) — drop its
        ``inflight_turn_id`` marker WITHOUT touching content or metadata, a no-op if
        none exists yet.

        Called when a non-terminal `progress` note is persisted, BEFORE the note's own
        ``append_message``. Without this, ``finalize_inflight_pills`` at turn end updates
        the SAME message object created at the FIRST tool result (before the note was
        appended), so the final answer lands ahead of the note in transcript order
        despite happening after it live. Sealing here means the message stays exactly
        where it is (pills accumulated up to the note, in order), and the NEXT tool
        result's ``upsert_inflight_pills`` — finding no message with this turn_id any
        more — appends a FRESH in-flight message positioned after the note, mirroring
        the live webview's ``sealStreaming`` split around each note."""
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return
        messages: list[dict] = json.loads(row["messages_json"])
        existing = next(
            (m for m in messages
             if (m.get("metadata") or {}).get("inflight_turn_id") == turn_id),
            None,
        )
        if existing is None:
            return
        metadata = dict(existing.get("metadata") or {})
        metadata.pop("inflight_turn_id", None)
        existing["metadata"] = metadata
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
            (json.dumps(messages), thread_id),
        )
        self._conn.commit()

    def clear_inflight_markers(self, thread_id: str) -> None:
        """Drop the ``inflight_turn_id`` marker from any lingering in-flight pills message
        (a prior turn that was stopped/restart-orphaned before finalize). The pills STAY
        (finding 5 — partial pills survive), only the marker is removed — so the next
        turn's switch-back dedup is scoped to ITS own message and a stale message's
        per-turn pill ids can't false-match. Called at turn start."""
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return
        messages: list[dict] = json.loads(row["messages_json"])
        changed = False
        for m in messages:
            md = m.get("metadata") or {}
            if md.get("inflight_turn_id") is not None:
                md.pop("inflight_turn_id", None)
                for event in md.get("tool_events", []):
                    if not event.get("done", False):
                        event.update(done=True, isError=True, status="interrupted",
                                     output="Not completed: prior execution was interrupted.")
                m["metadata"] = md
                changed = True
        if changed:
            self._conn.execute(
                "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
                (json.dumps(messages), thread_id),
            )
            self._conn.commit()

    def append_plan_card(self, thread_id: str, task_id: str, plan_markdown: str) -> bool:
        """Append a plan version to a task's transcript, building a version history.

        Each feedback round produces a new plan; appending (rather than replacing)
        preserves the evolution — old plan, then ``↻ feedback`` breadcrumb, then the
        new plan. To honour "no duplicate", a write identical to the task's CURRENT
        latest plan_card is skipped (collapses the double-writer / re-presentation).
        Returns True only when a card was actually appended — lets the caller
        broadcast the live append exactly once per version.
        """
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return False
        messages: list[dict] = json.loads(row["messages_json"])
        latest = None
        for msg in messages:
            if msg.get("type") == "plan_card" and msg.get("task_id") == task_id:
                latest = msg
        if latest is not None and latest.get("content") == plan_markdown:
            return False  # identical to the current latest version — no duplicate
        messages.append(
            ChatMessage(
                role="agent", content=plan_markdown, type="plan_card", task_id=task_id,
                metadata={"taskId": task_id, "plan_markdown": plan_markdown},
            ).model_dump(mode="json")
        )
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
            (json.dumps(messages), thread_id),
        )
        self._conn.commit()
        return True

    def update_title(self, thread_id: str, title: str) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET title = ? WHERE thread_id = ?", (title, thread_id)
        )
        self._conn.commit()

    def resolve_diff_card(self, inline_task_id: str, resolution: str) -> None:
        """Mark a diff_card message as resolved (applied/discarded) across all threads."""
        rows = self._conn.execute(
            "SELECT thread_id, messages_json FROM chat_threads"
        ).fetchall()
        for row in rows:
            messages: list[dict] = json.loads(row["messages_json"])
            changed = False
            for msg in messages:
                if msg.get("type") == "diff_card" and msg.get("task_id") == inline_task_id:
                    msg.setdefault("metadata", {})["resolved"] = resolution
                    changed = True
            if changed:
                self._conn.execute(
                    "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
                    (json.dumps(messages), row["thread_id"]),
                )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Rewind checkpoints
    # ------------------------------------------------------------------
    def truncate_messages_at(self, thread_id: str, anchor_message_id: str) -> tuple[int, str]:
        """Drop the anchor message and everything after it.

        Returns (removed_count, anchor_text). The anchor's own text is returned so the
        composer can prefill it — that is the persisted display content, NOT the
        @-mention-expanded turn_message (turn-scoped, deliberately never stored).
        """
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return 0, ""
        messages: list[dict[str, object]] = json.loads(row["messages_json"])
        index = next(
            (i for i, m in enumerate(messages) if m.get("id") == anchor_message_id), None)
        if index is None:
            return 0, ""
        removed = messages[index:]
        kept = messages[:index]
        self._conn.execute(
            "UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
            (json.dumps(kept), thread_id),
        )
        self._conn.commit()
        return len(removed), str(removed[0].get("content") or "")

    def restore_controller_state(
        self, thread_id: str, *, history_json: str | None, seed_json: str | None,
        todo_json: str | None, active_skill_json: str | None,
        recap: str = "",
        memory_state_json: str | None = None,
    ) -> None:
        """Overwrite the four controller blobs with a checkpoint's verbatim copies and
        clear any pending gate (a gate from a turn that no longer exists is
        unresolvable — its in-memory waiter is gone with the turn)."""
        self._conn.execute(
            "UPDATE chat_threads SET controller_history_json = ?, controller_seed_json = ?, "
            "controller_todo_json = ?, controller_active_skill_json = ?, "
            "controller_gate_json = NULL, recap = ?, memory_state_json = ?, last_activity_at = ? "
            "WHERE thread_id = ?",
            (history_json, seed_json, todo_json, active_skill_json, recap, memory_state_json,
             datetime.now(UTC).isoformat(), thread_id),
        )
        self._conn.commit()

    @staticmethod
    def _checkpoint_from_row(row: sqlite3.Row) -> Checkpoint:
        return Checkpoint(
            thread_id=row["thread_id"], seq=row["seq"],
            anchor_message_id=row["anchor_message_id"], turn_id=row["turn_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            files=[CapturedFile.model_validate(f) for f in json.loads(row["files_json"])],
            controller_history_json=row["controller_history_json"],
            controller_seed_json=row["controller_seed_json"],
            controller_todo_json=row["controller_todo_json"],
            controller_active_skill_json=row["controller_active_skill_json"],
            memory_anchor_md=row["memory_anchor_md"],
            recap=row["recap"] or "",
            memory_state_json=row["memory_state_json"],
        )

    def next_checkpoint_seq(self, thread_id: str) -> int:
        row = self._conn.execute(
            "SELECT MAX(seq) AS m FROM chat_checkpoints WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        return 0 if row["m"] is None else row["m"] + 1

    def turn_message_id(self, thread_id: str, turn_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT anchor_message_id FROM chat_checkpoints WHERE thread_id=? AND turn_id=? "
            "ORDER BY seq DESC LIMIT 1", (thread_id, turn_id),
        ).fetchone()
        return str(row[0]) if row else None

    def insert_checkpoint(self, cp: Checkpoint) -> None:
        self._conn.execute(
            "INSERT INTO chat_checkpoints (thread_id, seq, anchor_message_id, turn_id, "
            "created_at, files_json, controller_history_json, controller_seed_json, "
            "controller_todo_json, controller_active_skill_json, memory_anchor_md, recap, "
            "memory_state_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cp.thread_id, cp.seq, cp.anchor_message_id, cp.turn_id,
             cp.created_at.isoformat(),
             json.dumps([f.model_dump(mode="json") for f in cp.files]),
             cp.controller_history_json, cp.controller_seed_json, cp.controller_todo_json,
             cp.controller_active_skill_json, cp.memory_anchor_md, cp.recap, cp.memory_state_json),
        )
        self._conn.commit()

    def list_checkpoints(self, thread_id: str) -> list[Checkpoint]:
        rows = self._conn.execute(
            "SELECT * FROM chat_checkpoints WHERE thread_id = ? ORDER BY seq", (thread_id,)
        ).fetchall()
        return [self._checkpoint_from_row(r) for r in rows]

    def get_checkpoint_by_anchor(
        self, thread_id: str, anchor_message_id: str
    ) -> Checkpoint | None:
        row = self._conn.execute(
            "SELECT * FROM chat_checkpoints WHERE thread_id = ? AND anchor_message_id = ?",
            (thread_id, anchor_message_id),
        ).fetchone()
        return self._checkpoint_from_row(row) if row else None

    def set_checkpoint_files(
        self, thread_id: str, seq: int, files: list[CapturedFile]
    ) -> None:
        self._conn.execute(
            "UPDATE chat_checkpoints SET files_json = ? WHERE thread_id = ? AND seq = ?",
            (json.dumps([f.model_dump(mode="json") for f in files]), thread_id, seq),
        )
        self._conn.commit()

    def delete_checkpoints_from(self, thread_id: str, seq: int) -> None:
        self._conn.execute(
            "DELETE FROM chat_checkpoints WHERE thread_id = ? AND seq >= ?", (thread_id, seq)
        )
        self._conn.commit()

    def delete_checkpoints_before(self, thread_id: str, seq: int) -> None:
        self._conn.execute(
            "DELETE FROM chat_checkpoints WHERE thread_id = ? AND seq < ?", (thread_id, seq)
        )
        self._conn.commit()

    def add_touched_file(self, thread_id: str, file_path: str) -> None:
        row = self._conn.execute(
            "SELECT touched_files_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        files: list[str] = json.loads(row["touched_files_json"])
        if file_path not in files:
            files.append(file_path)
        self._conn.execute(
            "UPDATE chat_threads SET touched_files_json = ? WHERE thread_id = ?",
            (json.dumps(files), thread_id),
        )
        self._conn.commit()

    # ── Sub-agents (spec §11.3) ─────────────────────────────────────────────
    _AGENT_UPDATABLE = {
        "status": "status", "report": "report", "files_changed": "files_changed_json",
        "stale_refusals": "stale_refusals", "started_at": "started_at",
        "ended_at": "ended_at", "activation_count": "activation_count",
        "last_seq": "last_seq", "stop_reason": "stop_reason",
        "activation_started_at": "activation_started_at",
        "activation_ended_at": "activation_ended_at",
        "report_delivered_at": "report_delivered_at", "on_finish": "on_finish",
    }

    def insert_agent(self, record: AgentRecord) -> None:
        self._conn.execute(
            "INSERT INTO chat_agents (agent_id, thread_id, turn_id, parent_agent_id, depth, "
            "name, label, prompt, status, report, files_changed_json, stale_refusals, "
            "transcript_json, started_at, ended_at, history_json, definition_json, "
            "activation_count, last_seq, on_finish, team_id, dispatcher_id, checkpoint_seq, "
            "inherited_json, stop_reason) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record.agent_id, record.thread_id, record.turn_id, record.parent_agent_id,
             record.depth, record.name, record.label, record.prompt, record.status,
             record.report, json.dumps(record.files_changed), record.stale_refusals,
             json.dumps([m.model_dump(mode="json") for m in record.transcript]),
             record.started_at.isoformat() if record.started_at else None,
             record.ended_at.isoformat() if record.ended_at else None,
             json.dumps(record.history), json.dumps(record.definition),
             record.activation_count, record.last_seq, record.on_finish, record.team_id,
             record.dispatcher_id, record.checkpoint_seq, json.dumps(record.inherited),
             record.stop_reason))
        self._conn.commit()

    def update_agent(
        self, agent_id: str, *, status: str | None = None, report: str | None = None,
        files_changed: list[str] | None = None, stale_refusals: int | None = None,
        started_at: datetime | None = None, ended_at: datetime | None = None,
        activation_count: int | None = None, last_seq: int | None = None,
        stop_reason: str | None = None, activation_started_at: datetime | None = None,
        activation_ended_at: datetime | None = None,
        report_delivered_at: datetime | None = None, on_finish: str | None = None,
    ) -> None:
        """Change only the given fields. Column names come from a fixed map, values are
        always bound parameters."""
        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        given: dict[str, object] = {
            "status": status, "report": report,
            "files_changed": json.dumps(files_changed) if files_changed is not None else None,
            "stale_refusals": stale_refusals,
            "started_at": iso(started_at), "ended_at": iso(ended_at),
            "activation_count": activation_count, "last_seq": last_seq,
            "stop_reason": stop_reason,
            "activation_started_at": iso(activation_started_at),
            "activation_ended_at": iso(activation_ended_at),
            "report_delivered_at": iso(report_delivered_at), "on_finish": on_finish,
        }
        pairs = [(self._AGENT_UPDATABLE[k], v) for k, v in given.items() if v is not None]
        if not pairs:
            return
        assignments = ", ".join(f"{column} = ?" for column, _ in pairs)
        self._conn.execute(
            f"UPDATE chat_agents SET {assignments} WHERE agent_id = ?",  # noqa: S608 — fixed map
            (*[v for _, v in pairs], agent_id))
        self._conn.commit()

    def agents_dispatched_by(self, thread_id: str, dispatcher_id: str) -> list[AgentRecord]:
        rows = self._conn.execute(
            "SELECT * FROM chat_agents WHERE thread_id = ? AND dispatcher_id = ? ORDER BY rowid",
            (thread_id, dispatcher_id)).fetchall()
        return [self._agent_from_row(r) for r in rows]

    def live_agent_ids(self, thread_id: str) -> list[str]:
        """Queued, running or parked at a gate — top-level first, so a stop-all reaches the
        dispatchers (whose stop cascades) before their children."""
        rows = self._conn.execute(
            "SELECT agent_id FROM chat_agents WHERE thread_id = ? "
            "AND status IN ('queued', 'running', 'waiting') ORDER BY depth, rowid",
            (thread_id,)).fetchall()
        return [r["agent_id"] for r in rows]

    @staticmethod
    def _notice_from_row(row: sqlite3.Row) -> NoticeRecord:
        return NoticeRecord(
            notice_id=row["notice_id"], thread_id=row["thread_id"],
            source_kind=row["source_kind"], source_id=row["source_id"], kind=row["kind"],
            payload=json.loads(row["payload_json"]), delivery=row["delivery"],
            created_at=datetime.fromisoformat(row["created_at"]),
            claimed_turn_id=row["claimed_turn_id"],
            claimed_checkpoint_seq=row["claimed_checkpoint_seq"],
            delivered_at=(datetime.fromisoformat(row["delivered_at"])
                          if row["delivered_at"] else None))

    def insert_notice(self, record: NoticeRecord) -> bool:
        inserted = self._conn.execute(
            "INSERT OR IGNORE INTO agent_notices "
            "(notice_id, thread_id, source_kind, source_id, kind, "
            "payload_json, delivery, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (record.notice_id, record.thread_id, record.source_kind, record.source_id,
             record.kind, json.dumps(record.payload), record.delivery,
             record.created_at.isoformat()))
        self._conn.commit()
        return inserted.rowcount > 0

    def unclaimed_notices(self, thread_id: str) -> list[NoticeRecord]:
        rows = self._conn.execute(
            "SELECT * FROM agent_notices WHERE thread_id = ? AND claimed_turn_id IS NULL "
            "ORDER BY created_at, rowid", (thread_id,)).fetchall()
        return [self._notice_from_row(r) for r in rows]

    def claim_notices(self, notice_ids: list[str], turn_id: str, checkpoint_seq: int) -> None:
        self._conn.executemany(
            "UPDATE agent_notices SET claimed_turn_id = ?, claimed_checkpoint_seq = ? "
            "WHERE notice_id = ? AND claimed_turn_id IS NULL",
            [(turn_id, checkpoint_seq, nid) for nid in notice_ids])
        self._conn.commit()

    def deliver_claimed_notices(self, thread_id: str, turn_id: str) -> list[NoticeRecord]:
        rows = self._conn.execute(
            "SELECT * FROM agent_notices WHERE thread_id = ? AND claimed_turn_id = ? "
            "AND delivered_at IS NULL", (thread_id, turn_id)).fetchall()
        now = datetime.now(UTC).isoformat()
        self._conn.execute(
            "UPDATE agent_notices SET delivered_at = ? WHERE thread_id = ? "
            "AND claimed_turn_id = ? AND delivered_at IS NULL", (now, thread_id, turn_id))
        self._conn.executemany(
            "UPDATE chat_agents SET report_delivered_at = ? WHERE agent_id = ?",
            [(now, r["source_id"]) for r in rows if r["source_kind"] == "agent"])
        self._conn.commit()
        return [self._notice_from_row(r) for r in rows]

    def release_claimed_notices(self, thread_id: str, turn_id: str) -> int:
        cur = self._conn.execute(
            "UPDATE agent_notices SET claimed_turn_id = NULL, claimed_checkpoint_seq = NULL "
            "WHERE thread_id = ? AND claimed_turn_id = ? AND delivered_at IS NULL",
            (thread_id, turn_id))
        self._conn.commit()
        return cur.rowcount

    def release_all_unpersisted_notices(self) -> int:
        """Startup (spec §5.2): a claim whose turn never persisted is retried."""
        cur = self._conn.execute(
            "UPDATE agent_notices SET claimed_turn_id = NULL, claimed_checkpoint_seq = NULL "
            "WHERE claimed_turn_id IS NOT NULL AND delivered_at IS NULL")
        self._conn.commit()
        return cur.rowcount

    def claimed_agent_sources(self, thread_id: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT source_id FROM agent_notices WHERE thread_id = ? "
            "AND source_kind = 'agent' AND claimed_turn_id IS NOT NULL",
            (thread_id,)).fetchall()
        return {r["source_id"] for r in rows}

    def _rewrite_messages(
        self, thread_id: str, edit: Callable[[list[dict[str, Any]]], bool],
    ) -> bool:
        row = self._conn.execute(
            "SELECT messages_json FROM chat_threads WHERE thread_id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            return False
        messages: list[dict[str, Any]] = json.loads(row["messages_json"])
        if not edit(messages):
            return False
        self._conn.execute("UPDATE chat_threads SET messages_json = ? WHERE thread_id = ?",
                           (json.dumps(messages), thread_id))
        self._conn.commit()
        return True

    def set_message_metadata(
        self, thread_id: str, message_id: str, updates: dict[str, Any],
    ) -> bool:
        def edit(messages: list[dict[str, Any]]) -> bool:
            for message in messages:
                if message.get("id") == message_id:
                    message.setdefault("metadata", {}).update(updates)
                    return True
            return False
        return self._rewrite_messages(thread_id, edit)

    def move_message_to_end(self, thread_id: str, message_id: str) -> bool:
        """A queued message is answered after the notice turn it arrived during (spec §5.3):
        same id, now after everything that turn wrote."""
        def edit(messages: list[dict[str, Any]]) -> bool:
            index = next((i for i, m in enumerate(messages) if m.get("id") == message_id), None)
            if index is None:
                return False
            messages.append(messages.pop(index))
            return True
        return self._rewrite_messages(thread_id, edit)

    def live_agent_labels(self, thread_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT label FROM chat_agents WHERE thread_id = ? "
            "AND status IN ('queued', 'running', 'waiting') ORDER BY depth, rowid",
            (thread_id,)).fetchall()
        return [r["label"] for r in rows]

    def undeliver_notices_from(self, thread_id: str, seq: int) -> int:
        """Rewind restores the main history from before the span, so notices folded into it
        are offered again (spec §8.10)."""
        rows = self._conn.execute(
            "SELECT source_kind, source_id FROM agent_notices WHERE thread_id = ? "
            "AND claimed_checkpoint_seq >= ?", (thread_id, seq)).fetchall()
        self._conn.execute(
            "UPDATE agent_notices SET claimed_turn_id = NULL, claimed_checkpoint_seq = NULL, "
            "delivered_at = NULL WHERE thread_id = ? AND claimed_checkpoint_seq >= ?",
            (thread_id, seq))
        self._conn.executemany(
            "UPDATE chat_agents SET report_delivered_at = NULL WHERE agent_id = ?",
            [(r["source_id"],) for r in rows if r["source_kind"] == "agent"])
        self._conn.commit()
        return len(rows)

    def delete_notices_from_activation_seq(self, thread_id: str, seq: int) -> int:
        """Notices from activations started at or after checkpoint `seq` (spec §8.10 as
        amended): a rewind deletes them instead of offering them again."""
        cur = self._conn.execute(
            "DELETE FROM agent_notices WHERE thread_id = ? "
            "AND json_extract(payload_json, '$.activation_seq') >= ?", (thread_id, seq))
        self._conn.commit()
        return cur.rowcount

    # Columns an activation changes and a rewind puts back. Usage counters are not among
    # them: the provider calls were made.
    _ACTIVATION_STATE_COLUMNS: tuple[str, ...] = (
        "status", "report", "files_changed_json", "stale_refusals", "transcript_json",
        "ended_at", "history_json", "activation_count", "last_seq", "on_finish",
        "report_delivered_at", "stop_reason", "activation_started_at", "activation_ended_at")

    def save_activation_snapshot(
        self, agent_id: str, *, activation: int, checkpoint_seq: int,
    ) -> None:
        columns = ", ".join(self._ACTIVATION_STATE_COLUMNS)
        row = self._conn.execute(
            f"SELECT {columns} FROM chat_agents WHERE agent_id = ?",  # noqa: S608 — fixed list
            (agent_id,)).fetchone()
        if row is None:
            return
        self._conn.execute(
            "INSERT OR REPLACE INTO agent_activation_snapshots "
            "(agent_id, activation, checkpoint_seq, state_json) VALUES (?, ?, ?, ?)",
            (agent_id, activation, checkpoint_seq, json.dumps(dict(row))))
        self._conn.commit()

    def restore_agents_from_seq(self, thread_id: str, seq: int) -> list[str]:
        """Roll each agent back to before its first activation started at or after checkpoint
        `seq`, and drop the snapshots that rewind consumed. Returns the agents restored."""
        rows = self._conn.execute(
            "SELECT s.agent_id, s.activation, s.state_json FROM agent_activation_snapshots s "
            "JOIN chat_agents a ON a.agent_id = s.agent_id "
            "WHERE a.thread_id = ? AND s.checkpoint_seq >= ? ORDER BY s.agent_id, s.activation",
            (thread_id, seq)).fetchall()
        earliest: dict[str, tuple[int, dict[str, Any]]] = {}
        for r in rows:
            earliest.setdefault(r["agent_id"], (r["activation"], json.loads(r["state_json"])))
        for agent_id, (activation, state) in earliest.items():
            columns = [c for c in self._ACTIVATION_STATE_COLUMNS if c in state]
            assignments = ", ".join(f"{c} = ?" for c in columns)
            self._conn.execute(
                f"UPDATE chat_agents SET {assignments} WHERE agent_id = ?",  # noqa: S608
                (*[state[c] for c in columns], agent_id))
            self._conn.execute(
                "DELETE FROM agent_activation_snapshots WHERE agent_id = ? AND activation >= ?",
                (agent_id, activation))
        self._conn.commit()
        return list(earliest)

    def delete_notices_for_sources(self, thread_id: str, source_ids: list[str]) -> int:
        cur = self._conn.executemany(
            "DELETE FROM agent_notices WHERE thread_id = ? AND source_id = ?",
            [(thread_id, s) for s in source_ids])
        self._conn.commit()
        return cur.rowcount

    def last_user_message_at(self, thread_id: str) -> datetime | None:
        thread = self.get_thread(thread_id)
        stamps = [m.timestamp for m in (thread.messages if thread else [])
                  if m.role == "user" and not is_voice_message(m)]
        return stamps[-1] if stamps else None

    def set_agent_history(self, agent_id: str, history: list[dict[str, Any]]) -> None:
        self._conn.execute(
            "UPDATE chat_agents SET history_json = ? WHERE agent_id = ?",
            (json.dumps(history), agent_id))
        self._conn.commit()

    def merge_agent_files(self, agent_id: str, files: list[str]) -> list[str]:
        """Union, not overwrite (spec §3.1): the in-memory write log that reports an
        activation's files is reset by rewind and empty after a restart."""
        row = self._conn.execute(
            "SELECT files_changed_json FROM chat_agents WHERE agent_id = ?",
            (agent_id,)).fetchone()
        merged = sorted(set(json.loads(row["files_changed_json"])) | set(files)) if row else []
        self._conn.execute(
            "UPDATE chat_agents SET files_changed_json = ? WHERE agent_id = ?",
            (json.dumps(merged), agent_id))
        self._conn.commit()
        return merged

    def add_agent_usage(self, agent_id: str, usage: Usage) -> None:
        self._conn.execute(
            "UPDATE chat_agents SET requests = requests + ?, prompt_tokens = prompt_tokens + ?, "
            "completion_tokens = completion_tokens + ?, limiter_wait_ms = limiter_wait_ms + ?, "
            "cached_tokens = cached_tokens + ? WHERE agent_id = ?",
            (usage.requests, usage.prompt_tokens, usage.completion_tokens, usage.wait_ms,
             usage.cached_tokens, agent_id))
        self._conn.commit()

    def add_thread_usage(self, thread_id: str, usage: Usage) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET requests = requests + ?, prompt_tokens = prompt_tokens + ?, "
            "completion_tokens = completion_tokens + ?, limiter_wait_ms = limiter_wait_ms + ?, "
            "cached_tokens = cached_tokens + ? WHERE thread_id = ?",
            (usage.requests, usage.prompt_tokens, usage.completion_tokens, usage.wait_ms,
             usage.cached_tokens, thread_id))
        self._conn.commit()

    def add_judge_usage(self, thread_id: str, usage: Usage) -> None:
        self._conn.execute(
            "UPDATE chat_threads SET judge_requests = judge_requests + ?, "
            "judge_prompt_tokens = judge_prompt_tokens + ?, "
            "judge_completion_tokens = judge_completion_tokens + ?, "
            "judge_cached_tokens = judge_cached_tokens + ? WHERE thread_id = ?",
            (usage.requests, usage.prompt_tokens, usage.completion_tokens, usage.cached_tokens,
             thread_id))
        self._conn.commit()

    def judge_usage(self, thread_id: str) -> Usage:
        row = self._conn.execute(
            "SELECT judge_requests, judge_prompt_tokens, judge_completion_tokens, "
            "judge_cached_tokens FROM chat_threads WHERE thread_id = ?", (thread_id,)).fetchone()
        if row is None:
            return Usage()
        return Usage(requests=row["judge_requests"], prompt_tokens=row["judge_prompt_tokens"],
                     completion_tokens=row["judge_completion_tokens"],
                     cached_tokens=row["judge_cached_tokens"])

    def thread_usage(self, thread_id: str) -> Usage:
        row = self._conn.execute(
            "SELECT requests, prompt_tokens, completion_tokens, limiter_wait_ms, cached_tokens "
            "FROM chat_threads WHERE thread_id = ?", (thread_id,)).fetchone()
        if row is None:
            return Usage()
        return Usage(requests=row["requests"], prompt_tokens=row["prompt_tokens"],
                     completion_tokens=row["completion_tokens"],
                     wait_ms=row["limiter_wait_ms"], cached_tokens=row["cached_tokens"])

    def set_agent_inherited(self, agent_id: str, inherited: dict[str, bool]) -> None:
        self._conn.execute(
            "UPDATE chat_agents SET inherited_json = ? WHERE agent_id = ?",
            (json.dumps(inherited), agent_id))
        self._conn.commit()

    def clear_report_delivered(self, agent_id: str) -> None:
        self._conn.execute(
            "UPDATE chat_agents SET report_delivered_at = NULL WHERE agent_id = ?", (agent_id,))
        self._conn.commit()

    def child_agent_ids(self, agent_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT agent_id FROM chat_agents WHERE parent_agent_id = ? ORDER BY rowid",
            (agent_id,)).fetchall()
        return [r["agent_id"] for r in rows]

    def subtree_agent_ids(self, agent_id: str) -> set[str]:
        """The agent and every descendant, from the rows — idle agents have no in-memory
        handle, so the registry cannot answer this (spec §3.2)."""
        rows = self._conn.execute(
            "WITH RECURSIVE tree(id) AS (SELECT ? UNION "
            " SELECT a.agent_id FROM chat_agents a JOIN tree ON a.parent_agent_id = tree.id) "
            "SELECT id FROM tree", (agent_id,)).fetchall()
        return {r["id"] for r in rows}

    def current_checkpoint_seq(self, thread_id: str) -> int:
        return self.next_checkpoint_seq(thread_id) - 1

    @staticmethod
    def _agent_from_row(row: sqlite3.Row) -> AgentRecord:
        def when(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return AgentRecord(
            agent_id=row["agent_id"], thread_id=row["thread_id"], turn_id=row["turn_id"],
            parent_agent_id=row["parent_agent_id"], depth=row["depth"], name=row["name"],
            label=row["label"], prompt=row["prompt"], status=row["status"],
            report=row["report"], files_changed=json.loads(row["files_changed_json"]),
            stale_refusals=row["stale_refusals"],
            transcript=[ChatMessage.model_validate(m)
                        for m in json.loads(row["transcript_json"])],
            started_at=when(row["started_at"]), ended_at=when(row["ended_at"]),
            history=json.loads(row["history_json"]),
            definition=json.loads(row["definition_json"]),
            activation_count=row["activation_count"], last_seq=row["last_seq"],
            on_finish=row["on_finish"], team_id=row["team_id"],
            dispatcher_id=row["dispatcher_id"], checkpoint_seq=row["checkpoint_seq"],
            report_delivered_at=when(row["report_delivered_at"]),
            inherited=json.loads(row["inherited_json"]), stop_reason=row["stop_reason"],
            activation_started_at=when(row["activation_started_at"]),
            activation_ended_at=when(row["activation_ended_at"]),
            requests=row["requests"], prompt_tokens=row["prompt_tokens"],
            completion_tokens=row["completion_tokens"],
            limiter_wait_ms=row["limiter_wait_ms"], cached_tokens=row["cached_tokens"])

    def set_agent_transcript(self, agent_id: str, messages: list[ChatMessage]) -> None:
        self._conn.execute(
            "UPDATE chat_agents SET transcript_json = ? WHERE agent_id = ?",
            (json.dumps([m.model_dump(mode="json") for m in messages]), agent_id))
        self._conn.commit()

    def get_agent(self, agent_id: str) -> AgentRecord | None:
        row = self._conn.execute(
            "SELECT * FROM chat_agents WHERE agent_id = ?", (agent_id,)).fetchone()
        return self._agent_from_row(row) if row is not None else None

    def list_agents(self, thread_id: str, turn_id: str | None = None) -> list[AgentRecord]:
        if turn_id is None:
            rows = self._conn.execute(
                "SELECT * FROM chat_agents WHERE thread_id = ? ORDER BY rowid",
                (thread_id,)).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM chat_agents WHERE thread_id = ? AND turn_id = ? ORDER BY rowid",
                (thread_id, turn_id)).fetchall()
        return [self._agent_from_row(r) for r in rows]

    def reap_agents(self, reason: str) -> int:
        """Fail every row whose process is gone (spec §11.5); returns how many."""
        cursor = self._conn.execute(
            "UPDATE chat_agents SET status = 'failed', report = ?, ended_at = ? "
            "WHERE status IN ('queued', 'running', 'waiting')",
            (f"Status: failed — {reason}", datetime.now(UTC).isoformat()))
        self._conn.commit()
        return cursor.rowcount

    def remove_child_gates(self) -> list[str]:
        """Drop every sub-agent gate from every thread; returns the affected thread ids.
        A child gate is never recoverable after a restart: the write log is gone, so
        promoting its edit would bypass the staleness guard (spec §11.5). Team gates go
        too: the restart reap fails their teams (spec §8.9)."""
        rows = self._conn.execute(
            "SELECT thread_id, controller_gate_json FROM chat_threads "
            "WHERE controller_gate_json IS NOT NULL").fetchall()
        affected: list[str] = []
        for row in rows:
            gates = self._gates_from_row(row)
            kept = [g for g in gates if g.is_main()]
            if len(kept) != len(gates):
                self._write_gates(row["thread_id"], kept)
                affected.append(row["thread_id"])
        return affected

    def delete_agents_for_turns(self, thread_id: str, turn_ids: list[str]) -> list[str]:
        """Delete the rows of rewound turns (spec §11.6); returns their agent ids."""
        if not turn_ids:
            return []
        placeholders = ", ".join("?" for _ in turn_ids)
        rows = self._conn.execute(
            f"SELECT agent_id FROM chat_agents WHERE thread_id = ? "  # noqa: S608
            f"AND turn_id IN ({placeholders})", (thread_id, *turn_ids)).fetchall()
        ids = [r["agent_id"] for r in rows]
        self._conn.execute(
            f"DELETE FROM chat_agents WHERE thread_id = ? "  # noqa: S608
            f"AND turn_id IN ({placeholders})", (thread_id, *turn_ids))
        self._delete_snapshots(ids)
        self._conn.commit()
        return ids

    def delete_agents_from_checkpoint(self, thread_id: str, seq: int) -> list[str]:
        """Delete every agent stamped inside a rewind span (spec §8.10). Matching by stamp,
        not turn id, also catches agents from continuation turns, which open no checkpoint.
        A stamp of -1 ("before every checkpoint") is never inside a span."""
        rows = self._conn.execute(
            "SELECT agent_id FROM chat_agents WHERE thread_id = ? AND checkpoint_seq >= ?",
            (thread_id, seq)).fetchall()
        ids = [r["agent_id"] for r in rows]
        self._conn.execute(
            "DELETE FROM chat_agents WHERE thread_id = ? AND checkpoint_seq >= ?",
            (thread_id, seq))
        self._delete_snapshots(ids)
        self._conn.commit()
        return ids

    def _delete_snapshots(self, agent_ids: list[str]) -> None:
        self._conn.executemany(
            "DELETE FROM agent_activation_snapshots WHERE agent_id = ?",
            [(i,) for i in agent_ids])

    def count_live_agents(self, thread_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM chat_agents WHERE thread_id = ? "
            "AND status IN ('queued', 'running', 'waiting')", (thread_id,)).fetchone()
        return int(row["n"])
