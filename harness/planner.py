"""
Dynamic Planner State Machine (`harness/planner.py`) — DoneWhen Continuous Flow
States: Triage -> Aligning -> Ready -> In Progress -> Blocked -> In Review -> Done
- Moving to `Blocked` REQUIRES a non-empty `blocked_reason`.
- Moving to `In Review` or `Done` REQUIRES all `done_when` criteria to be verified True.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VALID_STATES = (
    "Triage",
    "Aligning",
    "Ready",
    "In Progress",
    "Blocked",
    "In Review",
    "Done",
)


@dataclass
class DoneWhenItem:
    criterion: str
    verified: bool = False


@dataclass
class PlanStep:
    step_id: str
    assigned_agent: str
    description: str
    status: str = "Triage"
    blocked_reason: str = ""
    done_when: list[DoneWhenItem] = field(default_factory=list)
    output: Any = None
    notes: str = ""
    tdd_required: bool = False
    tdd_red_verified: bool = False
    tdd_green_verified: bool = False

    def all_done_when_verified(self) -> bool:
        return all(item.verified for item in self.done_when)


@dataclass
class DynamicPlanner:
    session_id: str
    goal: str
    steps: list[PlanStep] = field(default_factory=list)
    max_steps: int = 12

    def __post_init__(self) -> None:
        if self.max_steps < 1:
            raise ValueError("max_steps must be >= 1")

    def add_step(
        self,
        step_id: str,
        assigned_agent: str,
        description: str,
        *,
        done_when: list[str] | None = None,
        tdd_required: bool = False,
    ) -> PlanStep:
        if len(self.steps) >= self.max_steps:
            raise RuntimeError(
                f"Planner Step Limit: Exceeded max_steps ({self.max_steps}) "
                f"for session '{self.session_id}'."
            )
        default_dw = (
            ["RED: failing test observed", "GREEN: all tests pass"]
            if tdd_required
            else [f"{description} verified"]
        )
        criteria = [DoneWhenItem(c, False) for c in (done_when or default_dw)]
        step = PlanStep(
            step_id,
            assigned_agent,
            description,
            done_when=criteria,
            tdd_required=tdd_required,
        )
        self.steps.append(step)
        return step

    def record_tdd_phase(self, step_id: str, phase: str, *, test_passed: bool) -> None:
        """Enforce strict RED -> GREEN -> REFACTOR ordering for TDD steps."""
        norm = phase.strip().lower()
        if norm not in {"red", "green", "refactor"}:
            raise ValueError(f"Invalid TDD phase '{phase}'. Use red, green, or refactor.")
        for step in self.steps:
            if step.step_id == step_id:
                if norm == "red":
                    if test_passed:
                        raise RuntimeError(
                            f"TDD Gate: Step {step_id} RED phase test passed before implementation."
                        )
                    step.tdd_red_verified = True
                    return
                if norm == "green":
                    if not step.tdd_red_verified:
                        raise RuntimeError(
                            f"TDD Gate: Step {step_id} must verify RED phase before GREEN."
                        )
                    if not test_passed:
                        raise RuntimeError(
                            f"TDD Gate: Step {step_id} GREEN phase requires all tests to pass."
                        )
                    step.tdd_green_verified = True
                    return
                if not step.tdd_green_verified or not test_passed:
                    raise RuntimeError(
                        f"TDD Gate: Step {step_id} REFACTOR phase requires tests to remain GREEN."
                    )
                return
        raise KeyError(f"Unknown step_id: {step_id}")

    def verify_criterion(self, step_id: str, index: int = 0, verified: bool = True) -> None:
        for step in self.steps:
            if step.step_id == step_id:
                step.done_when[index].verified = verified
                return
        raise KeyError(f"Unknown step_id: {step_id}")

    def verify_all_done_when(self, step_id: str) -> None:
        for step in self.steps:
            if step.step_id == step_id:
                for item in step.done_when:
                    item.verified = True
                return
        raise KeyError(f"Unknown step_id: {step_id}")

    def mark_status(
        self,
        step_id: str,
        status: str,
        output: Any = None,
        notes: str = "",
        *,
        blocked_reason: str = "",
    ) -> None:
        if status not in VALID_STATES:
            raise ValueError(f"Invalid planner state '{status}'. Allowed: {VALID_STATES}")
        for step in self.steps:
            if step.step_id == step_id:
                if status == "Blocked" and not blocked_reason.strip():
                    raise ValueError("Moving a step to 'Blocked' requires a non-empty reason.")
                if status in {"In Review", "Done"}:
                    if not step.all_done_when_verified():
                        raise RuntimeError(
                            f"DoneWhen Gate: Step {step_id} has unverified Done-When criteria."
                        )
                    if step.tdd_required:
                        if not step.tdd_red_verified:
                            raise RuntimeError(
                                f"TDD Gate: Step {step_id} missing RED phase (failing test first)."
                            )
                        if not step.tdd_green_verified:
                            raise RuntimeError(
                                f"TDD Gate: Step {step_id} missing GREEN phase (passing tests)."
                            )
                step.status = status
                step.blocked_reason = blocked_reason if status == "Blocked" else ""
                if output is not None:
                    step.output = output
                if notes:
                    step.notes = notes
                return
        raise KeyError(f"Unknown step_id: {step_id}")

    def render_markdown(self) -> str:
        lines = [
            f"# Dynamic Plan ({self.session_id})",
            f"**Goal:** {self.goal} | **Steps:** {len(self.steps)}/{self.max_steps}",
            "",
        ]
        for s in self.steps:
            done_cnt = sum(1 for d in s.done_when if d.verified)
            extra = f" — Blocked: {s.blocked_reason}" if s.status == "Blocked" else ""
            tdd_badge = ""
            if s.tdd_required:
                r_mark = "✓" if s.tdd_red_verified else "✗"
                g_mark = "✓" if s.tdd_green_verified else "✗"
                tdd_badge = f" [TDD RED:{r_mark} GREEN:{g_mark}]"
            lines.append(
                f"- [{s.status}] **Step {s.step_id}** (`{s.assigned_agent}`): "
                f"{s.description} (DoneWhen {done_cnt}/{len(s.done_when)}){tdd_badge}{extra}"
            )
        return "\n".join(lines)
