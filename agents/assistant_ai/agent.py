"""Assistant AI (Tier 1 Orchestrator / Chief of Staff / Gatekeeper)."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agents.base_agent import BaseAgent
from harness.agent_assets import detect_skill_status_for_intent
from harness.context_payload import StructuredContextPayload
from harness.observability.tracer import ObservabilityTracer
from harness.persistence.audit_logger import AuditLogger
from llm.client import LLMClient
from tools.registry import ToolRegistry

_DOMAIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "bugfix",
        re.compile(r"\b(fix|bug|error|debug|issue|crash|timeout|fail|exception)\b", re.IGNORECASE),
    ),
    (
        "frontend",
        re.compile(
            r"\b(ui|ux|frontend|html|css|react|vue|dashboard|layout|page|screen)\b", re.IGNORECASE
        ),
    ),
    (
        "backend",
        re.compile(
            r"\b(api|backend|endpoint|database|db|sql|sqlite|postgres|schema|server)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "agent",
        re.compile(
            r"\b(agent|bot|mcp|llm|ai|workflow|automation|prompt|orchestrat)\b", re.IGNORECASE
        ),
    ),
    (
        "research",
        re.compile(
            r"\b(research|study|compare|analyze|investigate|learn|explain|docs)\b", re.IGNORECASE
        ),
    ),
    (
        "devops",
        re.compile(
            r"\b(docker|ci|cd|deploy|security|audit|pipeline|linux|nginx|container)\b",
            re.IGNORECASE,
        ),
    ),
)


class AssistantAI(BaseAgent):
    def __init__(
        self,
        tool_registry: ToolRegistry,
        audit_logger: AuditLogger,
        llm_client: LLMClient | None = None,
        tracer: ObservabilityTracer | None = None,
    ) -> None:
        super().__init__(
            "assistant_ai",
            "Chief of Staff",
            Path(__file__).parent / "system_prompt.md",
            tool_registry,
            tier=1,
            llm_client=llm_client,
            tracer=tracer,
        )
        self.audit_logger = audit_logger

    def classify_intent(self, raw_ceo_intent: str) -> str:
        """Classify CEO intent into a task domain so questions match what the CEO needs."""
        text = (raw_ceo_intent or "").strip()
        if not text:
            return "general"
        for domain, pattern in _DOMAIN_PATTERNS:
            if pattern.search(text):
                return domain
        return "general"

    def generate_clarifying_questions(self, raw_ceo_intent: str) -> list[str]:
        """Generate 2-3 targeted clarifying questions for ANY CEO task domain."""
        intent = (raw_ceo_intent or "").strip()
        if not intent:
            return [
                "CEO အနေနဲ့ အခု ဘယ်အလုပ်/ပြဿနာကို အဓိက လုပ်ဆောင်စေချင်ပါသလဲ? (What do you need help with?)",
                "ဒီအလုပ်ပြီးသွားရင် ဘယ်လိုရလဒ်မျိုး အတိအကျ လိုချင်ပါသလဲ? (Expected outcome)",
                "မထိရ/မပြောင်းလဲရမည့် File သို့မဟုတ် ကန့်သတ်ချက်များ ရှိပါသလား? (Constraints)",
            ]

        domain = self.classify_intent(intent)
        q_goal = (
            f"'{intent}' နဲ့ပတ်သက်ပြီး CEO အဓိက လိုချင်တဲ့ ရလဒ် (Goal / 目標) က ဘာလဲ?"
        )
        domain_questions: dict[str, str] = {
            "bugfix": (
                "လက်ရှိ ဘယ် Error Message / Log သို့မဟုတ် ဘယ်အဆင့်မှာ ပြဿနာတက်နေတာလဲ? "
                "(Error symptoms & reproduction steps)"
            ),
            "backend": (
                "ဘယ် API Endpoint, Service သို့မဟုတ် Database/Data Flow ကို "
                "တည်ဆောက်/ပြင်ဆင်ရမလဲ? (Target API / Schema scope)"
            ),
            "agent": (
                "ဒီ AI/Automation workflow က ဘယ်အလုပ်ကို အလိုအလျောက် လုပ်ပေးရမှာဖြစ်ပြီး "
                "ဘယ်အဆင့်မှာ CEO Approval လိုမလဲ?"
            ),
            "research": (
                "ဘယ်အကြောင်းအရာကို ဘယ်လောက်အသေးစိတ် (ဥပမာ- အနှစ်ချုပ် / နှိုင်းယှဉ်ချက် / "
                "ကိုးကားချက်) ရှာဖွေတင်ပြပေးရမလဲ?"
            ),
            "devops": (
                "ဘယ် Environment, Docker/CI Pipeline သို့မဟုတ် Security စည်းမျဉ်းကို "
                "စစ်ဆေး/ပြင်ဆင်ရမလဲ?"
            ),
            "frontend": (
                "UI/Frontend အတွက် Data Workspace (no hero banner) လား၊ "
                "Marketing Page (bold hero) လား — ဘယ် Screen/Interaction တွေ အဓိကလိုမလဲ?"
            ),
            "general": (
                "ဘယ် File / System / အပိုင်းတွေ အကျုံးဝင်ပြီး CEO ဆိုလိုတဲ့ "
                "အသေးစိတ် လိုအပ်ချက် (Scope / 需求範圍) က ဘာတွေလဲ?"
            ),
        }
        q_constraints = (
            "မထိရ/မပြောင်းလဲရမည့် ကန့်သတ်ချက်များ (Constraints / 限制條件 — ဥပမာ Production DB) "
            "ရှိပါသလား?"
        )
        return [q_goal, domain_questions[domain], q_constraints]

    def clarify_with_ceo(
        self,
        raw_ceo_intent: str,
        *,
        input_fn: Callable[[str], str] = input,
    ) -> dict[str, str]:
        """Interactively ask the CEO clarifying questions and return non-empty answers."""
        questions = self.generate_clarifying_questions(raw_ceo_intent)
        domain = self.classify_intent(raw_ceo_intent)
        print(f"\n[Assistant AI] CEO ၏ ရည်ရွယ်ချက်ကို ရှင်းလင်းစေရန် မေးမြန်းခြင်း (Domain: {domain})")
        print("  (မဖြေလိုပါက Enter နှိပ်၍ ကျော်နိုင်ပါသည်)")
        answers: dict[str, str] = {}
        for idx, question in enumerate(questions, start=1):
            print(f"  Q{idx}: {question}")
            try:
                reply = input_fn("  CEO > ").strip()
            except EOFError:
                reply = ""
            if reply:
                answers[question] = reply
        return answers

    def check_skills_for_intent(
        self,
        raw_ceo_intent: str,
        *,
        project_root: Path | None = None,
        workspace_root: Path | None = None,
    ) -> dict[str, Any]:
        """Auto-detect installed vs missing skills for the CEO's intent and report status."""
        wf_root = (project_root or Path(__file__).resolve().parents[2]).resolve()
        return detect_skill_status_for_intent(
            wf_root, raw_ceo_intent, workspace_root=workspace_root
        )

    def draft_directive(
        self,
        raw_ceo_intent: str,
        default_constraints: list[str] | None = None,
        *,
        clarifications: dict[str, str] | None = None,
        project_root: Path | None = None,
        workspace_root: Path | None = None,
    ) -> StructuredContextPayload:
        constraints = (
            list(default_constraints)
            if default_constraints is not None
            else ["Production Database Schema ကို မပြောင်းလဲရ။"]
        )
        clean_clarifications = {
            str(q).strip(): str(a).strip()
            for q, a in (clarifications or {}).items()
            if str(a).strip()
        }
        clarification_lines = [f"- {q} => {a}" for q, a in clean_clarifications.items()]
        directive_text = f"Investigate '{raw_ceo_intent}'"
        if clarification_lines:
            directive_text = (
                f"{directive_text}\nCEO Clarifications:\n" + "\n".join(clarification_lines)
            )
        skills_status = self.check_skills_for_intent(
            raw_ceo_intent, project_root=project_root, workspace_root=workspace_root
        )
        payload = StructuredContextPayload(
            original_ceo_intent=raw_ceo_intent,
            approved_directive=directive_text,
            constraints=constraints,
            context_notes={"skills_status": skills_status},
        )
        if self.llm_client is not None:
            prompt = f"Refine CEO intent: {raw_ceo_intent}"
            if clarification_lines:
                prompt += "\nCEO Clarifications:\n" + "\n".join(clarification_lines)
            resp = self.ask_llm(
                prompt,
                trace_id=payload.trace_id,
                session_id=payload.session_id,
            )
            refined = resp.content
            if clarification_lines and not any(
                ans in refined for ans in clean_clarifications.values()
            ):
                refined = f"{refined}\nCEO Clarifications:\n" + "\n".join(clarification_lines)
            payload.approved_directive = refined
        return payload

    def interactive_intake(
        self,
        raw_ceo_intent: str = "",
        *,
        default_intent: str = "",
        default_constraints: list[str] | None = None,
        project_root: Path | None = None,
        workspace_root: Path | None = None,
        input_fn: Callable[[str], str] = input,
    ) -> StructuredContextPayload:
        """Full interactive CEO intake: ask intent -> detect skills -> clarify -> draft -> approve."""
        intent = raw_ceo_intent.strip()
        if not intent:
            hint = f" [Enter = '{default_intent}']" if default_intent else ""
            print(f"\n[Assistant AI] မင်္ဂလာပါ CEO! ဘာလုပ်ဆောင်ပေးရမလဲ?{hint}")
            try:
                intent = input_fn("  CEO Intent > ").strip()
            except EOFError:
                intent = ""
            if not intent:
                intent = default_intent or "General workspace assistance"

        skills_status = self.check_skills_for_intent(
            intent, project_root=project_root, workspace_root=workspace_root
        )
        print(f"\n{skills_status['summary_message']}")

        clarifications = self.clarify_with_ceo(intent, input_fn=input_fn)
        payload = self.draft_directive(
            intent,
            default_constraints=default_constraints,
            clarifications=clarifications,
            project_root=project_root,
            workspace_root=workspace_root,
        )
        print("\n[Assistant AI] ရှင်းလင်းအတည်ပြုပြီး Directive မူကြမ်း:")
        print(f"  Original Intent : {payload.original_ceo_intent}")
        print(f"  Draft Directive : {payload.approved_directive}")
        print(f"  Constraints     : {', '.join(payload.constraints)}")
        try:
            decision = input_fn("  Manager AI ထံ ပေးပို့ရန် Approve ပြုလုပ်မလား? [y/N]: ").strip().lower()
        except EOFError:
            decision = "n"
        approved = decision in {"y", "yes"}
        return self.record_ceo_approval(
            payload,
            approved=approved,
            approval_source="interactive_ceo" if approved else "interactive_ceo_rejected",
        )

    def record_ceo_approval(
        self,
        payload: StructuredContextPayload,
        approved: bool,
        extra_constraints: list[str] | None = None,
        *,
        approval_source: str = "explicit_ceo",
    ) -> StructuredContextPayload:
        if approved:
            payload.approve(extra_constraints=extra_constraints, approval_source=approval_source)
            self.audit_logger.log_decision(
                payload.session_id, "CEO", "APPROVED", f"source={approval_source}"
            )
        else:
            payload.revoke_approval()
            self.audit_logger.log_decision(
                payload.session_id, "CEO", "REJECTED", "CEO rejected directive"
            )
        return payload
