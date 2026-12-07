#!/usr/bin/env python3
"""
Workforce MCP (Model Context Protocol) Stdio Server (`mcp_server.py`)
===================================================================
Zero-dependency JSON-RPC 2.0 MCP Server enabling external AI CLIs (Claude Code, OpenCode)
to query guardrails, language profile, tasks, artifacts, and HITL approvals natively.
Tools are advertised under their plain names; clients render them as `mcp__workforce__<tool>`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from guardrail_gate import check as check_pgs
from harness.memory.sqlite_store import SQLiteWorkforceStore
from harness.workspace_guard import load_protected_patterns
from tools.artifact_logger_tool import capture_live_git_state
from tools.language_profile_tool import make_language_profile_tool
from tools.pytest_runner_tool import make_pytest_runner_tool

TOOL_NAME_PREFIX = "mcp__workforce__"


def _canonical_tool_name(name: str) -> str:
    raw = str(name or "").strip()
    if raw.startswith(TOOL_NAME_PREFIX):
        return raw[len(TOOL_NAME_PREFIX):]
    return raw


class WorkforceMCPServer:
    def __init__(
        self,
        wf_root: Path,
        db_path: Path | None = None,
        *,
        pytest_runner_fn: Any = None,
    ) -> None:
        self.wf_root = wf_root.resolve()
        self.store = SQLiteWorkforceStore(db_path or (self.wf_root / "logs" / "workforce.db"))
        self.lang_tool = make_language_profile_tool(self.wf_root)
        self.pytest_runner_fn = pytest_runner_fn

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "get_guardrails",
                "description": "Fetch PGS v1 profile and protected data paths.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_language_profile",
                "description": "Fetch Burmese + Traditional Chinese + Basic English rules.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_tasks",
                "description": "List tasks from the DoneWhen state-machine planner.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"session_id": {"type": "string"}},
                },
            },
            {
                "name": "submit_artifact",
                "description": "Link a code diff, diagram, or commit hash to a task_id.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task_id": {"type": "string"},
                        "agent_name": {"type": "string"},
                        "artifact_type": {"type": "string"},
                        "summary": {"type": "string"},
                        "content": {"type": "string"},
                        "commit_ref": {"type": "string"},
                    },
                    "required": ["task_id", "agent_name", "artifact_type", "summary", "content"],
                },
            },
            {
                "name": "resolve_hitl",
                "description": "Approve or reject a pending HITL inbox item asynchronously.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "session_id": {"type": "string"},
                        "decision": {"type": "string", "enum": ["approved", "rejected"]},
                    },
                    "required": ["session_id", "decision"],
                },
            },
            {
                "name": "run_tdd_tests",
                "description": "Run pytest for a TDD phase (red/green/refactor) and record auditable proof.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task_id": {"type": "string"},
                        "phase": {"type": "string", "enum": ["red", "green", "refactor"]},
                        "test_path": {"type": "string"},
                        "k_expr": {"type": "string"},
                        "workspace_root": {"type": "string"},
                    },
                    "required": ["task_id", "phase"],
                },
            },
            {
                "name": "get_tdd_status",
                "description": "Check whether a task_id has verified RED then GREEN TDD evidence.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"task_id": {"type": "string"}},
                    "required": ["task_id"],
                },
            },
        ]

    def call_tool(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        params = args or {}
        name = _canonical_tool_name(name)
        if name == "get_guardrails":
            profile = check_pgs(self.wf_root / "PERSONAL_PROFILE.yaml")
            pol = self.wf_root / "config" / "safety_policy.yaml"
            protected = list(load_protected_patterns(pol))
            return {"pgs_profile": profile, "protected_patterns": protected}
        if name == "get_language_profile":
            return self.lang_tool()
        if name == "get_tasks":
            return {"tasks": self.store.list_tasks(session_id=params.get("session_id"))}
        if name == "submit_artifact":
            content = str(params.get("content", ""))
            commit_ref = str(params.get("commit_ref", ""))
            ws_arg = str(params.get("workspace_root", ""))
            if ws_arg and Path(ws_arg).is_dir():
                live_ref, live_diff = capture_live_git_state(Path(ws_arg))
                commit_ref = commit_ref or live_ref
                if live_diff and not content:
                    content = live_diff
            aid = self.store.add_artifact(
                task_id=str(params["task_id"]),
                agent_name=str(params["agent_name"]),
                artifact_type=str(params["artifact_type"]),
                summary=str(params["summary"]),
                content=content,
                commit_ref=commit_ref,
            )
            return {"saved": True, "artifact_id": aid, "commit_ref": commit_ref}
        if name == "resolve_hitl":
            ok = self.store.resolve_inbox(str(params["session_id"]), str(params["decision"]))
            return {"updated": ok, "session_id": params["session_id"]}
        if name == "run_tdd_tests":
            task_id = str(params["task_id"])
            phase = str(params["phase"]).strip().lower()
            if phase not in {"red", "green", "refactor"}:
                raise ValueError(f"Invalid TDD phase: {phase}")
            ws_arg = str(params.get("workspace_root", ""))
            ws_root = Path(ws_arg).resolve() if ws_arg else self.wf_root
            runner = self.pytest_runner_fn or make_pytest_runner_tool(allowed_root=ws_root)
            res = dict(
                runner(
                    test_path=str(params.get("test_path", "tests")),
                    k_expr=str(params.get("k_expr", "")),
                    expected_red=(phase == "red"),
                )
            )
            record = {
                "phase": phase,
                "passed": bool(res.get("passed")),
                "phase_satisfied": bool(res.get("phase_satisfied")),
                "returncode": int(res.get("returncode", 1)),
                "passed_count": int(res.get("passed_count", 0)),
                "failed_count": int(res.get("failed_count", 0)),
            }
            aid = self.store.add_artifact(
                task_id=task_id,
                agent_name="mcp_tdd_gate",
                artifact_type=f"tdd_{phase}",
                summary=f"TDD {phase.upper()} satisfied={record['phase_satisfied']}",
                content=json.dumps(record, ensure_ascii=False),
            )
            return {**res, "task_id": task_id, "phase": phase, "artifact_id": aid}
        if name == "get_tdd_status":
            task_id = str(params["task_id"])
            rows = self.store.list_artifacts(task_id)
            red_ok = False
            green_ok = False
            events = 0
            for row in reversed(rows):
                atype = str(row.get("artifact_type", ""))
                if not atype.startswith("tdd_"):
                    continue
                events += 1
                try:
                    data = json.loads(str(row.get("content", "{}")))
                except json.JSONDecodeError:
                    data = {}
                if atype == "tdd_red" and data.get("phase_satisfied"):
                    red_ok = True
                elif atype == "tdd_green" and red_ok and data.get("phase_satisfied"):
                    green_ok = True
            return {
                "task_id": task_id,
                "red_verified": red_ok,
                "green_verified": green_ok,
                "ready_for_done": red_ok and green_ok,
                "events_count": events,
            }
        raise ValueError(f"Unknown MCP tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params", {}) or {}
        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "personal-ai-workforce", "version": "17.0.0"},
                }
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                out = self.call_tool(str(params.get("name", "")), params.get("arguments", {}))
                txt = json.dumps(out, ensure_ascii=False)
                result = {"content": [{"type": "text", "text": txt}]}
            else:
                err = {"code": -32601, "message": method}
                return {"jsonrpc": "2.0", "id": req_id, "error": err}
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}


def main() -> int:
    srv = WorkforceMCPServer(Path(__file__).resolve().parent)
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        resp = srv.handle_request(json.loads(raw))
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
