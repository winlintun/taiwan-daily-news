#!/usr/bin/env python3
"""
P2 Benchmark Evaluation Runner (`evals/run.py`)
===============================================
Runs structured evaluation cases from `evals/cases/*.json` across:
- `guardrail_gate` autosuggestion quality
- `ui_review` frontend discipline quality
- `code_review` security AST accuracy & `CoderAgent` TDD/Frontend skill injection
- `deep_research` multi-source cross-verification & citation quality

Exits 0 if `overall_score >= --min-score`, else 1 (CI/CD quality gate).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from agents.staff.coder.agent import CoderAgent
from guardrail_gate import suggest_pgs_context
from harness.persistence.audit_logger import AuditLogger
from tools.code_review_tool import code_review
from tools.deep_research_tool import make_deep_research_tool
from tools.registry import ToolRegistry
from tools.ui_review_tool import ui_review


def evaluate_case(case: dict[str, Any], project_root: Path) -> dict[str, Any]:
    suite = str(case.get("suite", ""))
    case_id = str(case.get("id", "unknown"))
    passed = False
    detail = ""

    if suite == "autosuggest":
        out = suggest_pgs_context(
            str(case["title"]),
            use_agent_cli=False,
        )
        ok_src = str(out.get("_source", "")).startswith(str(case["expect_source_prefix"]))
        ok_goal = str(case["expect_goal_contains"]).lower() in str(out.get("goal", "")).lower()
        ok_keys = all(bool(str(out.get(k, "")).strip()) for k in ("goal_q", "problem_q", "user", "metric"))
        passed = ok_src and ok_goal and ok_keys
        detail = f"source={out.get('_source')}"
    elif suite == "ui_review":
        out = ui_review(str(case["code"]))
        ok_app = bool(out.get("approved")) is bool(case["expect_approved"])
        kw = str(case.get("expect_issue_keyword", "")).lower()
        ok_kw = True if not kw else any(kw in str(i).lower() for i in out.get("issues", []))
        passed = ok_app and ok_kw
        detail = f"approved={out.get('approved')} issues={len(out.get('issues', []))}"
    elif suite == "code_review":
        out = code_review(str(case["code"]))
        passed = bool(out.get("approved")) is bool(case["expect_approved"])
        detail = f"approved={out.get('approved')} issues={out.get('issue_count')}"
    elif suite == "coder_prompt":
        reg = ToolRegistry(AuditLogger(project_root / "logs"))
        coder = CoderAgent(reg)
        prompt = coder.build_contextual_prompt(str(case["directive"]))
        has_tdd = "tdd-workflow" in prompt.lower() or "red phase" in prompt.lower()
        has_fe = "frontend-design" in prompt.lower() or "font families" in prompt.lower()
        passed = (has_tdd is bool(case["expect_tdd_skill"])) and (
            has_fe is bool(case["expect_frontend_skill"])
        )
        detail = f"tdd={has_tdd} frontend={has_fe}"
    elif suite == "deep_research":
        tool = make_deep_research_tool(
            lambda q, k=2: {
                "results": [
                    {"title": f"DocA-{q[:8]}", "url": "https://a.example", "snippet": "Fact A"},
                    {"title": f"DocB-{q[:8]}", "url": "https://b.example", "snippet": "Fact B"},
                ]
            }
        )
        out = tool(str(case["query"]), min_sources=int(case.get("min_sources", 2)))
        ok_cv = bool(out.get("cross_verified")) is bool(case["expect_cross_verified"])
        ok_cit = str(case["expect_citation_token"]) in str(out.get("report_markdown", ""))
        passed = ok_cv and ok_cit
        detail = f"sources={out.get('source_count')} cross_verified={out.get('cross_verified')}"
    else:
        detail = f"Unknown suite: {suite}"

    return {"id": case_id, "suite": suite, "passed": passed, "score": 1.0 if passed else 0.0, "detail": detail}


def run_eval_suite(project_root: Path | None = None) -> dict[str, Any]:
    root = (project_root or ROOT_DIR).resolve()
    cases_dir = root / "evals" / "cases"
    results: list[dict[str, Any]] = []
    for path in sorted(cases_dir.glob("*.json")):
        loaded = json.loads(path.read_text(encoding="utf-8"))
        for case in loaded:
            results.append(evaluate_case(case, root))
    total = len(results)
    passed_cnt = sum(1 for r in results if r["passed"])
    overall = round(passed_cnt / total, 4) if total else 0.0
    return {
        "total": total,
        "passed": passed_cnt,
        "failed": total - passed_cnt,
        "overall_score": overall,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Personal AI Workforce P2 Evaluation Suite")
    parser.add_argument("--min-score", type=float, default=0.85)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    summary = run_eval_suite(ROOT_DIR)
    if args.as_json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print("=== Personal AI Workforce — P2 Benchmark Evaluation Suite ===")
        for r in summary["results"]:
            mark = "PASS" if r["passed"] else "FAIL"
            print(f"  [{mark}] ({r['suite']:<13}) {r['id']} — {r['detail']}")
        print(
            f"Overall Score: {summary['overall_score']:.2%} "
            f"({summary['passed']}/{summary['total']}) | Min Required: {args.min_score:.2%}"
        )
    return 0 if summary["overall_score"] >= args.min_score else 1


if __name__ == "__main__":
    raise SystemExit(main())
