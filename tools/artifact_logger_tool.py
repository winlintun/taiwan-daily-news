"""
Persistent Artifact & Live `git diff` Capture Tool (`tools/artifact_logger_tool.py`)
Auto-captures `git diff HEAD` and `git rev-parse --short HEAD` from `workspace_root`
when `capture_git_diff=True` (or when `content` is empty).
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from harness.memory.sqlite_store import SQLiteWorkforceStore


def capture_live_git_state(workspace_root: Path, *, max_chars: int = 16000) -> tuple[str, str]:
    root = workspace_root.resolve()
    rev = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    commit_ref = rev.stdout.strip() if rev.returncode == 0 else ""
    diff_proc = subprocess.run(
        ["git", "diff", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    diff_text = diff_proc.stdout[:max_chars] if diff_proc.returncode == 0 else ""
    return commit_ref, diff_text


def make_artifact_logger_tool(
    store: SQLiteWorkforceStore,
    *,
    default_workspace: Path | None = None,
) -> Callable[..., dict[str, Any]]:
    def artifact_logger(
        task_id: str,
        author_agent: str,
        artifact_type: str,
        summary: str,
        content: str = "",
        commit_ref: str = "",
        workspace_root: str = "",
        capture_git_diff: bool = True,
    ) -> dict[str, Any]:
        ws = Path(workspace_root) if workspace_root else default_workspace
        final_content = content
        final_commit = commit_ref
        if capture_git_diff and ws is not None and ws.is_dir():
            live_commit, live_diff = capture_live_git_state(ws)
            if not final_commit:
                final_commit = live_commit
            if live_diff and not final_content:
                final_content = live_diff
            elif live_diff and live_diff not in final_content:
                final_content = f"{final_content}\n\n--- LIVE GIT DIFF ---\n{live_diff}"

        row_id = store.add_artifact(
            task_id=task_id,
            agent_name=author_agent,
            artifact_type=artifact_type,
            summary=summary,
            content=final_content,
            commit_ref=final_commit,
        )
        return {
            "saved": True,
            "artifact_id": row_id,
            "task_id": task_id,
            "commit_ref": final_commit,
            "has_live_diff": bool(final_content),
        }

    return artifact_logger
