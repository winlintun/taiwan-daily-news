"""Manager AI — DoneWhen State Machine, LoopGuard, SQLite & Async/Seq Quality Gate."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar

from agents.base_agent import BaseAgent
from agents.protocols import StaffRoster
from harness.async_executor import AsyncStaffExecutor
from harness.budget import BudgetExceededError, BudgetGuard
from harness.circuit_breaker import (
    CircuitBreakerOutcome,
    LoopGuard,
    ManagerCircuitBreaker,
    ValidationResult,
)
from harness.context_payload import StructuredContextPayload
from harness.memory.short_term import ShortTermMemory
from harness.memory.sqlite_store import SQLiteWorkforceStore
from harness.observability.tracer import ObservabilityTracer
from harness.planner import DynamicPlanner
from harness.project_book import record_workflow
from llm.client import LLMClient
from tools.registry import ToolRegistry

T = TypeVar("T")


class ManagerAI(BaseAgent):
    def __init__(
        self,
        tool_registry: ToolRegistry,
        staff: StaffRoster,
        short_term_dir: Path,
        tracer: ObservabilityTracer | None = None,
        llm_client: LLMClient | None = None,
        store: SQLiteWorkforceStore | None = None,
        budget_guard: BudgetGuard | None = None,
        max_retries: int = 2,
        workspace_root: Path | None = None,
    ) -> None:
        super().__init__(
            "manager_ai",
            "Project Manager",
            Path(__file__).parent / "system_prompt.md",
            tool_registry,
            tier=1,
            llm_client=llm_client,
            tracer=tracer,
        )
        self.staff = staff
        self.short_term_dir = short_term_dir
        self.store = store
        self.budget_guard = budget_guard or (
            tracer.budget_guard if tracer is not None and tracer.budget_guard is not None else BudgetGuard()
        )
        self.circuit_breaker = ManagerCircuitBreaker(max_retries=max_retries)
        self.workspace_root = workspace_root

    def _recall_memory(self, session_id: str, intent: str) -> dict[str, Any]:
        if not self.tool_registry.has_tool(self.name, "memory_read"):
            return {}
        result = self.use_tool(session_id, "memory_read", keyword=intent)
        return dict(result) if isinstance(result, dict) else {}

    def _record_book(
        self,
        payload: StructuredContextPayload,
        planner: DynamicPlanner,
        status: str,
        summary: str,
        *,
        reason: str = "",
    ) -> None:
        if self.workspace_root is None:
            return
        record_workflow(
            self.workspace_root,
            directive=payload.original_ceo_intent,
            status=status,
            summary=summary,
            plan_markdown=planner.render_markdown(),
            session_id=payload.session_id,
            trace_id=payload.trace_id,
            reason=reason,
        )

    def _log_artifact(
        self, payload: StructuredContextPayload, result: dict[str, Any]
    ) -> dict[str, Any]:
        if not self.tool_registry.has_tool(self.name, "artifact_logger"):
            return {}
        return dict(
            self.use_tool(
                payload.session_id,
                "artifact_logger",
                task_id=payload.session_id,
                author_agent=self.name,
                artifact_type="workflow_result",
                summary=f"Completed '{payload.original_ceo_intent}'",
                content=str(result.get("code", "")),
                workspace_root=str(self.workspace_root) if self.workspace_root else "",
            )
        )

    def _run_traced(
        self, payload: StructuredContextPayload, agent: str, op: str, fn: Callable[[], T]
    ) -> T:
        if self.tracer is None:
            return fn()
        with self.tracer.span(payload.trace_id, payload.session_id, agent, op):
            return fn()

    def _sync_step(self, planner: DynamicPlanner, session_id: str, step_id: str) -> None:
        if self.store is None:
            return
        for s in planner.steps:
            if s.step_id == step_id:
                self.store.upsert_task(
                    task_id=f"{session_id}:{s.step_id}",
                    session_id=session_id,
                    assigned_agent=s.assigned_agent,
                    description=s.description,
                    state=s.status,
                    blocked_reason=s.blocked_reason,
                    done_when=[
                        {"criterion": d.criterion, "verified": d.verified} for d in s.done_when
                    ],
                )

    def _block_and_escalate(
        self,
        planner: DynamicPlanner,
        payload: StructuredContextPayload,
        step_id: str,
        reason: str,
    ) -> dict[str, Any]:
        planner.mark_status(step_id, "Blocked", blocked_reason=reason, notes=reason)
        self._sync_step(planner, payload.session_id, step_id)
        self._record_book(payload, planner, "ESCALATED_TO_CEO", reason, reason=reason)
        return {
            "status": "ESCALATED_TO_CEO",
            "trace_id": payload.trace_id,
            "reason": reason,
            "plan_markdown": planner.render_markdown(),
        }

    def _guard_step(
        self,
        loop_guard: LoopGuard,
        planner: DynamicPlanner,
        payload: StructuredContextPayload,
        step_id: str,
        signature: str,
    ) -> dict[str, Any] | None:
        """Record a loop signature; convert LoopGuard trips into CEO escalation."""
        try:
            loop_guard.record_step(signature)
        except RuntimeError as exc:
            return self._block_and_escalate(planner, payload, step_id, str(exc))
        return None

    def run_workflow(self, payload: StructuredContextPayload, log_path: str) -> dict[str, Any]:
        payload.validate_for_handoff()
        loop_guard = LoopGuard(max_iterations=10, max_repeats=3)
        planner = DynamicPlanner(payload.session_id, payload.approved_directive)
        stm = ShortTermMemory(payload.session_id, storage_dir=self.short_term_dir)
        memory_recall = self._recall_memory(payload.session_id, payload.original_ceo_intent)

        planner.add_step("1", "researcher", "Root Cause ရှာဖွေရန်", done_when=["Log matched"])
        planner.add_step(
            "2",
            "coder",
            "TDD Fix (Red -> Green) စမ်းသပ်ရန်",
            done_when=["RED: failing test observed", "GREEN: tests & sandbox passed"],
            tdd_required=True,
        )
        planner.add_step("3", "reviewer", "AST Review စစ်ဆေးရန်", done_when=["AST approved"])

        # Step 1: Research
        guard = self._guard_step(loop_guard, planner, payload, "1", "stage:1:research")
        if guard is not None:
            return guard
        planner.mark_status("1", "In Progress")
        self._sync_step(planner, payload.session_id, "1")
        try:
            self.budget_guard.check_budget(payload.session_id)
            s1 = self._run_traced(
                payload,
                "researcher",
                "investigate",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.researcher.investigate(
                        payload.session_id, log_path, "timeout", fb
                    ),
                    lambda out: ValidationResult(bool(out.get("found")), "Log not found"),
                ),
            )
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "1", str(exc))
        if not s1.success:
            return self._block_and_escalate(planner, payload, "1", s1.escalation_reason)
        planner.verify_all_done_when("1")
        planner.mark_status("1", "Done", output=s1.result)
        self._sync_step(planner, payload.session_id, "1")
        stm.set_step_output("1", s1.result)

        # Step 2: Code
        guard = self._guard_step(loop_guard, planner, payload, "2", "stage:2:code")
        if guard is not None:
            return guard
        planner.mark_status("2", "In Progress")
        self._sync_step(planner, payload.session_id, "2")
        try:
            self.budget_guard.check_budget(payload.session_id)
            s2 = self._run_traced(
                payload,
                "coder",
                "draft_and_test",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.coder.draft_and_test_fix(
                        payload.session_id, s1.result, fb
                    ),
                    lambda out: ValidationResult(
                        bool(out.get("test_result", {}).get("passed")), "Test failed"
                    ),
                ),
            )
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "2", str(exc))
        if not s2.success:
            return self._block_and_escalate(planner, payload, "2", s2.escalation_reason)
        tdd_info = s2.result.get("tdd_cycle", {}) if isinstance(s2.result, dict) else {}
        if not (tdd_info.get("red_verified") and tdd_info.get("green_verified")):
            return self._block_and_escalate(
                planner, payload, "2", "TDD Gate failed: RED and GREEN phases required."
            )
        planner.record_tdd_phase("2", "red", test_passed=False)
        planner.record_tdd_phase("2", "green", test_passed=True)
        planner.verify_all_done_when("2")
        planner.mark_status("2", "In Review", output=s2.result)
        planner.mark_status("2", "Done", output=s2.result)
        self._sync_step(planner, payload.session_id, "2")
        stm.set_step_output("2", s2.result)

        # Step 3: Review
        guard = self._guard_step(loop_guard, planner, payload, "3", "stage:3:review")
        if guard is not None:
            return guard
        planner.mark_status("3", "In Progress")
        self._sync_step(planner, payload.session_id, "3")
        try:
            self.budget_guard.check_budget(payload.session_id)
            s3 = self._run_traced(
                payload,
                "reviewer",
                "review_code",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.reviewer.review_code(
                        payload.session_id, s2.result["code"], fb
                    ),
                    lambda out: ValidationResult(
                        bool(out.get("approved")), f"Issues: {out.get('issues')}"
                    ),
                ),
            )
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "3", str(exc))
        if not s3.success:
            return self._block_and_escalate(planner, payload, "3", s3.escalation_reason)
        planner.verify_all_done_when("3")
        planner.mark_status("3", "Done", output=s3.result)
        self._sync_step(planner, payload.session_id, "3")
        stm.set_step_output("3", s3.result)

        payload.validate_for_handoff()
        memory_write_result = self.use_tool(
            payload.session_id,
            "memory_write",
            topic=payload.original_ceo_intent,
            summary=f"Verified '{payload.original_ceo_intent}' (trace={payload.trace_id})",
            tags=["ceo_approved"],
            ceo_approved=True,
        )
        artifact_result = self._log_artifact(payload, s2.result)
        recall_count = len(memory_recall.get("episodes") or []) + len(
            memory_recall.get("semantic_hits") or []
        )
        ceo_summary = (
            f"[Workflow ပြီးစီးပါပြီ | Trace: {payload.trace_id}] "
            f"'{payload.original_ceo_intent}' အတွက် Research→Code→Review အားလုံး "
            f"Done-When စစ်ဆေးမှု အောင်မြင်ပါသည်။ "
            f"Memory recall: {recall_count} prior item(s)."
        )
        self._record_book(payload, planner, "COMPLETED_WORKFLOW", ceo_summary)
        return {
            "status": "COMPLETED_WORKFLOW",
            "session_id": payload.session_id,
            "trace_id": payload.trace_id,
            "ceo_summary": ceo_summary,
            "plan_markdown": planner.render_markdown(),
            "memory_recall": memory_recall,
            "memory_write": memory_write_result,
            "artifact": artifact_result,
        }

    async def run_workflow_async(
        self, payload: StructuredContextPayload, log_path: str
    ) -> dict[str, Any]:
        payload.validate_for_handoff()
        loop_guard = LoopGuard(max_iterations=10, max_repeats=3)
        planner = DynamicPlanner(payload.session_id, payload.approved_directive)
        stm = ShortTermMemory(payload.session_id, storage_dir=self.short_term_dir)
        executor = AsyncStaffExecutor(max_concurrency=4)
        memory_recall = self._recall_memory(payload.session_id, payload.original_ceo_intent)

        planner.add_step("1", "researcher+devops", "Parallel diagnostics", done_when=["Logs found"])
        planner.add_step(
            "2",
            "coder",
            "TDD Draft & test fix",
            done_when=["RED: failing test observed", "GREEN: tests & sandbox passed"],
            tdd_required=True,
        )
        planner.add_step("3", "reviewer", "AST review", done_when=["AST approved"])

        guard = self._guard_step(loop_guard, planner, payload, "1", "async_stage:1:research")
        if guard is not None:
            return guard
        planner.mark_status("1", "In Progress")
        try:
            self.budget_guard.check_budget(payload.session_id)
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "1", str(exc))

        def _gated_researcher() -> CircuitBreakerOutcome:
            return self._run_traced(
                payload,
                "researcher",
                "investigate_async",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.researcher.investigate(
                        payload.session_id, log_path, "timeout", fb
                    ),
                    lambda out: ValidationResult(bool(out.get("found")), "Log not found"),
                ),
            )

        diag_tasks: list[tuple[str, Callable[[], Awaitable[Any]]]] = [
            ("researcher", lambda: asyncio.to_thread(_gated_researcher)),
        ]
        if self.staff.devops is not None:
            devops = self.staff.devops

            def _gated_devops() -> CircuitBreakerOutcome:
                return self._run_traced(
                    payload,
                    "devops",
                    "check_service_logs_async",
                    lambda: self.circuit_breaker.execute_with_gate(
                        lambda _fb: devops.check_service_logs(
                            payload.session_id, log_path, "error"
                        ),
                        lambda out: ValidationResult(bool(out.get("found")), "Service log missing"),
                    ),
                )

            diag_tasks.append(("devops", lambda: asyncio.to_thread(_gated_devops)))

        diag_results = await executor.run_parallel(diag_tasks)
        res_outcome: CircuitBreakerOutcome = diag_results["researcher"]
        if not res_outcome.success:
            return self._block_and_escalate(planner, payload, "1", res_outcome.escalation_reason)
        planner.verify_all_done_when("1")
        planner.mark_status("1", "Done", output=res_outcome.result)
        stm.set_step_output("1", res_outcome.result)

        guard = self._guard_step(loop_guard, planner, payload, "2", "async_stage:2:code")
        if guard is not None:
            return guard
        planner.mark_status("2", "In Progress")
        try:
            self.budget_guard.check_budget(payload.session_id)
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "2", str(exc))
        s2: CircuitBreakerOutcome = await asyncio.to_thread(
            lambda: self._run_traced(
                payload,
                "coder",
                "draft_and_test_async",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.coder.draft_and_test_fix(
                        payload.session_id, res_outcome.result, fb
                    ),
                    lambda out: ValidationResult(
                        bool(out.get("test_result", {}).get("passed")), "Test failed"
                    ),
                ),
            )
        )
        if not s2.success:
            return self._block_and_escalate(planner, payload, "2", s2.escalation_reason)
        tdd_info = s2.result.get("tdd_cycle", {}) if isinstance(s2.result, dict) else {}
        if not (tdd_info.get("red_verified") and tdd_info.get("green_verified")):
            return self._block_and_escalate(
                planner, payload, "2", "TDD Gate failed: RED and GREEN phases required."
            )
        planner.record_tdd_phase("2", "red", test_passed=False)
        planner.record_tdd_phase("2", "green", test_passed=True)
        planner.verify_all_done_when("2")
        planner.mark_status("2", "Done", output=s2.result)
        stm.set_step_output("2", s2.result)

        guard = self._guard_step(loop_guard, planner, payload, "3", "async_stage:3:review")
        if guard is not None:
            return guard
        planner.mark_status("3", "In Progress")
        try:
            self.budget_guard.check_budget(payload.session_id)
        except BudgetExceededError as exc:
            return self._block_and_escalate(planner, payload, "3", str(exc))
        s3: CircuitBreakerOutcome = await asyncio.to_thread(
            lambda: self._run_traced(
                payload,
                "reviewer",
                "review_code_async",
                lambda: self.circuit_breaker.execute_with_gate(
                    lambda fb: self.staff.reviewer.review_code(
                        payload.session_id, s2.result["code"], fb
                    ),
                    lambda out: ValidationResult(
                        bool(out.get("approved")), f"Issues: {out.get('issues')}"
                    ),
                ),
            )
        )
        if not s3.success:
            return self._block_and_escalate(planner, payload, "3", s3.escalation_reason)
        planner.verify_all_done_when("3")
        planner.mark_status("3", "Done", output=s3.result)
        stm.set_step_output("3", s3.result)

        payload.validate_for_handoff()
        memory_write_result = self.use_tool(
            payload.session_id,
            "memory_write",
            topic=payload.original_ceo_intent,
            summary=f"Async verified '{payload.original_ceo_intent}' (trace={payload.trace_id})",
            tags=["ceo_approved", "async"],
            ceo_approved=True,
        )
        artifact_result = self._log_artifact(payload, s2.result)
        self._record_book(payload, planner, "COMPLETED_ASYNC", "Async workflow completed.")
        return {
            "status": "COMPLETED_ASYNC",
            "session_id": payload.session_id,
            "trace_id": payload.trace_id,
            "plan_markdown": planner.render_markdown(),
            "memory_recall": memory_recall,
            "memory_write": memory_write_result,
            "artifact": artifact_result,
        }
