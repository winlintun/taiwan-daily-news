"""Persistence & Audit Logger (Recursive Secret Redaction + Session ID Validation + 0600)."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.validators import ensure_path_within_root, validate_session_id

SENSITIVE_KEY_WORDS = frozenset({
    "token", "password", "passwd", "secret", "authorization",
    "cookie", "credential", "credentials", "apikey", "bearer",
})
SENSITIVE_KEY_SUBSTRINGS = (
    "api_key", "api-key", "apikey", "private_key", "private-key",
    "access_key", "access-key", "client_secret", "refresh_token",
)
SECRET_VALUE_REGEX = re.compile(
    r"(Bearer\s+[A-Za-z0-9._-]+"
    r"|sk-ant-[A-Za-z0-9_-]{10,}"
    r"|sk-proj-[A-Za-z0-9_-]{10,}"
    r"|sk-[A-Za-z0-9]{20,}"
    r"|gsk_[A-Za-z0-9]{20,}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|ghp_[A-Za-z0-9]{10,}"
    r"|gho_[A-Za-z0-9]{10,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|hf_[A-Za-z0-9]{20,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,})",
    re.IGNORECASE,
)


def _is_sensitive_key(key: Any) -> bool:
    low = str(key).lower()
    if any(sub in low for sub in SENSITIVE_KEY_SUBSTRINGS):
        return True
    words = [w for w in re.split(r"[^a-z0-9]+", low) if w]
    return any(w in SENSITIVE_KEY_WORDS for w in words)


def redact_sensitive_data(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: (
                "***REDACTED***" if _is_sensitive_key(k) else redact_sensitive_data(v)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [redact_sensitive_data(i) for i in obj]
    if isinstance(obj, str):
        return SECRET_VALUE_REGEX.sub("***REDACTED***", obj)
    return obj


class AuditLogger:
    def __init__(self, logs_root: Path) -> None:
        self.action_dir = logs_root / "action_logs"
        self.decision_dir = logs_root / "decision_logs"
        self.action_dir.mkdir(parents=True, exist_ok=True)
        self.decision_dir.mkdir(parents=True, exist_ok=True)

    def _append_jsonl(self, directory: Path, session_id: str, entry: dict[str, Any]) -> None:
        safe_id = validate_session_id(session_id)
        log_file = ensure_path_within_root(directory / f"{safe_id}.jsonl", directory)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        try:
            os.chmod(log_file, 0o600)
        except OSError:
            pass

    def log_action(
        self, session_id: str, agent_name: str, tool_name: str, status: str, details: Any
    ) -> dict[str, Any]:
        safe_id = validate_session_id(session_id)
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": safe_id,
            "agent": agent_name,
            "tool": tool_name,
            "status": status,
            "details": redact_sensitive_data(details),
        }
        self._append_jsonl(self.action_dir, safe_id, entry)
        return entry

    def log_decision(
        self, session_id: str, actor: str, decision: str, notes: str = ""
    ) -> dict[str, Any]:
        safe_id = validate_session_id(session_id)
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": safe_id,
            "actor": actor,
            "decision": decision,
            "notes": redact_sensitive_data(notes),
        }
        self._append_jsonl(self.decision_dir, safe_id, entry)
        return entry
