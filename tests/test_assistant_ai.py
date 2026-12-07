"""TDD tests for AssistantAI general CEO clarification & intake flow."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agents.assistant_ai.agent import AssistantAI
from harness.persistence.audit_logger import AuditLogger
from tools.registry import ToolRegistry


class TestAssistantAIClarification(unittest.TestCase):
    def _make_assistant(self, root: Path) -> AssistantAI:
        audit = AuditLogger(root / "logs")
        registry = ToolRegistry(audit_logger=audit)
        return AssistantAI(tool_registry=registry, audit_logger=audit)

    def test_classify_intent_across_domains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            self.assertEqual(assistant.classify_intent("Fix checkout 500 error"), "bugfix")
            self.assertEqual(assistant.classify_intent("Build FastAPI user endpoint"), "backend")
            self.assertEqual(assistant.classify_intent("Create MCP automation bot"), "agent")
            self.assertEqual(assistant.classify_intent("Research PostgreSQL indexing"), "research")
            self.assertEqual(
                assistant.classify_intent("Build React analytics dashboard UI"), "frontend"
            )
            self.assertEqual(
                assistant.classify_intent("Help me organize my weekly schedule"), "general"
            )

    def test_non_ui_intents_do_not_ask_ui_only_questions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            for intent in (
                "Fix checkout 500 timeout bug",
                "Optimize SQLite WAL query speed",
                "Help me plan my week",
            ):
                questions = assistant.generate_clarifying_questions(intent)
                self.assertGreaterEqual(len(questions), 2)
                joined = " ".join(questions).lower()
                self.assertNotIn("hero banner", joined)
                self.assertNotIn("marketing page", joined)

    def test_ui_intent_asks_relevant_ui_question(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            questions = assistant.generate_clarifying_questions("Build a React dashboard UI")
            self.assertGreaterEqual(len(questions), 2)
            joined = " ".join(questions).lower()
            self.assertTrue("workspace" in joined or "ui" in joined or "hero" in joined)

    def test_clarify_with_ceo_and_draft_directive_incorporates_answers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            answers = iter(
                [
                    "Reduce Stripe timeout errors to zero",
                    "Only touch checkout retry logic",
                    "Do not change database tables",
                ]
            )
            clarifications = assistant.clarify_with_ceo(
                "Fix checkout bug", input_fn=lambda _prompt: next(answers, "")
            )
            self.assertGreaterEqual(len(clarifications), 2)
            payload = assistant.draft_directive(
                "Fix checkout bug", clarifications=clarifications
            )
            self.assertIn("Reduce Stripe timeout errors to zero", payload.approved_directive)
            self.assertIn("Only touch checkout retry logic", payload.approved_directive)

    def test_interactive_intake_asks_intent_clarifies_and_approves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            answers = iter(
                [
                    "Create a Python backup script",
                    "Back up project_book daily to zip",
                    "Only local files, no cloud upload",
                    "Do not delete original files",
                    "y",
                ]
            )
            payload = assistant.interactive_intake(
                "", input_fn=lambda _prompt: next(answers, "")
            )
            self.assertEqual(payload.original_ceo_intent, "Create a Python backup script")
            self.assertIn("Back up project_book daily to zip", payload.approved_directive)
            self.assertTrue(payload.ceo_approved)

    def test_system_prompt_covers_all_domains_not_only_ui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            assistant = self._make_assistant(Path(tmp))
            prompt = assistant.load_system_prompt()
            self.assertIn("CEO", prompt)
            self.assertIn("Bug Fix", prompt)
            self.assertIn("Backend", prompt)

    def test_launcher_injects_assistant_prompt_in_external_workspace(self) -> None:
        from launcher import AGENT_PROFILES, check_agents_health, prepare_context_injection

        wf_root = Path(__file__).resolve().parents[1]
        for prof in AGENT_PROFILES.values():
            self.assertIn("agents/assistant_ai/system_prompt.md", prof.context_files)

        with tempfile.TemporaryDirectory() as tmp:
            ext_ws = Path(tmp) / "new_project"
            ext_ws.mkdir()
            ctx = prepare_context_injection(
                AGENT_PROFILES["agy"], wf_root, workspace_root=ext_ws
            )
            injected = Path(ctx["injected_context_path"]).read_text(encoding="utf-8")
            self.assertIn("Bug Fix", injected)
            self.assertIn("Backend", injected)
            self.assertIn("CEO", injected)

            health = check_agents_health(wf_root, workspace_root=ext_ws)
            expected_agents = {
                "assistant_ai",
                "manager_ai",
                "researcher",
                "coder",
                "reviewer",
                "writer_tutor",
                "devops",
                "security_auditor",
            }
            self.assertEqual(set(health.keys()), expected_agents)
            self.assertEqual(health["assistant_ai"]["status"], "OK")
            self.assertEqual(health["researcher"]["status"], "OK")
            self.assertEqual(health["reviewer"]["status"], "OK")

    def test_demo_workforce_respects_external_workspace_root(self) -> None:
        from demo import build_demo_workforce

        with tempfile.TemporaryDirectory() as tmp:
            wf_root = Path(tmp) / "wf"
            ext_ws = Path(tmp) / "ext_space"
            wf_root.mkdir()
            ext_ws.mkdir()
            _assistant, manager, _tracer = build_demo_workforce(
                wf_root, workspace_root=ext_ws
            )
            self.assertEqual(manager.workspace_root, ext_ws.resolve())

    def test_cli_launch_plans_wire_rules_for_all_agents(self) -> None:
        import json

        from launcher import AGENT_PROFILES, build_launch_plan

        wf_root = Path(__file__).resolve().parents[1]

        agy_plan = build_launch_plan(AGENT_PROFILES["agy"], wf_root)
        self.assertIn("--add-dir", agy_plan["argv"])
        self.assertIn(str(wf_root), agy_plan["argv"])
        self.assertIn("-i", agy_plan["argv"])
        prompt_arg = agy_plan["argv"][agy_plan["argv"].index("-i") + 1]
        self.assertIn(agy_plan["ctx_info"]["injected_context_path"], prompt_arg)
        self.assertIn("Assistant AI", prompt_arg)

        claude_plan = build_launch_plan(AGENT_PROFILES["claude"], wf_root)
        claude_md = Path(claude_plan["ctx_info"]["injected_context_path"]).read_text(
            encoding="utf-8"
        )
        self.assertIn("Assistant AI", claude_md)
        self.assertIn("Bug Fix", claude_md)

        oc_plan = build_launch_plan(AGENT_PROFILES["opencode"], wf_root)
        xdg_cfg = (
            Path(oc_plan["ctx_info"]["assets"]["xdg_config_home"]) / "opencode" / "opencode.json"
        )
        self.assertTrue(xdg_cfg.is_file())
        xdg_data = json.loads(xdg_cfg.read_text(encoding="utf-8"))
        self.assertTrue(xdg_data.get("instructions"))
        root_oc = json.loads((wf_root / "opencode.json").read_text(encoding="utf-8"))
        self.assertIn("agents/assistant_ai/system_prompt.md", root_oc.get("instructions", []))

        qwen_plan = build_launch_plan(AGENT_PROFILES["qwen"], wf_root)
        self.assertIn("--include-directories", qwen_plan["argv"])
        self.assertEqual(
            qwen_plan["env"].get("WORKFORCE_CONTEXT_FILE"),
            qwen_plan["ctx_info"]["injected_context_path"],
        )

    def test_skill_discovery_includes_downloaded_and_autoloads_for_user_intent(self) -> None:
        from harness.agent_assets import discover_all_skills, match_skills_for_intent
        from launcher import AGENT_PROFILES, prepare_context_injection

        with tempfile.TemporaryDirectory() as tmp:
            wf_root = Path(tmp) / "wf"
            (wf_root / "skills" / "tdd-workflow").mkdir(parents=True)
            (wf_root / "skills" / "tdd-workflow" / "SKILL.md").write_text(
                "---\nname: tdd-workflow\ndescription: Red Green Refactor pytest TDD\n---\n# TDD\n",
                encoding="utf-8",
            )
            for name, desc in (
                ("fastapi-templates", "Production FastAPI REST API endpoints and templates"),
                ("sql-optimization-patterns", "SQL query optimization and PostgreSQL indexing"),
                ("frontend-design", "Visual UI layout typography CSS and React frontend"),
            ):
                d = wf_root / ".agents" / "skills" / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: {desc}\n---\n# {name} rules\n",
                    encoding="utf-8",
                )

            discovered = discover_all_skills(wf_root)
            names = {s["name"] for s in discovered}
            self.assertIn("tdd-workflow", names)
            self.assertIn("fastapi-templates", names)
            self.assertIn("sql-optimization-patterns", names)

            matched = match_skills_for_intent(
                discovered, "Build FastAPI backend API with SQL optimization"
            )
            matched_names = [s["name"] for s in matched]
            self.assertIn("fastapi-templates", matched_names)
            self.assertIn("sql-optimization-patterns", matched_names)
            self.assertNotIn("frontend-design", matched_names)

            ctx = prepare_context_injection(
                AGENT_PROFILES["agy"],
                wf_root,
                user_intent="Build FastAPI backend API with SQL optimization",
            )
            injected = Path(ctx["injected_context_path"]).read_text(encoding="utf-8")
            self.assertIn("fastapi-templates", injected)
            self.assertIn("sql-optimization-patterns", injected)
            self.assertIn("fastapi-templates", ctx["assets"].get("autoloaded_skills", []))

    def test_assistant_ai_auto_detects_installed_and_missing_skills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wf_root = Path(tmp) / "wf"
            d = wf_root / ".agents" / "skills" / "fastapi-templates"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(
                "---\nname: fastapi-templates\ndescription: FastAPI REST API templates\n---\n# FastAPI\n",
                encoding="utf-8",
            )
            assistant = self._make_assistant(wf_root)
            status = assistant.check_skills_for_intent(
                "Build FastAPI backend API with SQL query optimization",
                project_root=wf_root,
            )
            installed_names = [s["name"] for s in status["installed_skills"]]
            missing_names = [s["name"] for s in status["missing_skills"]]
            self.assertIn("fastapi-templates", installed_names)
            self.assertIn("sql-optimization-patterns", missing_names)
            self.assertIn("fastapi-templates", status["summary_message"])
            self.assertIn("sql-optimization-patterns", status["summary_message"])

            answers = iter(["Target <50ms", "User table", "Keep schema", "y"])
            payload = assistant.interactive_intake(
                "Build FastAPI backend API with SQL query optimization",
                project_root=wf_root,
                input_fn=lambda _p: next(answers, ""),
            )
            self.assertIn("skills_status", payload.context_notes)
            self.assertIn(
                "fastapi-templates",
                [s["name"] for s in payload.context_notes["skills_status"]["installed_skills"]],
            )
            self.assertIn("Skill", assistant.load_system_prompt())


if __name__ == "__main__":
    unittest.main()
