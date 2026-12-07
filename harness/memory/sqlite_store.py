"""
SQLite Relational Store (`harness/memory/sqlite_store.py`)
Stores structured Tasks (DoneWhen state machine), Artifacts (code diffs/commits/diagrams),
Async HITL Approval Inbox, and Episodic Long-Term Memory using Python stdlib `sqlite3`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class SQLiteWorkforceStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    assigned_agent TEXT NOT NULL,
                    description TEXT NOT NULL,
                    state TEXT NOT NULL,
                    blocked_reason TEXT DEFAULT '',
                    done_when_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    artifact_type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    content TEXT NOT NULL,
                    commit_ref TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS hitl_inbox (
                    session_id TEXT PRIMARY KEY,
                    original_intent TEXT NOT NULL,
                    directive TEXT NOT NULL,
                    constraints_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def upsert_task(
        self,
        *,
        task_id: str,
        session_id: str,
        assigned_agent: str,
        description: str,
        state: str,
        blocked_reason: str = "",
        done_when: list[dict[str, Any]] | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    task_id, session_id, assigned_agent, description,
                    state, blocked_reason, done_when_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    state=excluded.state,
                    blocked_reason=excluded.blocked_reason,
                    done_when_json=excluded.done_when_json,
                    updated_at=excluded.updated_at
                """,
                (
                    task_id,
                    session_id,
                    assigned_agent,
                    description,
                    state,
                    blocked_reason,
                    json.dumps(done_when or [], ensure_ascii=False),
                    now,
                ),
            )

    def list_tasks(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE session_id = ? ORDER BY updated_at ASC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM tasks ORDER BY updated_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["done_when"] = json.loads(d.pop("done_when_json", "[]"))
            out.append(d)
        return out

    def add_artifact(
        self,
        *,
        task_id: str,
        agent_name: str,
        artifact_type: str,
        summary: str,
        content: str,
        commit_ref: str = "",
    ) -> int:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO artifacts (
                    task_id, agent_name, artifact_type, summary, content, commit_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (task_id, agent_name, artifact_type, summary, content, commit_ref, now),
            )
            return int(cur.lastrowid or 0)

    def list_artifacts(self, task_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if task_id:
                rows = conn.execute(
                    "SELECT * FROM artifacts WHERE task_id = ? ORDER BY id DESC", (task_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM artifacts ORDER BY id DESC LIMIT 50").fetchall()
        return [dict(r) for r in rows]

    def upsert_inbox(
        self,
        *,
        session_id: str,
        original_intent: str,
        directive: str,
        constraints: list[str],
        status: str = "pending",
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO hitl_inbox (
                    session_id, original_intent, directive, constraints_json, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    directive=excluded.directive,
                    constraints_json=excluded.constraints_json,
                    status=excluded.status,
                    updated_at=excluded.updated_at
                """,
                (
                    session_id,
                    original_intent,
                    directive,
                    json.dumps(constraints, ensure_ascii=False),
                    status,
                    now,
                ),
            )

    def list_inbox(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM hitl_inbox WHERE status = ? ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM hitl_inbox ORDER BY updated_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["constraints"] = json.loads(d.pop("constraints_json", "[]"))
            out.append(d)
        return out

    def resolve_inbox(self, session_id: str, status: str) -> bool:
        if status not in {"approved", "rejected"}:
            raise ValueError("Inbox status must be 'approved' or 'rejected'.")
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE hitl_inbox SET status = ?, updated_at = ? WHERE session_id = ?",
                (status, now, session_id),
            )
            return cur.rowcount > 0
