"""
P4 Session Cost & Token Budget Guard (`harness/budget.py`)
==========================================================
Enforces hard per-session `max_session_usd` and `max_tokens` limits to prevent
runaway API spend during parallel `deep_research` fan-out or `CircuitBreaker` retries.
Raises `BudgetExceededError` immediately for CEO escalation.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any


class BudgetExceededError(RuntimeError):
    """Raised when a session exceeds its USD cost or token budget."""


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class SessionUsage:
    spent_usd: float = 0.0
    spent_tokens: int = 0
    calls: int = 0


@dataclass
class BudgetGuard:
    max_session_usd: float = field(
        default_factory=lambda: _env_float("WORKFORCE_MAX_SESSION_USD", 0.25)
    )
    max_tokens: int = field(
        default_factory=lambda: _env_int("WORKFORCE_MAX_SESSION_TOKENS", 100_000)
    )
    _usage: dict[str, SessionUsage] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if self.max_session_usd <= 0:
            raise ValueError("max_session_usd must be > 0")
        if self.max_tokens <= 0:
            raise ValueError("max_tokens must be > 0")

    def get_usage(self, session_id: str) -> dict[str, Any]:
        u = self._usage.get(session_id, SessionUsage())
        return {
            "session_id": session_id,
            "spent_usd": round(u.spent_usd, 6),
            "max_session_usd": self.max_session_usd,
            "remaining_usd": round(max(0.0, self.max_session_usd - u.spent_usd), 6),
            "spent_tokens": u.spent_tokens,
            "max_tokens": self.max_tokens,
            "remaining_tokens": max(0, self.max_tokens - u.spent_tokens),
            "calls": u.calls,
        }

    def check_budget(self, session_id: str) -> dict[str, Any]:
        info = self.get_usage(session_id)
        if info["spent_usd"] > self.max_session_usd:
            raise BudgetExceededError(
                f"Budget Exceeded (USD) for session '{session_id}': "
                f"${info['spent_usd']:.4f} > limit ${self.max_session_usd:.4f}. Escalating to CEO."
            )
        if info["spent_tokens"] > self.max_tokens:
            raise BudgetExceededError(
                f"Budget Exceeded (Tokens) for session '{session_id}': "
                f"{info['spent_tokens']} > limit {self.max_tokens}. Escalating to CEO."
            )
        return info

    def record_usage(
        self,
        session_id: str,
        *,
        cost_usd: float = 0.0,
        tokens: int = 0,
    ) -> dict[str, Any]:
        u = self._usage.setdefault(session_id, SessionUsage())
        u.spent_usd += max(0.0, float(cost_usd))
        u.spent_tokens += max(0, int(tokens))
        u.calls += 1
        return self.check_budget(session_id)
