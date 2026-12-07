"""
CLI-Native Agent & Skill Asset Renderer (`harness/agent_assets.py`) — Pattern B+
- Renders Workforce `skills/*/SKILL.md` + `CLAUDE.md` + Tiered Subagent `.md` files
  into CLI-native discovery layouts inside `state_dir` (Zero Data Pollution).
- Converts `config/safety_policy.yaml` protected patterns into enforced Claude `settings.json`
  `permissions.deny` rules (`Edit(./...)`, `Write(./...)`, and `Read(./.env*)`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from llm.client import load_tier_config

_SKILL_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "your",
    "build", "make", "create", "fix", "add", "use", "need", "want", "help",
    "project", "task", "work", "app", "file", "code", "run",
})

_DOMAIN_SKILL_HINTS: dict[str, tuple[str, ...]] = {
    "fastapi": ("fastapi-templates",),
    "api": ("fastapi-templates",),
    "endpoint": ("fastapi-templates",),
    "backend": ("fastapi-templates",),
    "sql": ("sql-optimization-patterns",),
    "postgres": ("sql-optimization-patterns",),
    "postgresql": ("sql-optimization-patterns",),
    "sqlite": ("sql-optimization-patterns",),
    "database": ("sql-optimization-patterns",),
    "query": ("sql-optimization-patterns",),
    "index": ("sql-optimization-patterns",),
    "pytest": ("python-testing-patterns", "tdd-workflow"),
    "test": ("python-testing-patterns", "tdd-workflow"),
    "tdd": ("tdd-workflow", "python-testing-patterns"),
    "ui": ("frontend-design",),
    "ux": ("frontend-design",),
    "frontend": ("frontend-design",),
    "react": ("frontend-design",),
    "vue": ("frontend-design",),
    "css": ("frontend-design",),
    "html": ("frontend-design",),
    "dashboard": ("frontend-design",),
    "portfolio": ("frontend-design",),
    "review": ("code-review-and-quality", "quality-gate-review"),
    "audit": ("code-review-and-quality",),
    "research": ("research", "deep-research"),
    "investigate": ("research", "research-and-log-analysis"),
    "plan": ("planning-and-task-breakdown", "dynamic-planning"),
    "prd": ("create-prd", "phase-prd"),
    "skill": ("find-skills",),
    "skills": ("find-skills",),
}


def _parse_skill_frontmatter(skill_md: Path) -> tuple[str, str]:
    raw = skill_md.read_text(encoding="utf-8", errors="replace")
    name = skill_md.parent.name
    desc = ""
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                stripped = line.strip()
                if stripped.startswith("name:"):
                    val = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                    if val:
                        name = val
                elif stripped.startswith("description:"):
                    val = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                    if val:
                        desc = val
    if not desc:
        for line in raw.splitlines():
            s = line.strip()
            if s and not s.startswith("---") and not s.startswith("#"):
                desc = s[:140]
                break
    return name, desc


def discover_all_skills(
    wf_root: Path, workspace_root: Path | None = None
) -> list[dict[str, str]]:
    """Discover built-in (`skills/`), downloaded (`.agents/skills/`), and workspace skills."""
    roots: list[tuple[str, Path]] = [
        ("builtin", wf_root / "skills"),
        ("downloaded", wf_root / ".agents" / "skills"),
    ]
    if workspace_root is not None and workspace_root.resolve() != wf_root.resolve():
        roots.append(("workspace", workspace_root / "skills"))
        roots.append(("workspace", workspace_root / ".agents" / "skills"))

    by_name: dict[str, dict[str, str]] = {}
    for source, base_dir in roots:
        if not base_dir.is_dir():
            continue
        for skill_md in sorted(base_dir.glob("*/SKILL.md")):
            name, desc = _parse_skill_frontmatter(skill_md)
            by_name[name] = {
                "name": name,
                "description": desc,
                "path": str(skill_md),
                "dir": str(skill_md.parent),
                "source": source,
            }
    return [by_name[k] for k in sorted(by_name.keys())]


def match_skills_for_intent(
    skills: list[dict[str, str]],
    intent_text: str,
    *,
    max_skills: int = 4,
) -> list[dict[str, str]]:
    """Autoload the most relevant skills matching what the user wants."""
    raw = (intent_text or "").strip().lower()
    if not raw or not skills:
        return []
    tokens = [
        tok for tok in re.findall(r"[a-z0-9]+", raw) if len(tok) >= 2 and tok not in _SKILL_STOPWORDS
    ]
    if not tokens:
        return []

    boosted: set[str] = set()
    for tok in tokens:
        for hint in _DOMAIN_SKILL_HINTS.get(tok, ()):
            boosted.add(hint)

    scored: list[tuple[int, str, dict[str, str]]] = []
    for sk in skills:
        name = sk.get("name", "").lower()
        desc = sk.get("description", "").lower()
        name_tokens = set(re.findall(r"[a-z0-9]+", name))
        desc_tokens = set(re.findall(r"[a-z0-9]+", desc))
        score = 0
        if name in boosted:
            score += 5
        for tok in tokens:
            if tok in name_tokens:
                score += 3
            elif tok in desc_tokens:
                score += 1
        if score > 0:
            scored.append((score, name, sk))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[:max_skills]]


_KNOWN_SKILL_INSTALL_HINTS: dict[str, str] = {
    "fastapi-templates": "npx skills add wshobson/agents --skill fastapi-templates",
    "sql-optimization-patterns": "npx skills add wshobson/agents --skill sql-optimization-patterns",
    "python-testing-patterns": "npx skills add wshobson/agents --skill python-testing-patterns",
    "frontend-design": "npx skills add anthropics/skills --skill frontend-design",
    "code-review-and-quality": "npx skills add addyosmani/agent-skills --skill code-review-and-quality",
    "planning-and-task-breakdown": "npx skills add addyosmani/agent-skills --skill planning-and-task-breakdown",
    "research": "npx skills add mattpocock/skills --skill research",
    "find-skills": "npx skills add vercel-labs/skills --skill find-skills",
}


def detect_skill_status_for_intent(
    wf_root: Path,
    intent_text: str,
    *,
    workspace_root: Path | None = None,
    max_skills: int = 4,
) -> dict[str, Any]:
    """Auto-detect matching skills for CEO intent and report installed vs missing status."""
    all_skills = discover_all_skills(wf_root, workspace_root)
    by_name = {sk["name"].lower(): sk for sk in all_skills}
    matched_installed = match_skills_for_intent(all_skills, intent_text, max_skills=max_skills)

    tokens = [
        tok
        for tok in re.findall(r"[a-z0-9]+", (intent_text or "").lower())
        if len(tok) >= 2 and tok not in _SKILL_STOPWORDS
    ]
    recommended_names: list[str] = []
    for tok in tokens:
        for hint in _DOMAIN_SKILL_HINTS.get(tok, ()):
            if hint not in recommended_names:
                recommended_names.append(hint)

    installed_list: list[dict[str, str]] = []
    seen_installed: set[str] = set()
    for sk in matched_installed:
        nm = sk["name"]
        if nm not in seen_installed:
            seen_installed.add(nm)
            installed_list.append({"name": nm, "source": sk["source"], "path": sk["path"]})
    for rec in recommended_names:
        if rec in by_name and rec not in seen_installed:
            sk = by_name[rec]
            seen_installed.add(rec)
            installed_list.append({"name": sk["name"], "source": sk["source"], "path": sk["path"]})

    missing_list: list[dict[str, str]] = []
    for rec in recommended_names:
        if rec not in by_name:
            install_cmd = _KNOWN_SKILL_INSTALL_HINTS.get(rec, f"npx skills find {rec}")
            missing_list.append({"name": rec, "install_hint": install_cmd})

    lines = ["[Assistant AI — Skill Auto-Detection (`技能自動偵測`)]"]
    if installed_list:
        inst_str = ", ".join(f"{s['name']} ({s['source']})" for s in installed_list)
        lines.append(f"  ✅ Installed (ရှိပြီးသား / 已安裝): {inst_str}")
    else:
        lines.append("  ℹ️ Installed (ရှိပြီးသား / 已安裝): သီးသန့် ကိုက်ညီသော Skill မတွေ့ပါ (General rules ဖြင့် လုပ်ဆောင်ပါမည်)")
    if missing_list:
        miss_str = ", ".join(s["name"] for s in missing_list)
        lines.append(f"  ⚠️ Not Installed (မရှိသေးပါ / 尚未安裝): {miss_str}")
        for m in missing_list:
            lines.append(f"     -> Install: `{m['install_hint']}`")
    else:
        lines.append("  ✅ Missing Skills (မရှိသေးသော Skill): မရှိပါ — အားလုံး အသင့်ရှိနေပါပြီ။")

    return {
        "intent": intent_text,
        "total_discovered": len(all_skills),
        "installed_skills": installed_list,
        "missing_skills": missing_list,
        "summary_message": "\n".join(lines),
    }


def format_autoloaded_skills_markdown(
    all_skills: list[dict[str, str]],
    matched_skills: list[dict[str, str]],
    intent_text: str,
) -> str:
    """Render available skills catalog + autoloaded SKILL.md rules for the user's intent."""
    lines = ["## Project Skills & User-Intent Autoloader (`專案技能自動載入`)"]
    if intent_text:
        lines.append(f"- Active User Intent: `{intent_text}`")
    lines.append(f"- Discovered Skills: {len(all_skills)} total")
    for sk in all_skills:
        lines.append(f"  - `{sk['name']}` ({sk['source']}): {sk['description'][:120]}")

    if matched_skills:
        lines.append("\n### Autoloaded Skills for Current User Intent")
        for sk in matched_skills:
            p = Path(sk["path"])
            body = p.read_text(encoding="utf-8", errors="replace").strip() if p.is_file() else ""
            if len(body) > 2500:
                body = body[:2500] + "\n...(truncated; read full SKILL.md if needed)"
            lines.append(f"\n#### Skill: `{sk['name']}` (`{sk['source']}`)\n\n{body}")
    return "\n".join(lines)

SUBAGENT_SPECS: tuple[tuple[str, str, int, str, str], ...] = (
    (
        "wf-assistant",
        "Chief of Staff & Gatekeeper. Clarifies what the CEO means/needs across all domains before approval.",
        1,
        "Read, Grep, Glob",
        "Ask concise clarifying questions in Burmese to confirm CEO intent, scope, and constraints across any task type (bugfix, backend, automation, research, general, or UI only if requested). Draft a StructuredContextPayload and obtain explicit CEO approval.",
    ),
    (
        "wf-manager",
        "Orchestrator & Dynamic Planner. Breaks approved directives into gated Staff steps.",
        1,
        "Read, Grep, Glob, Bash",
        "Verify CEO approval, maintain Dynamic Plan, enforce max 2 retries Circuit Breaker.",
    ),
    (
        "wf-researcher",
        "Log analysis & root-cause research. Use when investigating errors or reading docs.",
        2,
        "Read, Grep, Glob",
        "Inspect logs/docs safely and return evidence-backed root-cause findings.",
    ),
    (
        "wf-coder",
        "Minimal code fixes & sandboxed test verification. Never touch protected data paths.",
        2,
        "Read, Edit, Write, Bash",
        "Write minimal targeted patches and run unit tests without mutating protected data.",
    ),
    (
        "wf-reviewer",
        "Security & AST code quality critic. Reviews diffs before completion.",
        2,
        "Read, Grep, Glob",
        "Audit code changes for security risks, path traversal, and quality issues.",
    ),
    (
        "wf-tutor",
        "Bilingual CS & Math tutor (Burmese primary + Traditional Chinese academic terms).",
        2,
        "Read, Grep",
        "Explain concepts simply in Burmese paired with Traditional Chinese (TOCFL B1) terms.",
    ),
)


def _pick_tier_model(wf_root: Path, tier: int) -> str:
    cfg_path = wf_root / "config" / "model_tiers.yaml"
    if not cfg_path.is_file():
        return "claude-sonnet-5-5" if tier == 1 else "gemini-3.5-flash-lite"
    cfg = load_tier_config(cfg_path)
    key = "tier_1_orchestrators" if tier == 1 else "tier_2_staff_executors"
    models = cfg.get(key, {}).get("models", [])
    if models and isinstance(models[0], dict):
        return str(models[0].get("model", "gemini-3.5-flash-lite"))
    return "claude-sonnet-5-5" if tier == 1 else "gemini-3.5-flash-lite"


def build_claude_settings(protected: tuple[str, ...]) -> dict[str, Any]:
    """Convert protected data patterns into enforced Claude `permissions.deny` rules."""
    deny: list[str] = []
    for pat in protected:
        clean = pat[2:] if pat.startswith("./") else pat.lstrip("/")
        ops = ("Read", "Edit", "Write") if clean.startswith(".env") else ("Edit", "Write")
        for op in ops:
            deny.append(f"{op}(./{clean})")
    return {
        "permissions": {
            "deny": deny,
            "allow": ["Read(./**)"],
        }
    }


def _render_subagent_md(
    name: str, desc: str, model: str, tools: str, guidance: str
) -> str:
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {desc}\n"
        f"model: {model}\n"
        f"tools: {tools}\n"
        f"---\n"
        f"# {name}\n\n"
        f"{guidance}\n\n"
        "Language Profile (Mandatory): Primary Burmese (မြန်မာစာ), "
        "pair CS/Math terms with Traditional Chinese (繁體中文, TOCFL B1), "
        "keep English simple.\n"
    )


def _copy_skills_and_subagents(
    wf_root: Path,
    skills_dst: Path,
    agents_dst: Path,
    *,
    workspace_root: Path | None = None,
) -> tuple[int, int]:
    skills_dst.mkdir(parents=True, exist_ok=True)
    agents_dst.mkdir(parents=True, exist_ok=True)
    discovered = discover_all_skills(wf_root, workspace_root)
    skill_count = 0
    for sk in discovered:
        src_dir = Path(sk["dir"])
        dst_dir = skills_dst / sk["name"]
        dst_dir.mkdir(parents=True, exist_ok=True)
        for md_file in sorted(src_dir.glob("*.md")):
            (dst_dir / md_file.name).write_text(
                md_file.read_text(encoding="utf-8", errors="replace"), encoding="utf-8"
            )
        skill_count += 1

    t1_model = _pick_tier_model(wf_root, 1)
    t2_model = _pick_tier_model(wf_root, 2)
    agent_count = 0
    for name, desc, tier, tools, guidance in SUBAGENT_SPECS:
        model = t1_model if tier == 1 else t2_model
        body = _render_subagent_md(name, desc, model, tools, guidance)
        (agents_dst / f"{name}.md").write_text(body, encoding="utf-8")
        agent_count += 1
    return skill_count, agent_count


def render_claude_assets(
    wf_root: Path,
    state_dir: Path,
    protected: tuple[str, ...],
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    home = state_dir / "claude"
    home.mkdir(parents=True, exist_ok=True)
    claude_md = wf_root / "CLAUDE.md"
    if claude_md.is_file():
        (home / "CLAUDE.md").write_text(
            claude_md.read_text(encoding="utf-8"), encoding="utf-8"
        )
    s_cnt, a_cnt = _copy_skills_and_subagents(
        wf_root, home / "skills", home / "agents", workspace_root=workspace_root
    )
    settings_path = home / "settings.json"
    settings_obj = build_claude_settings(protected)
    settings_path.write_text(json.dumps(settings_obj, indent=2) + "\n", encoding="utf-8")
    mcp_cfg_path = home / "mcp_config.json"
    mcp_cfg = {
        "mcpServers": {
            "workforce": {
                "command": "python3",
                "args": [str(wf_root / "mcp_server.py")],
            }
        }
    }
    mcp_cfg_path.write_text(json.dumps(mcp_cfg, indent=2) + "\n", encoding="utf-8")
    return {
        "config_dir": str(home),
        "settings_path": str(settings_path),
        "mcp_config_path": str(mcp_cfg_path),
        "skills_count": s_cnt,
        "agents_count": a_cnt,
        "deny_rules_count": len(settings_obj["permissions"]["deny"]),
    }


def render_opencode_assets(
    wf_root: Path,
    state_dir: Path,
    context_md_path: Path,
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    xdg_home = state_dir / "xdg"
    oc_dir = xdg_home / "opencode"
    s_cnt, a_cnt = _copy_skills_and_subagents(
        wf_root, oc_dir / "skills", oc_dir / "agent", workspace_root=workspace_root
    )
    oc_cfg = {
        "$schema": "https://opencode.ai/config.json",
        "instructions": [str(context_md_path)],
        "mcp": {
            "workforce": {
                "type": "local",
                "command": ["python3", str(wf_root / "mcp_server.py")],
                "enabled": True,
            }
        },
    }
    cfg_json = json.dumps(oc_cfg, indent=2) + "\n"
    cfg_path = state_dir / "opencode.json"
    cfg_path.write_text(cfg_json, encoding="utf-8")
    oc_dir.mkdir(parents=True, exist_ok=True)
    (oc_dir / "opencode.json").write_text(cfg_json, encoding="utf-8")
    return {
        "xdg_config_home": str(xdg_home),
        "opencode_config": str(cfg_path),
        "skills_count": s_cnt,
        "agents_count": a_cnt,
    }


def render_cross_platform_manifests(wf_root: Path, state_dir: Path) -> dict[str, str]:
    """Generate cross-platform plugin manifests (.claude-plugin, .cursor-plugin, .agents/plugins)."""
    mcp_cmd = {"command": "python3", "args": [str(wf_root / "mcp_server.py")]}
    manifest_body = {
        "name": "personal-ai-workforce",
        "version": "17.0.0",
        "description": "4-Tier Personal AI Workforce (PGS v1, DeepResearch, FrontendDesign, UIReview)",
        "skills": "./skills",
        "mcpServers": {"workforce": mcp_cmd},
    }
    paths: dict[str, str] = {}
    for rel_dir, fname in (
        (".claude-plugin", "plugin.json"),
        (".cursor-plugin", "plugin.json"),
        (".agents/plugins", "workforce.json"),
    ):
        d = state_dir / rel_dir
        d.mkdir(parents=True, exist_ok=True)
        p = d / fname
        p.write_text(json.dumps(manifest_body, indent=2) + "\n", encoding="utf-8")
        paths[rel_dir] = str(p)
    return paths
