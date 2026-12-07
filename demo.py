#!/usr/bin/env python3
"""
Personal AI Workforce v16 — Workflow Runner (`demo.py`)
Uses hardened `docker_python_runner` exclusively (removed insecure `_demo_only_python_runner`).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from agents.assistant_ai.agent import AssistantAI
from agents.manager_ai.agent import ManagerAI
from agents.protocols import StaffRoster
from agents.staff.coder.agent import CoderAgent
from agents.staff.devops.agent import DevOpsAgent
from agents.staff.researcher.agent import ResearcherAgent
from agents.staff.reviewer.agent import ReviewerAgent
from agents.staff.security_auditor.agent import SecurityAuditorAgent
from agents.staff.writer_tutor.agent import WriterTutorAgent
from harness.budget import BudgetGuard
from harness.memory.sqlite_store import SQLiteWorkforceStore
from harness.memory.workspace_memory import open_workspace_memory
from harness.observability.tracer import ObservabilityTracer
from harness.persistence.audit_logger import AuditLogger
from llm.client import LLMClient, ProviderSpec
from tools.artifact_logger_tool import make_artifact_logger_tool
from tools.code_review_tool import code_review
from tools.docker_python_runner_tool import docker_python_runner
from tools.hybrid_rag_tool import make_hybrid_rag_tool
from tools.language_profile_tool import make_language_profile_tool
from tools.log_reader_tool import make_log_reader_tool
from tools.memory_access_tool import make_memory_read_tool, make_memory_write_tool
from tools.pytest_runner_tool import make_pytest_runner_tool
from tools.rag_retrieval_tool import make_rag_retrieval_tool
from tools.registry import ToolRegistry
from tools.web_search_tool import web_search


def build_demo_workforce(
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    docker_runner_fn: Callable[..., dict[str, Any]] | None = None,
    pytest_runner_fn: Callable[..., dict[str, Any]] | None = None,
) -> tuple[AssistantAI, ManagerAI, ObservabilityTracer]:
    root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else root
    audit_logger = AuditLogger(root / "logs")
    budget_guard = BudgetGuard()
    tracer = ObservabilityTracer(root / "logs", budget_guard=budget_guard)
    _mem_ctx, ltm, vector_store = open_workspace_memory(
        root, ws_root if ws_root != root else None
    )
    store = SQLiteWorkforceStore(root / "logs" / "workforce.db")

    llm_router = LLMClient.with_tier_specs(
        tier1_providers=[ProviderSpec(provider="mock", model="tier1-premium-mock")],
        tier2_providers=[ProviderSpec(provider="mock", model="tier2-budget-mock")],
    )

    registry = ToolRegistry(audit_logger=audit_logger)
    registry.register(
        "web_search",
        web_search,
        description="Search web docs.",
        parameters={"type": "object", "properties": {"query": {"type": "string"}}},
    )
    registry.register(
        "log_reader",
        make_log_reader_tool(allowed_root=root / "logs"),
        description="Read allowed log lines.",
        parameters={"type": "object", "properties": {"log_path": {"type": "string"}}},
    )
    registry.register("rag_retrieval", make_rag_retrieval_tool(allowed_root=root))
    registry.register("hybrid_rag", make_hybrid_rag_tool(allowed_root=root))
    registry.register(
        "docker_python_runner",
        docker_runner_fn or docker_python_runner,
        description="Execute Python inside hardened Docker sandbox.",
        parameters={"type": "object", "properties": {"python_code": {"type": "string"}}},
    )
    registry.register(
        "pytest_runner",
        pytest_runner_fn or make_pytest_runner_tool(allowed_root=root),
        description="Run native pytest suite for TDD RED/GREEN/REFACTOR verification.",
        parameters={
            "type": "object",
            "properties": {
                "test_path": {"type": "string"},
                "k_expr": {"type": "string"},
                "expected_red": {"type": "boolean"},
            },
        },
    )
    from tools.deep_research_tool import make_deep_research_tool
    from tools.ui_review_tool import ui_review

    rag_fn = make_hybrid_rag_tool(allowed_root=root)
    registry.register("code_review", code_review)
    registry.register("ui_review", ui_review)
    registry.register(
        "deep_research",
        make_deep_research_tool(web_search, rag_fn=rag_fn, llm_client=llm_router),
    )
    registry.register("memory_read", make_memory_read_tool(ltm, vector_store))
    registry.register("memory_write", make_memory_write_tool(ltm, vector_store))
    registry.register(
        "artifact_logger", make_artifact_logger_tool(store, default_workspace=root)
    )
    registry.register("get_language_profile", make_language_profile_tool(root))

    staff = StaffRoster(
        researcher=ResearcherAgent(registry, llm_client=llm_router),
        coder=CoderAgent(registry, llm_client=llm_router, demo_mode=False),
        reviewer=ReviewerAgent(registry, llm_client=llm_router),
        writer_tutor=WriterTutorAgent(registry, llm_client=llm_router),
        devops=DevOpsAgent(registry, llm_client=llm_router),
        security_auditor=SecurityAuditorAgent(registry, llm_client=llm_router),
    )
    assistant = AssistantAI(
        tool_registry=registry, audit_logger=audit_logger, llm_client=llm_router, tracer=tracer
    )
    manager = ManagerAI(
        tool_registry=registry,
        staff=staff,
        short_term_dir=root / "memory_store" / "short_term",
        tracer=tracer,
        llm_client=llm_router,
        store=store,
        budget_guard=budget_guard,
        max_retries=2,
        workspace_root=ws_root,
    )
    return assistant, manager, tracer


def run_demo_simulation(
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    interactive: bool = False,
    input_fn: Callable[[str], str] = input,
) -> int:
    assistant, manager, _tracer = build_demo_workforce(
        project_root, workspace_root=workspace_root
    )
    sample_log = project_root / "logs" / "sample_checkout.log"
    sample_log.parent.mkdir(parents=True, exist_ok=True)
    sample_log.write_text(
        "2026-11-27 10:01:02 INFO Checkout started\n"
        "2026-11-27 10:01:08 ERROR 500 Checkout timeout: Stripe API latency spiked 300%\n",
        encoding="utf-8",
    )
    if interactive:
        payload = assistant.interactive_intake(
            default_intent="Fix the checkout bug.",
            input_fn=input_fn,
        )
        if not payload.ceo_approved:
            print("[Assistant AI] CEO မှ Approve မပြုလုပ်သောကြောင့် Workflow ကို ရပ်တန့်လိုက်ပါသည်။")
            return 0
    else:
        payload = assistant.draft_directive("Fix the checkout bug.")
        assistant.record_ceo_approval(
            payload, approved=True, approval_source="demo_auto_approve"
        )
    result = manager.run_workflow(payload, log_path=str(sample_log))
    print(result.get("ceo_summary", result.get("reason")))
    print(result["plan_markdown"])
    return 0


if __name__ == "__main__":
    import sys

    is_interactive = sys.stdin.isatty() and "--non-interactive" not in sys.argv
    raise SystemExit(
        run_demo_simulation(Path(__file__).parent.resolve(), interactive=is_interactive)
    )
