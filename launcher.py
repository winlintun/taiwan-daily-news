"""
Multi-Agent CLI Launcher — Pattern B+ Native Asset & Argv/Env Wiring (`launcher.py`)
- Renders native skills, tiered subagents, and enforced deny permissions into
  `workforce_root/workspaces/<slug>/` without polluting `workspace_root` data or code.
- Provides `build_launch_plan()` for `--doctor` diagnostics and `--print-launch`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from guardrail_gate import GuardrailViolation
from guardrail_gate import check as check_pgs_guardrail
from harness.agent_assets import (
    discover_all_skills,
    format_autoloaded_skills_markdown,
    match_skills_for_intent,
    render_claude_assets,
    render_cross_platform_manifests,
    render_opencode_assets,
)
from harness.env_loader import load_dotenv_file
from harness.memory.workspace_memory import format_memory_snapshot_markdown
from harness.workspace_guard import (
    check_git_preflight,
    load_protected_patterns,
    make_workspace_slug,
    validate_branch_name,
)

BASE_OS_ENV_KEYS = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM",
    "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
})

SAFE_API_ENV_KEYS = frozenset({
    "GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY", "OLLAMA_BASE_URL",
})


@dataclass(frozen=True)
class AgentProfile:
    name: str
    display_name: str
    command: tuple[str, ...]
    install_hint: str
    context_files: tuple[str, ...]
    env_keys: tuple[str, ...]


AGENT_PROFILES: dict[str, AgentProfile] = {
    "opencode": AgentProfile(
        name="opencode",
        display_name="OpenCode CLI",
        command=("opencode",),
        install_hint="npm i -g opencode-ai",
        context_files=(
            "AGENTS.md",
            "agents/assistant_ai/system_prompt.md",
            "config/language_profile.yaml",
            "config/model_tiers.yaml",
        ),
        env_keys=("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"),
    ),
    "claude": AgentProfile(
        name="claude",
        display_name="Claude CLI",
        command=("claude",),
        install_hint="npm i -g @anthropic-ai/claude-code",
        context_files=(
            "CLAUDE.md",
            "agents/assistant_ai/system_prompt.md",
            "config/language_profile.yaml",
            "config/model_tiers.yaml",
        ),
        env_keys=("ANTHROPIC_API_KEY",),
    ),
    "qwen": AgentProfile(
        name="qwen",
        display_name="Qwen-CLI",
        command=("qwen",),
        install_hint="npm i -g @qwen-code/qwen-code",
        context_files=(
            "AGENTS.md",
            "agents/assistant_ai/system_prompt.md",
            "config/language_profile.yaml",
            "config/model_tiers.yaml",
        ),
        env_keys=("OPENAI_API_KEY", "OLLAMA_BASE_URL", "GEMINI_API_KEY"),
    ),
    "agy": AgentProfile(
        name="agy",
        display_name="Antigravity CLI (agy)",
        command=("agy",),
        install_hint="Install Antigravity CLI (agy) on your Linux Dev PC",
        context_files=(
            "AGENTS.md",
            "agents/assistant_ai/system_prompt.md",
            "config/language_profile.yaml",
            "config/model_tiers.yaml",
        ),
        env_keys=("GEMINI_API_KEY", "GROQ_API_KEY"),
    ),
}


def validate_agent_available(profile: AgentProfile) -> bool:
    return shutil.which(profile.command[0]) is not None


def get_installed_agents(which_fn: Any = None) -> list[AgentProfile]:
    """Return all supported AgentProfiles whose CLI binary is installed on PATH."""
    which = which_fn or shutil.which
    return [prof for prof in AGENT_PROFILES.values() if which(prof.command[0]) is not None]


def _resolve_user_intent(wf_root: Path, user_intent: str | None) -> str:
    """Resolve user intent from CLI flag or PERSONAL_PROFILE.yaml active project/goal."""
    explicit = (user_intent or "").strip()
    if explicit:
        return explicit
    profile_path = wf_root / "PERSONAL_PROFILE.yaml"
    if not profile_path.is_file():
        return ""
    try:
        from guardrail_gate import load_personal_profile

        data = load_personal_profile(profile_path)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(data, dict):
        return ""
    parts: list[str] = []
    cs = data.get("habits", {}).get("context_switching", {})
    if isinstance(cs, dict):
        ap = str(cs.get("active_project", "")).strip()
        if ap and ap.upper() != "TODO":
            parts.append(ap)
    disc = data.get("pre_build_discovery", {})
    if isinstance(disc, dict):
        for key in ("goal", "problem_statement"):
            val = str(disc.get(key, "")).strip()
            if val and val.upper() != "TODO":
                parts.append(val)
    return " | ".join(parts)


def _build_combined_context(
    profile: AgentProfile,
    workforce_root: Path,
    workspace_root: Path,
    present_files: list[str],
    protected: tuple[str, ...],
    *,
    all_skills: list[dict[str, str]] | None = None,
    autoloaded_skills: list[dict[str, str]] | None = None,
    resolved_intent: str = "",
) -> str:
    sections = [
        f"# Active Runtime Context for {profile.display_name}",
        f"# Target Workspace (Existing Project): {workspace_root}",
        "# ZERO-OVERWRITE & DATA PROTECTION POLICY:",
        "# - NEVER delete, truncate, or overwrite existing data files:",
        "#   " + ", ".join(protected),
        "# - Prefer minimal targeted patches; review diffs with CEO before merging.\n",
    ]
    for rel in present_files:
        body = (workforce_root / rel).read_text(encoding="utf-8")
        sections.append(f"\n---\n## Workforce Rule: `{rel}`\n\n{body}")

    if workspace_root != workforce_root:
        for local_doc in ("AGENTS.md", "CLAUDE.md"):
            lp = workspace_root / local_doc
            if lp.is_file():
                local_body = lp.read_text(encoding="utf-8", errors="replace")
                sections.append(
                    f"\n---\n## Existing Project Context: `{local_doc}` (Read-Only)\n\n"
                    f"{local_body}"
                )

    if all_skills:
        skills_md = format_autoloaded_skills_markdown(
            all_skills, autoloaded_skills or [], resolved_intent
        )
        sections.append(f"\n---\n{skills_md}")

    try:
        snapshot = format_memory_snapshot_markdown(
            workforce_root, workspace_root if workspace_root != workforce_root else None
        )
    except (OSError, json.JSONDecodeError):
        snapshot = "## Persistent Memory Context\n- _(Memory store unreadable.)_"
    sections.append(f"\n---\n{snapshot}")
    return "\n".join(sections)


def prepare_context_injection(
    profile: AgentProfile,
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    user_intent: str | None = None,
) -> dict[str, Any]:
    wf_root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else wf_root
    is_external = ws_root != wf_root

    present_files = [rel for rel in profile.context_files if (wf_root / rel).is_file()]
    missing_files = [rel for rel in profile.context_files if rel not in present_files]
    protected = load_protected_patterns(wf_root / "config" / "safety_policy.yaml")

    state_dir = wf_root / "workspaces" / make_workspace_slug(ws_root)
    state_dir.mkdir(parents=True, exist_ok=True)

    resolved_intent = _resolve_user_intent(wf_root, user_intent)
    all_skills = discover_all_skills(wf_root, ws_root if is_external else None)
    autoloaded = match_skills_for_intent(all_skills, resolved_intent)
    downloaded_cnt = sum(1 for s in all_skills if s.get("source") == "downloaded")

    combined = _build_combined_context(
        profile,
        wf_root,
        ws_root,
        present_files,
        protected,
        all_skills=all_skills,
        autoloaded_skills=autoloaded,
        resolved_intent=resolved_intent,
    )
    assets_info: dict[str, Any] = {}

    if profile.name == "claude":
        assets_info = render_claude_assets(
            wf_root, state_dir, protected, workspace_root=ws_root if is_external else None
        )
        target_path = Path(assets_info["config_dir"]) / "CLAUDE.md"
        target_path.write_text(combined, encoding="utf-8")
    elif profile.name == "opencode":
        ctx_md = state_dir / ".opencode_context.md"
        ctx_md.write_text(combined, encoding="utf-8")
        assets_info = render_opencode_assets(
            wf_root, state_dir, ctx_md, workspace_root=ws_root if is_external else None
        )
        target_path = Path(assets_info["opencode_config"])
    elif profile.name == "qwen":
        target_path = state_dir / ".qwen_context.md"
        target_path.write_text(combined, encoding="utf-8")
    elif profile.name == "agy":
        target_path = state_dir / ".agy_context.md"
        target_path.write_text(combined, encoding="utf-8")
    else:
        target_path = state_dir / ".agent_runtime_context.md"
        target_path.write_text(combined, encoding="utf-8")

    assets_info["plugin_manifests"] = render_cross_platform_manifests(wf_root, state_dir)
    assets_info["skills_discovered"] = len(all_skills)
    assets_info["downloaded_skills_count"] = downloaded_cnt
    assets_info["autoloaded_skills"] = [s["name"] for s in autoloaded]
    assets_info["resolved_intent"] = resolved_intent

    return {
        "agent": profile.name,
        "workforce_root": str(wf_root),
        "workspace_root": str(ws_root),
        "state_dir": str(state_dir),
        "is_external_workspace": is_external,
        "present_files": present_files,
        "missing_files": missing_files,
        "protected_patterns_count": len(protected),
        "injected_context_path": str(target_path),
        "assets": assets_info,
    }


def prepare_filtered_env(
    profile: AgentProfile,
    project_root: Path,
    ctx_info: dict[str, Any],
    *,
    source_env: dict[str, str] | None = None,
) -> dict[str, str]:
    src = dict(os.environ) if source_env is None else source_env
    filtered: dict[str, str] = {}

    for k in BASE_OS_ENV_KEYS:
        if k in src:
            filtered[k] = src[k]

    for k in profile.env_keys:
        if k in SAFE_API_ENV_KEYS and k in src:
            filtered[k] = src[k]

    assets = ctx_info.get("assets", {})
    if profile.name == "claude" and "config_dir" in assets:
        filtered["CLAUDE_CONFIG_DIR"] = str(assets["config_dir"])
    elif profile.name == "opencode":
        if "opencode_config" in assets:
            filtered["OPENCODE_CONFIG"] = str(assets["opencode_config"])
        if "xdg_config_home" in assets:
            filtered["XDG_CONFIG_HOME"] = str(assets["xdg_config_home"])

    state_dir = Path(ctx_info.get("state_dir", str(project_root.resolve())))
    state_dir.mkdir(parents=True, exist_ok=True)
    metadata_file = state_dir / ".workforce_runtime.json"
    metadata = {
        "agent": profile.name,
        "workspace_root": ctx_info.get("workspace_root", str(project_root.resolve())),
        "context_file": ctx_info["injected_context_path"],
        "present_rules": ctx_info["present_files"],
        "assets": assets,
    }
    metadata_file.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(metadata_file, 0o600)
    except OSError:
        pass

    filtered["WORKFORCE_METADATA_FILE"] = str(metadata_file)
    filtered["WORKFORCE_CONTEXT_FILE"] = str(ctx_info["injected_context_path"])
    return filtered


def build_cli_argv(
    profile: AgentProfile, wf_root: Path, ctx_info: dict[str, Any]
) -> list[str]:
    argv = list(profile.command)
    assets = ctx_info.get("assets", {})
    if profile.name == "claude":
        argv.extend(["--add-dir", str(wf_root)])
        if "settings_path" in assets:
            argv.extend(["--settings", str(assets["settings_path"])])
        if "mcp_config_path" in assets:
            argv.extend(["--mcp-config", str(assets["mcp_config_path"])])
    elif profile.name == "qwen":
        argv.extend(["--include-directories", str(wf_root)])
    elif profile.name == "agy":
        argv.extend(["--add-dir", str(wf_root)])
        ctx_path = ctx_info.get("injected_context_path")
        if ctx_path:
            bootstrap_prompt = (
                f"Read `{ctx_path}` first and strictly follow ALL Personal AI Workforce rules "
                "(Burmese primary + Traditional Chinese CS terms, PGS v1, Mandatory TDD Iron Law, "
                "and Assistant AI Clarification Rule). "
                "Act as Assistant AI (Chief of Staff) now: greet the CEO in Burmese, ask "
                "2-3 concise clarifying questions to understand what the CEO means or needs, "
                "and automatically check/report whether matching project skills are installed "
                "or not installed before drafting a directive."
            )
            argv.extend(["-i", bootstrap_prompt])
    return argv


def build_launch_plan(
    profile: AgentProfile,
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    user_intent: str | None = None,
) -> dict[str, Any]:
    wf_root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else wf_root
    load_dotenv_file(wf_root / ".env")
    pgs_profile = wf_root / "PERSONAL_PROFILE.yaml"
    pgs_status = "pass"
    pgs_error = ""
    try:
        check_pgs_guardrail(pgs_profile)
    except GuardrailViolation as exc:
        pgs_status = "blocked" if pgs_profile.is_file() else "missing"
        pgs_error = str(exc)
    ctx_info = prepare_context_injection(
        profile, wf_root, workspace_root=ws_root, user_intent=user_intent
    )
    env = prepare_filtered_env(profile, wf_root, ctx_info)
    argv = build_cli_argv(profile, wf_root, ctx_info)
    git_status = check_git_preflight(ws_root)
    return {
        "profile": profile.name,
        "cli_installed": validate_agent_available(profile),
        "pgs_status": pgs_status,
        "pgs_error": pgs_error,
        "argv": argv,
        "cwd": str(ws_root),
        "ctx_info": ctx_info,
        "env": env,
        "git_status": git_status,
    }


def check_agents_health(
    project_root: Path, *, workspace_root: Path | None = None
) -> dict[str, dict[str, Any]]:
    """Verify all 8 built-in Python AI agents in an isolated temp probe (zero workspace pollution)."""
    import tempfile

    from demo import build_demo_workforce

    wf_root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else wf_root
    report: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory() as tmp:
        probe_root = Path(tmp)
        (probe_root / "logs").mkdir(parents=True, exist_ok=True)
        probe_log = probe_root / "logs" / "doctor_probe.log"
        probe_log.write_text(
            "2026-12-07 10:00:00 ERROR 500 timeout: doctor probe sample\n",
            encoding="utf-8",
        )
        assistant, manager, _tracer = build_demo_workforce(probe_root, workspace_root=ws_root)
        staff = manager.staff

        qs = assistant.generate_clarifying_questions("Optimize backend latency")
        payload = assistant.draft_directive(
            "Optimize backend latency", clarifications={qs[0]: "Target <100ms"}
        )
        assistant.record_ceo_approval(payload, approved=True, approval_source="doctor_probe")
        report["assistant_ai"] = {
            "tier": assistant.tier,
            "status": "OK" if payload.ceo_approved and len(qs) >= 2 else "FAIL",
            "detail": f"Clarifies all domains ({len(qs)} questions) + CEO gatekeeper",
        }

        r_out = staff.researcher.investigate(payload.session_id, str(probe_log), "timeout")
        report["researcher"] = {
            "tier": staff.researcher.tier,
            "status": "OK" if r_out.get("found") else "FAIL",
            "detail": f"log_reader matches={r_out.get('match_count', 0)}",
        }

        docker_bin = shutil.which("docker")
        docker_ok = False
        docker_note = "Docker CLI not installed (sandboxed code execution requires Docker)"
        if docker_bin is not None:
            proc = subprocess.run(
                [docker_bin, "info"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            docker_ok = proc.returncode == 0
            docker_note = (
                "Docker sandbox reachable (TDD RED/GREEN ready)"
                if docker_ok
                else "Docker daemon not reachable (start Docker for sandboxed execution)"
            )
        report["coder"] = {
            "tier": staff.coder.tier,
            "status": "OK" if docker_ok else "NEEDS_DOCKER",
            "detail": docker_note,
        }

        rev_clean = staff.reviewer.review_code(
            payload.session_id, "def add(a: int, b: int) -> int:\n    return a + b\n"
        )
        rev_bad = staff.reviewer.review_code(payload.session_id, "def bad(x): return eval(x)\n")
        report["reviewer"] = {
            "tier": staff.reviewer.tier,
            "status": "OK" if (rev_clean.get("approved") and not rev_bad.get("approved")) else "FAIL",
            "detail": "AST code_review + conditional ui_review active",
        }

        if staff.writer_tutor is not None:
            w_out = staff.writer_tutor.recall_context(payload.session_id, "timeout")
            report["writer_tutor"] = {
                "tier": staff.writer_tutor.tier,
                "status": "OK" if isinstance(w_out, dict) else "FAIL",
                "detail": "memory_read + bilingual tutor ready",
            }

        if staff.devops is not None:
            d_out = staff.devops.check_service_logs(payload.session_id, str(probe_log), "error")
            report["devops"] = {
                "tier": staff.devops.tier,
                "status": "OK" if d_out.get("found") else "FAIL",
                "detail": f"service log check matches={d_out.get('match_count', 0)}",
            }

        if staff.security_auditor is not None:
            s_out = staff.security_auditor.audit_snippet(
                payload.session_id, "import os\nos.system('ls')\n"
            )
            report["security_auditor"] = {
                "tier": staff.security_auditor.tier,
                "status": "OK" if not s_out.get("approved") else "FAIL",
                "detail": f"AST security audit catches unsafe calls (issues={s_out.get('issue_count', 0)})",
            }

        mgr_ok = manager.workspace_root == ws_root and (wf_root / "agents" / "manager_ai").is_dir()
        report["manager_ai"] = {
            "tier": manager.tier,
            "status": "OK" if mgr_ok else "FAIL",
            "detail": f"Orchestrates Research->Code->Review (workspace={ws_root.name})",
        }

    return report


def run_doctor(
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    user_intent: str | None = None,
) -> int:
    wf_root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else wf_root
    all_skills = discover_all_skills(wf_root, ws_root if ws_root != wf_root else None)
    expected_skills = len(all_skills)
    downloaded_skills = sum(1 for s in all_skills if s.get("source") == "downloaded")
    resolved_intent = _resolve_user_intent(wf_root, user_intent)
    autoloaded = [s["name"] for s in match_skills_for_intent(all_skills, resolved_intent)]
    print("=== Personal AI Workforce Doctor (Pattern B+) ===")
    print(f"Workforce Root  : {wf_root}")
    print(f"Target Workspace: {ws_root}")
    print(
        f"Expected Skills : {expected_skills} "
        f"(built-in={expected_skills - downloaded_skills}, downloaded={downloaded_skills})"
    )
    print(f"Autoload Skills : {', '.join(autoloaded) if autoloaded else '(none matched yet)'}")
    try:
        check_pgs_guardrail(wf_root / "PERSONAL_PROFILE.yaml")
        print("PGS v1 Status   : PASS")
    except GuardrailViolation:
        print("PGS v1 Status   : NEEDS SETUP (Run `python3 main.py` to fill interactively)")
    for name, prof in AGENT_PROFILES.items():
        plan = build_launch_plan(
            prof, wf_root, workspace_root=ws_root, user_intent=user_intent
        )
        assets = plan["ctx_info"].get("assets", {})
        status = "OK" if plan["cli_installed"] else "NOT INSTALLED"
        s_cnt = assets.get("skills_count", "n/a")
        a_cnt = assets.get("agents_count", "n/a")
        d_cnt = assets.get("deny_rules_count", "n/a")
        print(
            f"  [{name:<8}] CLI={status:<13} | skills={s_cnt}/{expected_skills} "
            f"| subagents={a_cnt} | deny_rules={d_cnt}"
        )
        print(f"             argv: {' '.join(plan['argv'])}")
        print(f"             ctx : {plan['ctx_info']['injected_context_path']}")
    print("\n--- Built-in AI Agents Health (8 Agents) ---")
    for agent_name, info in check_agents_health(wf_root, workspace_root=ws_root).items():
        print(
            f"  [{agent_name:<16}] Tier {info['tier']} | {info['status']:<12} — {info['detail']}"
        )
    return 0


def launch_agent(
    profile: AgentProfile,
    project_root: Path,
    *,
    workspace_root: Path | None = None,
    create_branch: str | None = None,
    dry_run: bool = False,
    print_launch: bool = False,
    user_intent: str | None = None,
) -> int:
    wf_root = project_root.resolve()
    ws_root = workspace_root.resolve() if workspace_root is not None else wf_root
    if not ws_root.exists() or not ws_root.is_dir():
        print(f"[X] Workspace directory မတွေ့ပါ: {ws_root}")
        return 1

    plan = build_launch_plan(
        profile, wf_root, workspace_root=ws_root, user_intent=user_intent
    )
    git_status = plan["git_status"]
    pgs_ok = plan["pgs_status"] == "pass"

    if not pgs_ok and not (dry_run or print_launch):
        print(f"[X] PGS v1 Guardrail မပြည့်စုံပါ — {profile.display_name} launch ကို ပိတ်ထားသည်။")
        print(f"    {plan['pgs_error']}")
        print("    `python3 main.py` ဖြင့် PERSONAL_PROFILE.yaml ကို ဖြည့်ပြီးမှ ပြန်လည်စမ်းပါ။")
        return 1

    if create_branch:
        safe_branch = validate_branch_name(create_branch)
        if not (dry_run or print_launch) and git_status.is_git_repo:
            subprocess.run(
                ["git", "checkout", "-b", safe_branch], cwd=ws_root, check=False
            )

    if not (dry_run or print_launch) and not plan["cli_installed"]:
        print(f"[X] '{profile.command[0]}' CLI ကို system ထဲမှာ မတွေ့ပါ။")
        print(f"    Install လုပ်ရန်: {profile.install_hint}")
        return 1

    env = plan["env"]
    ctx_info = plan["ctx_info"]
    configured = [k for k in profile.env_keys if k in env]

    print(f"\n>>> [{profile.display_name}] (Pattern B+)")
    print(f"    Target Workspace: {ws_root}")
    print(f"    State Dir       : {ctx_info['state_dir']} (Zero Data Pollution)")
    print(f"    Injected File   : {ctx_info['injected_context_path']}")
    auto_skills = ctx_info.get("assets", {}).get("autoloaded_skills") or []
    print(f"    Autoload Skills : {', '.join(auto_skills) if auto_skills else '(none matched)'}")
    print(f"    Command Argv    : {' '.join(plan['argv'])}")
    print(f"    Active API Env  : {len(configured)}/{len(profile.env_keys)} configured")
    if not pgs_ok:
        print(f"    PGS v1 Status   : {plan['pgs_status'].upper()} (real launch is blocked)")
    for w in git_status.warnings:
        print(f"    [Git Guard] {w}")

    if dry_run or print_launch:
        return 0

    try:
        proc = subprocess.run(plan["argv"], cwd=ws_root, env=env, check=False)
        return proc.returncode
    except KeyboardInterrupt:
        print("\n[!] User interrupted. Exiting gracefully.")
        return 130
