"""
Native Pytest Runner Tool (`tools/pytest_runner_tool.py`) — The "Hands" for TDD
===============================================================================
Executes pytest (with safe stdlib unittest fallback if pytest is unavailable) strictly
within `allowed_root`, parses pass/fail counts, and verifies RED / GREEN TDD phases.
RED is satisfied only when tests genuinely fail (exit code 1 + failed count > 0).
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

PASSED_RE = re.compile(r"(\d+)\s+passed")
FAILED_RE = re.compile(r"(\d+)\s+failed")
ERROR_RE = re.compile(r"(\d+)\s+error")
FAILURES_KV_RE = re.compile(r"failures=(\d+)")
ERRORS_KV_RE = re.compile(r"errors=(\d+)")


def _parse_pytest_counts(output: str) -> tuple[int, int]:
    passed = sum(int(m) for m in PASSED_RE.findall(output))
    failed = (
        sum(int(m) for m in FAILED_RE.findall(output))
        + sum(int(m) for m in ERROR_RE.findall(output))
        + sum(int(m) for m in FAILURES_KV_RE.findall(output))
        + sum(int(m) for m in ERRORS_KV_RE.findall(output))
    )
    return passed, failed


def make_pytest_runner_tool(
    allowed_root: Path,
    *,
    runner_fn: Callable[[list[str], Path, int], dict[str, Any]] | None = None,
) -> Callable[..., dict[str, Any]]:
    root = allowed_root.resolve()

    def pytest_runner(
        test_path: str = "tests",
        k_expr: str = "",
        extra_args: list[str] | None = None,
        expected_red: bool = False,
        timeout_sec: int = 30,
    ) -> dict[str, Any]:
        candidate = (root / test_path).resolve() if not Path(test_path).is_absolute() else Path(test_path).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise PermissionError(
                f"Path Containment Violation: '{test_path}' escapes '{root}'."
            ) from exc

        has_pytest = importlib.util.find_spec("pytest") is not None
        if has_pytest:
            runner_name = "pytest"
            cmd = [sys.executable, "-m", "pytest", "-q", str(candidate)]
            if k_expr.strip():
                cmd.extend(["-k", k_expr.strip()])
            if extra_args:
                cmd.extend(str(a) for a in extra_args)
        else:
            runner_name = "unittest"
            if candidate.is_file():
                cmd = [sys.executable, "-m", "unittest", str(candidate)]
            else:
                cmd = [sys.executable, "-m", "unittest", "discover", "-s", str(candidate), "-v"]

        timed_out = False
        if runner_fn is not None:
            raw = runner_fn(cmd, root, timeout_sec)
            rc = int(raw.get("returncode", 1))
            stdout = str(raw.get("stdout", ""))
            stderr = str(raw.get("stderr", ""))
            timed_out = bool(raw.get("timed_out", False))
        else:
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=root,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=timeout_sec,
                    check=False,
                )
                rc = proc.returncode
                stdout = proc.stdout or ""
                stderr = proc.stderr or ""
            except subprocess.TimeoutExpired as exc:
                rc = 124
                stdout = str(exc.stdout or "")
                stderr = f"Test execution timed out after {timeout_sec}s"
                timed_out = True

        combined = f"{stdout}\n{stderr}"
        passed_cnt, failed_cnt = _parse_pytest_counts(combined)
        passed = rc == 0 and not timed_out
        tdd_phase = "red" if expected_red else "green"
        # RED only counts when pytest actually reported failing tests (exit code 1).
        # Collection/usage/internal errors (rc 2-5) must never masquerade as RED.
        red_failed = (not timed_out) and rc == 1 and failed_cnt > 0
        phase_satisfied = red_failed if expected_red else passed

        return {
            "runner": runner_name,
            "command": cmd,
            "test_path": str(candidate),
            "returncode": rc,
            "passed": passed,
            "tdd_phase": tdd_phase,
            "phase_satisfied": phase_satisfied,
            "passed_count": passed_cnt,
            "failed_count": failed_cnt,
            "stdout": stdout[:4000],
            "stderr": stderr[:4000],
            "timed_out": timed_out,
        }

    return pytest_runner
