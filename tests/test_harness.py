"""Comprehensive Unit Tests for Personal AI Workforce v16."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from api.dashboard import (
    read_jsonl_for_session,
    summarize_session_costs,
    verify_dashboard_token,
)
from demo import build_demo_workforce
from harness.circuit_breaker import ManagerCircuitBreaker
from harness.context_payload import StructuredContextPayload
from harness.hitl.approval_adapter import request_cli_approval
from harness.memory.auto_consolidation import AutoConsolidator
from harness.memory.long_term import LongTermMemory
from harness.memory.short_term import ShortTermMemory
from harness.memory.vector_store import InMemoryCosineVectorStore
from harness.memory.workspace_memory import (
    format_memory_snapshot_markdown,
    open_workspace_memory,
    resolve_workspace_memory,
)
from harness.observability.tracer import ObservabilityTracer
from harness.persistence.audit_logger import AuditLogger
from harness.project_book import ensure_project_book, record_workflow
from harness.project_bootstrap import bootstrap_project
from launcher import AGENT_PROFILES, launch_agent, prepare_context_injection, prepare_filtered_env
from llm.client import LLMClient, LLMResponse, ProviderSpec
from tools.code_review_tool import code_review
from tools.docker_python_runner_tool import build_docker_sandbox_cmd
from tools.hybrid_rag_tool import make_hybrid_rag_tool
from tools.log_reader_tool import make_log_reader_tool
from tools.memory_access_tool import make_memory_write_tool
from tools.registry import ToolRegistry

TODO_PROFILE_YAML = (
    'pgs_version: "1.0"\n'
    'owner: "TODO"\n'
    "pre_build_discovery:\n"
    '  goal: "TODO"\n'
    '  problem_statement: "TODO"\n'
    '  target_user: "TODO"\n'
    '  success_metric: "TODO"\n'
    "habits:\n"
    "  context_switching:\n"
    "    wip_limit: 1\n"
    '    active_project: "TODO"\n'
)

FILLED_PROFILE_YAML = (
    'pgs_version: "1.0"\n'
    'owner: "Tester"\n'
    "pre_build_discovery:\n"
    '  goal: "Ship checkout fix"\n'
    '  problem_statement: "Stripe timeouts"\n'
    '  success_metric: "Latency < 500ms"\n'
    "  non_goals:\n"
    '    - "None"\n'
    "habits:\n"
    "  context_switching:\n"
    "    wip_limit: 1\n"
    '    active_project: "Checkout"\n'
    "  diy_tendency:\n"
    "    require_task_tag: true\n"
    "    allowed_tags:\n"
    '      - "DIY"\n'
    '      - "BUY"\n'
    '      - "AGENT"\n'
    '      - "DELEGATE"\n'
    "  perfectionism:\n"
    "    time_box_hours: 2\n"
    "    definition_of_done:\n"
    '      - "Tests pass"\n'
    "  legacy_habits:\n"
    "    code_style_enforced: true\n"
    "  shiny_object:\n"
    "    cooldown_days: 7\n"
    '    parking_lot_file: "ideas/parking_lot.md"\n'
)


class TestPersonalAIWorkforceV13(unittest.TestCase):
    def test_anthropic_and_gemini_header_auth_without_url_key(self) -> None:
        captured: list[tuple[str, dict[str, str]]] = []

        def fake_post(
            url: str, headers: dict[str, str], payload: dict[str, Any], **_kw: Any
        ) -> dict[str, Any]:
            captured.append((url, headers))
            if "anthropic" in url:
                return {
                    "content": [{"text": "Hello from Claude"}],
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                }
            return {
                "candidates": [{"content": {"parts": [{"text": "Hello from Gemini"}]}}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 4},
            }

        os.environ["ANTHROPIC_API_KEY"] = "ant-test-key"
        os.environ["GEMINI_API_KEY"] = "gem-test-key"
        try:
            ant_spec = ProviderSpec("anthropic", "claude-sonnet-5-5")
            c_ant = LLMClient([ant_spec], http_post_fn=fake_post)
            r_ant = c_ant.complete("sys", "hi")
            self.assertEqual(r_ant.content, "Hello from Claude")
            self.assertEqual(captured[0][1]["x-api-key"], "ant-test-key")
            self.assertEqual(captured[0][1]["anthropic-version"], "2023-06-01")

            c_gem = LLMClient([ProviderSpec("gemini", "gemini-4-hydrogen")], http_post_fn=fake_post)
            r_gem = c_gem.complete("sys", "hi")
            self.assertEqual(r_gem.content, "Hello from Gemini")
            self.assertNotIn("key=", captured[1][0])
            self.assertEqual(captured[1][1]["x-goog-api-key"], "gem-test-key")
        finally:
            os.environ.pop("ANTHROPIC_API_KEY", None)
            os.environ.pop("GEMINI_API_KEY", None)

    def test_dynamic_yaml_tier_loading_and_fallback(self) -> None:
        cfg_path = Path(__file__).parent.parent / "config" / "model_tiers.yaml"
        client = LLMClient.from_config(cfg_path)
        self.assertEqual(client.for_agent("assistant_ai").providers[0].provider, "anthropic")
        self.assertEqual(client.for_agent("researcher").providers[0].model, "gemini-3.5-flash-lite")

        fb_client = LLMClient(
            providers=[ProviderSpec("anthropic", "claude"), ProviderSpec("ollama", "qwen2.5:7b")],
            custom_handlers={
                "anthropic": lambda _s, _sys, _u: (_ for _ in ()).throw(ConnectionError("down")),
                "ollama": lambda s, _sys, u: LLMResponse(s.provider, s.model, f"OK:{u}"),
            },
        )
        self.assertEqual(fb_client.complete("sys", "ping").provider, "ollama")

    def test_ast_code_review_catches_bypasses_and_open_write(self) -> None:
        self.assertFalse(code_review("__import__('os').system('id')")["approved"])
        self.assertFalse(code_review("getattr(__builtins__, 'ev' + 'al')('1+1')")["approved"])
        self.assertFalse(code_review("import subprocess\nsubprocess.run(['ls'])")["approved"])
        self.assertFalse(code_review("open('/etc/passwd', 'w').write('x')")["approved"])
        self.assertFalse(code_review("builtins.open('/tmp/x', 'w')")["approved"])
        self.assertFalse(code_review("io.open('/tmp/x', 'a')")["approved"])
        self.assertFalse(code_review("b.open('/tmp/x', mode='w')")["approved"])
        self.assertFalse(code_review("Path('/tmp/x').write_text('hi')")["approved"])
        self.assertFalse(code_review("().__class__.__bases__[0].__subclasses__()")["approved"])
        self.assertFalse(code_review("__builtins__['eval']('1+1')")["approved"])
        clean = "def add(a: int, b: int) -> int:\n    return a + b\n"
        self.assertTrue(code_review(clean)["approved"])

    def test_dotenv_loader_and_automatic_cost_logging(self) -> None:
        from harness.env_loader import load_dotenv_file

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text('TEST_WF_KEY="hello_v8"\n# comment\n', encoding="utf-8")
            os.environ.pop("TEST_WF_KEY", None)
            try:
                self.assertEqual(load_dotenv_file(env_file), 1)
                self.assertEqual(os.environ.get("TEST_WF_KEY"), "hello_v8")
            finally:
                os.environ.pop("TEST_WF_KEY", None)

            assistant, _manager, _tracer = build_demo_workforce(root)
            payload = assistant.draft_directive("Auto cost log test")
            summary = summarize_session_costs(payload.session_id, logs_root=root / "logs")
            self.assertEqual(summary["call_count"], 1)
            self.assertGreater(summary["total_tokens"], 0)

    def test_docker_sandbox_cmd_has_cap_drop_tmpfs_and_name(self) -> None:
        cname, cmd = build_docker_sandbox_cmd("print(1)", runtime="runsc")
        self.assertTrue(cname.startswith("wf_sbx_"))
        self.assertIn("--cap-drop=ALL", cmd)
        self.assertIn("--tmpfs", cmd)
        self.assertIn("/tmp:size=16m,noexec,nosuid,nodev", cmd)
        self.assertIn("--name", cmd)
        self.assertIn("--runtime=runsc", cmd)

    def test_async_workflow_stops_and_escalates_when_researcher_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir(parents=True, exist_ok=True)
            ok_docker = lambda **_kw: {"isolated": True, "passed": True, "stdout": "OK"}
            assistant, manager, _ = build_demo_workforce(root, docker_runner_fn=ok_docker)
            payload = assistant.draft_directive("Missing log test")
            assistant.record_ceo_approval(
                payload, approved=True, approval_source="demo_auto_approve"
            )
            missing = str(root / "logs" / "missing.log")
            res = asyncio.run(manager.run_workflow_async(payload, missing))
            self.assertEqual(res["status"], "ESCALATED_TO_CEO")
            self.assertIn("Blocked", res["plan_markdown"])

    def test_async_workflow_succeeds_with_valid_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "logs").mkdir(parents=True, exist_ok=True)
            sample_log = root / "logs" / "app.log"
            sample_log.write_text("ERROR 500 timeout\n", encoding="utf-8")
            ok_docker = lambda **_kw: {"isolated": True, "passed": True, "stdout": "OK"}
            assistant, manager, _ = build_demo_workforce(root, docker_runner_fn=ok_docker)
            payload = assistant.draft_directive("Async valid test")
            assistant.record_ceo_approval(
                payload, approved=True, approval_source="demo_auto_approve"
            )
            res = asyncio.run(manager.run_workflow_async(payload, str(sample_log)))
            self.assertEqual(res["status"], "COMPLETED_ASYNC")
            trace_file = root / "logs" / "trace_logs" / f"{payload.session_id}.jsonl"
            self.assertTrue(trace_file.exists())
            self.assertTrue(res["memory_write"]["saved"])
            self.assertTrue((root / "project_book" / "10_status_dashboard.md").is_file())
            assert manager.store is not None
            self.assertGreater(len(manager.store.list_artifacts(payload.session_id)), 0)

            payload2 = assistant.draft_directive("Async valid test")
            assistant.record_ceo_approval(payload2, approved=True)
            res2 = asyncio.run(manager.run_workflow_async(payload2, str(sample_log)))
            recall = res2["memory_recall"]
            self.assertTrue(recall["episodes"] or recall["semantic_hits"])

    def test_dashboard_cost_summary_and_token_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tracer = ObservabilityTracer(root / "logs")
            tracer.record_token_cost(
                trace_id="t1",
                session_id="sess_c1",
                agent="assistant_ai",
                provider="anthropic",
                model="claude",
                input_tokens=100,
                output_tokens=50,
                estimated_cost_usd=0.001,
            )
            tracer.record_token_cost(
                trace_id="t1",
                session_id="sess_c1",
                agent="researcher",
                provider="gemini",
                model="flash",
                input_tokens=200,
                output_tokens=100,
                estimated_cost_usd=0.0002,
            )
            summary = summarize_session_costs("sess_c1", logs_root=root / "logs")
            self.assertEqual(summary["total_tokens"], 450)
            self.assertEqual(summary["total_cost_usd"], 0.0012)
            cost_rows = read_jsonl_for_session("cost_logs", "sess_c1", logs_root=root / "logs")
            self.assertEqual(len(cost_rows), 2)

            os.environ["WORKFORCE_DASHBOARD_TOKEN"] = "secret-dash-token"
            try:
                self.assertFalse(verify_dashboard_token(None))
                self.assertFalse(verify_dashboard_token("Bearer wrong"))
                self.assertTrue(verify_dashboard_token("Bearer secret-dash-token"))
            finally:
                os.environ.pop("WORKFORCE_DASHBOARD_TOKEN", None)

    def test_vector_memory_and_auto_consolidator(self) -> None:
        vs = InMemoryCosineVectorStore()
        vs.upsert("d1", "Stripe checkout timeout retry policy")
        vs.upsert("d2", "Mohinga soup recipe")
        self.assertEqual(vs.query("Stripe timeout")[0]["id"], "d1")

        with tempfile.TemporaryDirectory() as tmp:
            ltm = LongTermMemory(Path(tmp) / "ltm.json")
            consolidator = AutoConsolidator(ltm, interval_seconds=60)
            stm = ShortTermMemory("sess_a1")
            stm.set_step_output("1", {"ok": True})
            with self.assertRaises(PermissionError):
                consolidator.enqueue_session(stm, topic="x", ceo_approved=False)
            consolidator.enqueue_session(stm, topic="approved", ceo_approved=True)
            self.assertEqual(consolidator.run_once(), 1)

    def test_launcher_cli_injection_and_env_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# Rules", encoding="utf-8")
            (root / "config").mkdir()
            lp = root / "config" / "language_profile.yaml"
            lp.write_text("primary_language: Burmese", encoding="utf-8")
            mt = root / "config" / "model_tiers.yaml"
            mt.write_text("tier_1_orchestrators: {}", encoding="utf-8")

            ctx = prepare_context_injection(AGENT_PROFILES["agy"], root)
            self.assertTrue(ctx["injected_context_path"].endswith(".agy_context.md"))
            env = prepare_filtered_env(
                AGENT_PROFILES["agy"],
                root,
                ctx,
                source_env={
                    "PATH": "/usr/bin",
                    "GEMINI_API_KEY": "g",
                    "AWS_SECRET_ACCESS_KEY": "LEAK",
                },
            )
            self.assertIn("GEMINI_API_KEY", env)
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertEqual(launch_agent(AGENT_PROFILES["opencode"], root, dry_run=True), 0)
            from launcher import build_launch_plan

            c_plan = build_launch_plan(AGENT_PROFILES["claude"], root)
            self.assertIn("--mcp-config", c_plan["argv"])
            mcp_p = Path(c_plan["ctx_info"]["assets"]["mcp_config_path"])
            self.assertTrue(mcp_p.is_file())
            self.assertIn("mcp_server.py", mcp_p.read_text(encoding="utf-8"))

    def test_security_core_and_project_files(self) -> None:
        project_root = Path(__file__).parent.parent
        self.assertTrue((project_root / ".gitignore").exists())
        self.assertTrue((project_root / "PERSONAL_PROFILE.yaml").exists())
        self.assertTrue((project_root / "skills" / "project-charter" / "SKILL.md").exists())
        self.assertTrue((project_root / "skills" / "pre-flight-checklist" / "SKILL.md").exists())

        payload = StructuredContextPayload("Fix bug", "Check logs")
        with self.assertRaises(PermissionError):
            payload.validate_for_handoff()
        payload.approve()
        payload.approved_directive = "Tampered"
        with self.assertRaises(PermissionError):
            payload.validate_for_handoff()

        with self.assertRaises(ValueError):
            ManagerCircuitBreaker(max_retries=-1)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logger = AuditLogger(root / "logs")
            reg = ToolRegistry(logger, permissions={})
            reg.register("web_search", lambda query: {})
            with self.assertRaises(PermissionError):
                reg.invoke("sess_1", "researcher", "web_search", query="x")

            (root / "secret.txt").write_text("SECRET", encoding="utf-8")
            with self.assertRaises(PermissionError):
                make_log_reader_tool(root / "logs")(str(root / "logs" / ".." / "secret.txt"))

            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("Stripe timeout guide", encoding="utf-8")
            rag_res = make_hybrid_rag_tool(root)("docs", "Stripe")
            self.assertTrue(rag_res["results"][0]["file"].endswith("a.md"))

        p2 = StructuredContextPayload("Fix", "Logs")
        ans = iter(["y"])
        self.assertTrue(request_cli_approval(p2, input_fn=lambda _p: next(ans)).approved)

    def test_pgs_v1_option_b_template_blocks_until_filled(self) -> None:
        from guardrail_gate import GuardrailViolation
        from guardrail_gate import check as check_pgs
        from harness.project_bootstrap import bootstrap_project

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            template_path = base / "template_profile.yaml"
            template_path.write_text(TODO_PROFILE_YAML, encoding="utf-8")
            # Option B: Fresh template PERSONAL_PROFILE.yaml has TODOs and MUST block
            with self.assertRaises(GuardrailViolation):
                check_pgs(template_path)
            with self.assertRaises(GuardrailViolation):
                bootstrap_project(base, base / "new_proj", profile_path=template_path)

            filled_path = base / "PERSONAL_PROFILE.yaml"
            filled_path.write_text(FILLED_PROFILE_YAML, encoding="utf-8")
            res = bootstrap_project(base, base / "new_proj", profile_path=filled_path)
            self.assertTrue(res["pgs_verified"])

        # Interactive ensure_pgs_ready fills TODO template and passes check()
        from guardrail_gate import ensure_pgs_ready

        with tempfile.TemporaryDirectory() as tmp2:
            p_file = Path(tmp2) / "PERSONAL_PROFILE.yaml"
            p_file.write_text(TODO_PROFILE_YAML, encoding="utf-8")
            answers = iter(["winlintun", "MeaningGUI", "Fix UI", "Slow lookup", "", ""])
            out = ensure_pgs_ready(
                p_file, input_fn=lambda _prompt: next(answers), use_agent_cli=False
            )
            self.assertEqual(out["owner"], "winlintun")
            self.assertEqual(out["habits"]["context_switching"]["active_project"], "MeaningGUI")
            self.assertEqual(check_pgs(p_file)["pre_build_discovery"]["goal"], "Fix UI")

    def test_v12_mcp_server_done_when_sqlite_and_docker_only(self) -> None:
        from harness.circuit_breaker import LoopGuard
        from harness.planner import DynamicPlanner
        from mcp_server import WorkforceMCPServer

        project_root = Path(__file__).parent.parent
        # 1. DoneWhen state machine enforces criteria & Blocked reason
        dp = DynamicPlanner("sess_dw", "Test DoneWhen")
        dp.add_step("1", "coder", "Fix bug", done_when=["Unit tests pass"])
        with self.assertRaises(ValueError):
            dp.mark_status("1", "Blocked", blocked_reason="")
        with self.assertRaises(RuntimeError):
            dp.mark_status("1", "Done")
        dp.verify_all_done_when("1")
        dp.mark_status("1", "Done")

        # 2. MCP Server handles tools/list & tools/call
        with tempfile.TemporaryDirectory() as tmp:
            srv = WorkforceMCPServer(project_root, db_path=Path(tmp) / "wf.db")
            raw_resp = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            tools = json.loads(json.dumps(raw_resp["result"]["tools"]))
            tool_names = {t["name"] for t in tools}
            self.assertIn("get_guardrails", tool_names)
            self.assertIn("submit_artifact", tool_names)
            lang = srv.call_tool("get_language_profile")
            self.assertIn("Burmese", lang["primary_language"])
            art = srv.call_tool(
                "submit_artifact",
                {
                    "task_id": "sess_dw:1",
                    "agent_name": "coder",
                    "artifact_type": "code_diff",
                    "summary": "Added retry",
                    "content": "+retry=3",
                    "commit_ref": "abc1234",
                },
            )
            self.assertTrue(art["saved"])
            # Verify live git diff capture in a real temp git repo
            import subprocess as sp

            git_ws = Path(tmp) / "git_ws"
            git_ws.mkdir()
            sp.run(["git", "init"], cwd=git_ws, capture_output=True, check=True)
            sp.run(["git", "config", "user.email", "t@t.local"], cwd=git_ws, check=True)
            sp.run(["git", "config", "user.name", "Tester"], cwd=git_ws, check=True)
            (git_ws / "app.py").write_text("x = 1\n", encoding="utf-8")
            sp.run(["git", "add", "."], cwd=git_ws, check=True)
            sp.run(["git", "commit", "-m", "init"], cwd=git_ws, capture_output=True, check=True)
            (git_ws / "app.py").write_text("x = 2\n", encoding="utf-8")
            art2 = srv.call_tool(
                "mcp__workforce__submit_artifact",
                {
                    "task_id": "sess_dw:2",
                    "agent_name": "coder",
                    "artifact_type": "code_diff",
                    "summary": "Live diff",
                    "workspace_root": str(git_ws),
                },
            )
            self.assertTrue(art2["commit_ref"])
            saved_rows = srv.store.list_artifacts("sess_dw:2")
            self.assertIn("x = 2", saved_rows[0]["content"])

        # 3. Coder uses docker_python_runner exclusively (no _demo_only_python_runner)
        with tempfile.TemporaryDirectory() as tmp:
            ok_docker = lambda **_kw: {"isolated": True, "passed": True, "stdout": "OK"}
            assistant, manager, _ = build_demo_workforce(Path(tmp), docker_runner_fn=ok_docker)
            self.assertFalse(manager.staff.coder.demo_mode)
            res_schemas = manager.tool_registry.export_tool_schemas("researcher")
            self.assertEqual(
                {s["function"]["name"] for s in res_schemas},
                {"web_search", "log_reader", "rag_retrieval", "hybrid_rag", "deep_research"},
            )
            self.assertEqual(assistant.tier, 1)

        # 4. LoopGuard stops repeated actions
        lg = LoopGuard(max_iterations=5, max_repeats=3)
        lg.record_step("a")
        lg.record_step("a")
        with self.assertRaises(RuntimeError):
            lg.record_step("a")

    def test_v16_title_driven_autosuggestion_with_genai_and_fallback(self) -> None:
        from guardrail_gate import (
            _extract_json_suggestion,
            prompt_and_fill_profile,
            suggest_pgs_context,
        )

        raw_gemini = (
            '```json\n'
            '{"goal_q": "Goal (ဘယ် API ပြင်မလဲ?)", '
            '"goal": "Fix Stripe timeout retry", '
            '"problem_q": "Problem (ဘာကြောင့်နှေးတာလဲ?)", '
            '"problem": "Checkout spikes 300%", '
            '"user": "Shoppers", '
            '"metric": "Latency < 500ms"}\n```'
        )
        parsed = _extract_json_suggestion(raw_gemini)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["goal"], "Fix Stripe timeout retry")

        sug_ai = suggest_pgs_context(
            "Checkout Fix",
            ai_suggester=lambda _t, _r: {**parsed, "_source": "google-genai:gemini-3.8-flash"},
        )
        self.assertEqual(sug_ai["_source"], "google-genai:gemini-3.8-flash")
        self.assertEqual(sug_ai["metric"], "Latency < 500ms")

        os.environ.pop("GEMINI_API_KEY", None)
        sug_cli = suggest_pgs_context(
            "Fix Payment API",
            preferred_agent="claude",
            which_fn=lambda cmd: "/usr/bin/claude" if cmd == "claude" else None,
            cli_runner=lambda _argv: raw_gemini,
        )
        self.assertEqual(sug_cli["_source"], "agent-cli:claude")
        self.assertEqual(sug_cli["goal"], "Fix Stripe timeout retry")

        sug_off = suggest_pgs_context("Fix login bug", which_fn=lambda _cmd: None)
        self.assertTrue(sug_off["_source"].startswith("offline-rule"))
        self.assertIn("Fix root cause", sug_off["goal"])

        from launcher import get_installed_agents

        self.assertEqual(get_installed_agents(which_fn=lambda _cmd: None), [])
        only_claude = get_installed_agents(
            which_fn=lambda cmd: "/usr/bin/claude" if cmd == "claude" else None
        )
        self.assertEqual([p.name for p in only_claude], ["claude"])

        with tempfile.TemporaryDirectory() as tmp:
            p_file = Path(tmp) / "PERSONAL_PROFILE.yaml"
            p_file.write_text(TODO_PROFILE_YAML, encoding="utf-8")
            answers = iter(["winlintun", "Fix Payment API", "", "", "", ""])
            filled = prompt_and_fill_profile(
                p_file,
                input_fn=lambda _q: next(answers),
                ai_suggester=lambda _t, _r: {**parsed, "_source": "google-genai:gemini-3.8-flash"},
            )
            self.assertEqual(filled["pre_build_discovery"]["goal"], "Fix Stripe timeout retry")
            self.assertEqual(filled["pre_build_discovery"]["success_metric"], "Latency < 500ms")

    def test_v16_deep_research_ui_review_and_cross_platform_manifests(self) -> None:
        from agents.staff.coder.agent import CoderAgent, should_inject_frontend_skill
        from tools.deep_research_tool import make_deep_research_tool
        from tools.ui_review_tool import ui_review
        from tools.web_search_tool import parse_ddg_lite_html, web_search

        # 1. Live Web Search parser & fallback
        sample_ddg = (
            '<a class="result-link" href="https://docs.python.org">Python Docs</a>'
            '<td class="result-snippet">Official Python 3.12 language reference.</td>'
        )
        parsed_links = parse_ddg_lite_html(sample_ddg)
        self.assertEqual(parsed_links[0]["title"], "Python Docs")
        ws_res = web_search("python", http_get_fn=lambda _u, _h: sample_ddg)
        self.assertEqual(ws_res["mode"], "duckduckgo_lite")

        # 2. Deep Research parallel sub-queries & inline citations
        dr_tool = make_deep_research_tool(
            lambda q, k=2: {
                "results": [
                    {"title": f"SrcA-{q[:10]}", "url": "https://a.example", "snippet": "Fact A"},
                    {"title": f"SrcB-{q[:10]}", "url": "https://b.example", "snippet": "Fact B"},
                ]
            }
        )
        dr_out = dr_tool("SQLite WAL mode", min_sources=2)
        self.assertTrue(dr_out["cross_verified"])
        self.assertGreaterEqual(dr_out["source_count"], 2)
        self.assertIn("[[Source 1:", dr_out["report_markdown"])

        # 3. UI/UX Critique checks (transition: all, filler copy, reduced-motion)
        bad_ui = '<div style="transition: all 0.2s">Seamless elevate experience</div>'
        ux_bad = ui_review(bad_ui)
        self.assertFalse(ux_bad["approved"])
        self.assertTrue(any("transition" in i.lower() for i in ux_bad["issues"]))
        self.assertTrue(any("filler" in i.lower() for i in ux_bad["issues"]))

        good_ui = (
            "<style>.btn{transition:opacity 0.2s}@keyframes fade{from{opacity:0}}"
            "@media (prefers-reduced-motion: reduce){.btn{animation:none}}</style>"
        )
        self.assertTrue(ui_review(good_ui)["approved"])

        # 4. Conditional Frontend Skill Injection & Cross-Platform Plugin Manifests
        self.assertTrue(should_inject_frontend_skill("Build React dashboard UI"))
        self.assertFalse(should_inject_frontend_skill("Optimize PostgreSQL index"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AGENTS.md").write_text("# Rules", encoding="utf-8")
            (root / "config").mkdir()
            (root / "config" / "language_profile.yaml").write_text("x: 1", encoding="utf-8")
            (root / "config" / "model_tiers.yaml").write_text("x: 1", encoding="utf-8")
            (root / "skills" / "frontend-design").mkdir(parents=True)
            (root / "skills" / "frontend-design" / "SKILL.md").write_text(
                "FRONTEND_DESIGN_RULES_ACTIVE", encoding="utf-8"
            )
            (root / "agents" / "staff" / "coder").mkdir(parents=True)
            (root / "agents" / "staff" / "coder" / "system_prompt.md").write_text(
                "# Coder", encoding="utf-8"
            )

            reg = ToolRegistry(AuditLogger(root / "logs"))
            coder = CoderAgent(reg)
            coder.prompt_path = root / "agents" / "staff" / "coder" / "system_prompt.md"
            self.assertIn(
                "FRONTEND_DESIGN_RULES_ACTIVE",
                coder.build_contextual_prompt("Build HTML/CSS dashboard UI"),
            )
            self.assertNotIn(
                "FRONTEND_DESIGN_RULES_ACTIVE",
                coder.build_contextual_prompt("Fix SQLite lock"),
            )

            ctx = prepare_context_injection(AGENT_PROFILES["claude"], root)
            manifests = ctx["assets"]["plugin_manifests"]
            self.assertTrue(Path(manifests[".cursor-plugin"]).is_file())
            self.assertTrue(Path(manifests[".agents/plugins"]).is_file())
            self.assertTrue(Path(manifests[".claude-plugin"]).is_file())

    def test_v16_mandatory_tdd_skill_pytest_planner_and_mcp(self) -> None:
        from agents.staff.coder.agent import CoderAgent
        from harness.planner import DynamicPlanner
        from mcp_server import WorkforceMCPServer
        from tools.pytest_runner_tool import make_pytest_runner_tool

        project_root = Path(__file__).parent.parent
        # 1. Brain: TDD skill exists and is always injected into CoderAgent prompt
        self.assertTrue((project_root / "skills" / "tdd-workflow" / "SKILL.md").is_file())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "skills" / "tdd-workflow").mkdir(parents=True)
            (root / "skills" / "tdd-workflow" / "SKILL.md").write_text(
                "TDD_IRON_LAW_ACTIVE", encoding="utf-8"
            )
            (root / "agents" / "staff" / "coder").mkdir(parents=True)
            (root / "agents" / "staff" / "coder" / "system_prompt.md").write_text(
                "# Coder", encoding="utf-8"
            )
            reg = ToolRegistry(AuditLogger(root / "logs"))
            coder = CoderAgent(reg)
            coder.prompt_path = root / "agents" / "staff" / "coder" / "system_prompt.md"
            self.assertIn(
                "TDD_IRON_LAW_ACTIVE", coder.build_contextual_prompt("Optimize SQLite index")
            )

            # 2. Hands: Native Pytest Runner Tool enforces path containment & RED/GREEN phases
            red_runner = make_pytest_runner_tool(
                root,
                runner_fn=lambda _cmd, _cwd, _t: {
                    "returncode": 1,
                    "stdout": "1 failed in 0.02s",
                    "stderr": "",
                },
            )
            with self.assertRaises(PermissionError):
                red_runner(test_path="../escape.py")
            r_out = red_runner(test_path="tests", expected_red=True)
            self.assertEqual(r_out["tdd_phase"], "red")
            self.assertTrue(r_out["phase_satisfied"])
            self.assertFalse(r_out["passed"])
            self.assertEqual(r_out["failed_count"], 1)

            green_runner = make_pytest_runner_tool(
                root,
                runner_fn=lambda _cmd, _cwd, _t: {
                    "returncode": 0,
                    "stdout": "2 passed in 0.03s",
                    "stderr": "",
                },
            )
            g_out = green_runner(test_path="tests", expected_red=False)
            self.assertEqual(g_out["tdd_phase"], "green")
            self.assertTrue(g_out["phase_satisfied"])
            self.assertTrue(g_out["passed"])
            self.assertEqual(g_out["passed_count"], 2)

            # 3. Planner TDD Gate: blocks Done without RED -> GREEN order
            dp = DynamicPlanner("sess_tdd", "Enforce TDD")
            dp.add_step("1", "coder", "Add retry", tdd_required=True)
            dp.verify_all_done_when("1")
            with self.assertRaises(RuntimeError):
                dp.mark_status("1", "Done")
            with self.assertRaises(RuntimeError):
                dp.record_tdd_phase("1", "green", test_passed=True)
            with self.assertRaises(RuntimeError):
                dp.record_tdd_phase("1", "red", test_passed=True)
            dp.record_tdd_phase("1", "red", test_passed=False)
            dp.record_tdd_phase("1", "green", test_passed=True)
            dp.mark_status("1", "Done")
            self.assertIn("[TDD RED:✓ GREEN:✓]", dp.render_markdown())

            # 4. MCP Server TDD tools: record RED then GREEN proof in SQLite
            def _stub_pytest(test_path: str = "tests", k_expr: str = "", expected_red: bool = False) -> dict[str, Any]:
                if expected_red:
                    return {
                        "passed": False,
                        "phase_satisfied": True,
                        "returncode": 1,
                        "passed_count": 0,
                        "failed_count": 1,
                        "stdout": "1 failed",
                        "stderr": "",
                    }
                return {
                    "passed": True,
                    "phase_satisfied": True,
                    "returncode": 0,
                    "passed_count": 2,
                    "failed_count": 0,
                    "stdout": "2 passed",
                    "stderr": "",
                }

            srv = WorkforceMCPServer(
                project_root, db_path=root / "tdd.db", pytest_runner_fn=_stub_pytest
            )
            t_names = {t["name"] for t in srv.list_tools()}
            self.assertIn("run_tdd_tests", t_names)
            self.assertIn("get_tdd_status", t_names)

            srv.call_tool("run_tdd_tests", {"task_id": "t1", "phase": "red"})
            st1 = srv.call_tool("get_tdd_status", {"task_id": "t1"})
            self.assertTrue(st1["red_verified"])
            self.assertFalse(st1["ready_for_done"])

            srv.call_tool("run_tdd_tests", {"task_id": "t1", "phase": "green"})
            st2 = srv.call_tool("get_tdd_status", {"task_id": "t1"})
            self.assertTrue(st2["red_verified"])
            self.assertTrue(st2["green_verified"])
            self.assertTrue(st2["ready_for_done"])

    def test_v16_hardening_yaml_env_redaction_wal_loopguard(self) -> None:
        from unittest.mock import patch

        from guardrail_gate import _stdlib_parse_yaml, prompt_and_fill_profile
        from harness.env_loader import load_dotenv_file
        from harness.memory.sqlite_store import SQLiteWorkforceStore
        from harness.persistence.audit_logger import redact_sensitive_data
        from harness.planner import DynamicPlanner
        from tools.pytest_runner_tool import make_pytest_runner_tool

        # 1. PGS auto-fill safely quotes YAML metacharacters
        with tempfile.TemporaryDirectory() as tmp:
            p_file = Path(tmp) / "PERSONAL_PROFILE.yaml"
            answers = iter(
                [
                    'owner "q"',
                    'Project #1: "fast"',
                    "goal #tag",
                    "problem",
                    "target\nuser",
                    "metric",
                ]
            )
            filled = prompt_and_fill_profile(
                p_file, input_fn=lambda _q: next(answers), use_agent_cli=False
            )
            self.assertEqual(
                filled["habits"]["context_switching"]["active_project"],
                'Project #1: "fast"',
            )
            parsed = _stdlib_parse_yaml(p_file.read_text(encoding="utf-8"))
            self.assertEqual(parsed["owner"], 'owner "q"')
            self.assertEqual(parsed["pre_build_discovery"]["target_user"], "target\nuser")

        # 2. .env loader: export prefix, inline comments, quoted escapes
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                'export WF_A="a b # keep"  # strip\n'
                "WF_B=plain#keep\n"
                "WF_C='single'\n"
                "not a key line\n",
                encoding="utf-8",
            )
            for key in ("WF_A", "WF_B", "WF_C"):
                os.environ.pop(key, None)
            try:
                self.assertEqual(load_dotenv_file(env_file), 3)
                self.assertEqual(os.environ["WF_A"], "a b # keep")
                self.assertEqual(os.environ["WF_B"], "plain#keep")
                self.assertEqual(os.environ["WF_C"], "single")
            finally:
                for key in ("WF_A", "WF_B", "WF_C"):
                    os.environ.pop(key, None)

        # 3. pytest runner: usage/collection errors must never satisfy RED
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = make_pytest_runner_tool(
                root,
                runner_fn=lambda *_a: {
                    "returncode": 4,
                    "stdout": "",
                    "stderr": "ERROR: file or directory not found",
                },
            )
            self.assertFalse(broken(test_path="tests", expected_red=True)["phase_satisfied"])
            real_red = make_pytest_runner_tool(
                root,
                runner_fn=lambda *_a: {"returncode": 1, "stdout": "FAILED (failures=2)"},
            )
            red_out = real_red(test_path="tests", expected_red=True)
            self.assertTrue(red_out["phase_satisfied"])
            self.assertEqual(red_out["failed_count"], 2)

        # 4. Audit redaction: provider keys redacted, token counts preserved
        red = redact_sensitive_data(
            {
                "api_key": "x",
                "x-api-key": "y",
                "input_tokens": 10,
                "output_tokens": 5,
                "note": "AIza" + "A" * 35 + " sk-ant-api03-" + "b" * 20,
            }
        )
        self.assertEqual(red["api_key"], "***REDACTED***")
        self.assertEqual(red["x-api-key"], "***REDACTED***")
        self.assertEqual(red["input_tokens"], 10)
        self.assertEqual(red["output_tokens"], 5)
        self.assertNotIn("AIza", red["note"])
        self.assertNotIn("sk-ant", red["note"])

        # 5. Approval digest covers context_notes (post-approval tamper blocked)
        approved = StructuredContextPayload("intent", "directive")
        approved.approve()
        approved.context_notes["added_later"] = "tampered"
        with self.assertRaises(PermissionError):
            approved.validate_for_handoff()

        # 6. SQLite uses WAL journaling for parallel staff writes
        with tempfile.TemporaryDirectory() as tmp:
            store = SQLiteWorkforceStore(Path(tmp) / "wf.db")
            with store._connect() as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")

        # 7. Manager converts LoopGuard trips into CEO escalation
        from harness.circuit_breaker import LoopGuard

        with tempfile.TemporaryDirectory() as tmp:
            ok_docker = lambda **_kw: {"isolated": True, "passed": True, "stdout": "OK"}
            assistant, manager, _ = build_demo_workforce(
                Path(tmp), docker_runner_fn=ok_docker
            )
            payload = assistant.draft_directive("Loop guard test")
            assistant.record_ceo_approval(payload, approved=True)
            planner = DynamicPlanner(payload.session_id, "loop")
            planner.add_step("1", "researcher", "r")
            guard = LoopGuard(max_iterations=1, max_repeats=2)
            guard.record_step("sig1")
            escalated = manager._guard_step(guard, planner, payload, "1", "sig2")
            self.assertIsNotNone(escalated)
            assert escalated is not None
            self.assertEqual(escalated["status"], "ESCALATED_TO_CEO")
            self.assertIn("LoopGuard", escalated["reason"])

        # 8. Docker unavailable must not claim isolation
        from tools.docker_python_runner_tool import docker_python_runner

        with patch("tools.docker_python_runner_tool.shutil.which", return_value=None):
            miss = docker_python_runner("print(1)")
        self.assertFalse(miss["isolated"])
        self.assertFalse(miss["available"])

    def test_p4_budget_p1_step_limit_and_p2_eval_suite(self) -> None:
        from evals.run import run_eval_suite
        from harness.budget import BudgetExceededError, BudgetGuard
        from harness.planner import DynamicPlanner

        # 1. P4: BudgetGuard enforces USD & token limits and escalates in ManagerAI
        bg = BudgetGuard(max_session_usd=0.25, max_tokens=1000)
        bg.record_usage("sess_b", cost_usd=0.10, tokens=400)
        with self.assertRaises(BudgetExceededError):
            bg.record_usage("sess_b", cost_usd=0.20, tokens=100)

        bg_tok = BudgetGuard(max_session_usd=10.0, max_tokens=500)
        with self.assertRaises(BudgetExceededError):
            bg_tok.record_usage("sess_tok", cost_usd=0.01, tokens=600)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_docker = lambda **_kw: {"isolated": True, "passed": True, "stdout": "OK"}
            assistant, manager, _ = build_demo_workforce(root, docker_runner_fn=ok_docker)
            log_file = root / "logs" / "app.log"
            log_file.parent.mkdir(parents=True, exist_ok=True)
            log_file.write_text("ERROR 500 timeout\n", encoding="utf-8")
            payload = assistant.draft_directive("Fix timeout")
            assistant.record_ceo_approval(payload, approved=True)
            # Exhaust budget before workflow starts -> must escalate immediately to CEO
            manager.budget_guard = BudgetGuard(max_session_usd=0.05, max_tokens=100)
            with self.assertRaises(BudgetExceededError):
                manager.budget_guard.record_usage(payload.session_id, cost_usd=0.10, tokens=50)
            out = manager.run_workflow(payload, log_path=str(log_file))
            self.assertEqual(out["status"], "ESCALATED_TO_CEO")
            self.assertIn("Budget Exceeded", out["reason"])

        # 2. P1: DynamicPlanner enforces max_steps=12 limit
        dp = DynamicPlanner("sess_lim", "Test Step Limit", max_steps=2)
        dp.add_step("1", "researcher", "Step 1")
        dp.add_step("2", "coder", "Step 2")
        with self.assertRaises(RuntimeError):
            dp.add_step("3", "reviewer", "Step 3 exceeds max_steps")

        # 3. P2: Evaluation benchmark suite runs cleanly and scores 100%
        project_root = Path(__file__).parent.parent
        os.environ.pop("GEMINI_API_KEY", None)
        eval_summary = run_eval_suite(project_root)
        self.assertGreaterEqual(eval_summary["total"], 10)
        self.assertEqual(eval_summary["overall_score"], 1.0)

    def test_workspace_memory_project_book_and_bootstrap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wf_root = base / "workforce"
            ws_root = base / "external"
            wf_root.mkdir()
            ws_root.mkdir()

            ctx = resolve_workspace_memory(wf_root, ws_root)
            self.assertTrue(ctx.is_external)
            self.assertEqual(ctx.workspace_slug, ctx.state_dir.name)

            _, ltm, vec = open_workspace_memory(wf_root, ws_root)
            writer = make_memory_write_tool(ltm, vec)
            result = writer(
                "Checkout fix",
                "Retry Stripe timeout with exponential backoff",
                tags=["retry"],
                ceo_approved=True,
                workspace=ctx.workspace_slug,
            )
            self.assertTrue(result["indexed"])
            self.assertTrue(ctx.vector_index_path.is_file())

            _, _ltm2, vec2 = open_workspace_memory(wf_root, ws_root)
            hits = vec2.query("Stripe timeout")
            self.assertTrue(hits)
            self.assertEqual(hits[0]["metadata"]["workspace"], ctx.workspace_slug)
            self.assertIn("Checkout fix", format_memory_snapshot_markdown(wf_root, ws_root))

            book_info = record_workflow(
                ws_root,
                directive="Fix checkout",
                status="COMPLETED",
                summary="All tests green",
                plan_markdown="- [x] research",
            )
            book_dir = Path(book_info["project_book_dir"])
            dashboard = (book_dir / "10_status_dashboard.md").read_text(encoding="utf-8")
            self.assertIn("Fix checkout", dashboard)
            plan_doc = (book_dir / "02_project_plan.md").read_text(encoding="utf-8")
            self.assertIn("Plan Snapshot", plan_doc)
            charter = book_dir / "01_project_charter.md"
            charter.write_text("# Custom charter", encoding="utf-8")
            ensure_project_book(ws_root)
            self.assertEqual(charter.read_text(encoding="utf-8"), "# Custom charter")

            profile = ws_root / "PERSONAL_PROFILE.yaml"
            profile.write_text(FILLED_PROFILE_YAML, encoding="utf-8")
            target = base / "new-project"
            boot = bootstrap_project(wf_root, target, profile_path=profile)
            prd = Path(boot["prd_path"])
            self.assertTrue(prd.is_file())
            self.assertIn("Ship checkout fix", prd.read_text(encoding="utf-8"))
            self.assertTrue(Path(boot["project_book_dir"]).is_dir())


if __name__ == "__main__":
    unittest.main()
