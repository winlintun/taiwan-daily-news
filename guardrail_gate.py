#!/usr/bin/env python3
"""
PGS v1 Guardrail Gate (`guardrail_gate.py`) — v16 Smart Autosuggestion
====================================================================
စည်းမျဉ်း: `PERSONAL_PROFILE.yaml` ရှိ Guardrail တန်ဖိုးများ ပြည့်စုံမှသာ
Code generation / Project bootstrap / Agent launch ကို ခွင့်ပြုသည်။
Title/Project ရိုက်ထည့်လိုက်သည်နှင့် Installed AI Agent CLI (opencode/claude/qwen/agy) ->
`google-genai` (`gemini-3.8-flash`) -> Local Ollama -> Offline Rule (Default)
အဆင့်ဆင့်ဖြင့် မေးခွန်းနှင့် အကြံပြုအဖြေများ ထုတ်ပေးသည်။
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

try:
    import yaml

    HAS_YAML = True
except ImportError:
    HAS_YAML = False


class GuardrailViolation(RuntimeError):
    """Raised when PERSONAL_PROFILE.yaml fails PGS v1 checks."""


def _yaml_quote(value: Any) -> str:
    """Serialize a scalar as a JSON/YAML-safe double-quoted string."""
    return json.dumps(str(value), ensure_ascii=False)


def _strip_yaml_comment(line: str) -> str:
    """Strip a trailing YAML comment while preserving '#' inside quotes."""
    quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if quote is not None:
            if quote == '"' and escaped:
                escaped = False
            elif quote == '"' and ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
        elif ch in {'"', "'"}:
            quote = ch
        elif ch == "#":
            return line[:idx].rstrip()
    return line.rstrip()


def _parse_scalar(val: str) -> Any:
    v = val.strip()
    if len(v) >= 2 and v.startswith('"') and v.endswith('"'):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v[1:-1]
    if len(v) >= 2 and v.startswith("'") and v.endswith("'"):
        return v[1:-1]
    if v.lower() == "true":
        return True
    if v.lower() == "false":
        return False
    try:
        return float(v) if "." in v else int(v)
    except ValueError:
        return v


def _stdlib_parse_yaml(text: str) -> dict[str, Any]:
    """Zero-dependency fallback YAML parser for PERSONAL_PROFILE.yaml."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()

    for idx, raw in enumerate(lines):
        clean = _strip_yaml_comment(raw)
        if not clean.strip():
            continue
        indent = len(clean) - len(clean.lstrip(" "))
        stripped = clean.strip()

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if stripped.startswith("- ") and isinstance(parent, list):
            parent.append(_parse_scalar(stripped[2:]))
        elif ":" in stripped and isinstance(parent, dict):
            k, v = stripped.split(":", 1)
            k = k.strip()
            v_str = v.strip()
            if v_str == "":
                next_is_list = False
                for nxt in lines[idx + 1 :]:
                    nc = _strip_yaml_comment(nxt)
                    if not nc.strip():
                        continue
                    next_is_list = nc.strip().startswith("- ")
                    break
                container: Any = [] if next_is_list else {}
                parent[k] = container
                stack.append((indent, container))
            else:
                parent[k] = _parse_scalar(v_str)
    return root


def load_personal_profile(profile_path: Path) -> dict[str, Any]:
    if not profile_path.is_file():
        raise GuardrailViolation(
            f"PGS Gate Blocked: '{profile_path}' မတွေ့ပါ။ "
            "Guardrail မဖြည့်ရင် ကုဒ် မရေးရ (No Code Before Guardrail)။"
        )
    raw = profile_path.read_text(encoding="utf-8")
    if HAS_YAML:
        loaded = yaml.safe_load(raw)
        if not isinstance(loaded, dict):
            raise GuardrailViolation("PERSONAL_PROFILE.yaml format မှားယွင်းနေပါသည်။")
        return loaded
    return _stdlib_parse_yaml(raw)


def _is_placeholder(val: Any) -> bool:
    if not isinstance(val, str):
        return val is None
    low = val.strip().lower()
    return not low or low in {"todo", "tbd", "placeholder"} or low.startswith("[")


def check(profile_path: Path | None = None) -> dict[str, Any]:
    """
    Validate PERSONAL_PROFILE.yaml against PGS v1 rules.
    Returns parsed profile dict on success; raises GuardrailViolation on failure.
    """
    target = profile_path or (Path(__file__).resolve().parent / "PERSONAL_PROFILE.yaml")
    data = load_personal_profile(target)
    errors: list[str] = []

    if str(data.get("pgs_version", "")).strip() != "1.0":
        errors.append("pgs_version သည် '1.0' ဖြစ်ရမည်။")

    disc = data.get("pre_build_discovery", {})
    if not isinstance(disc, dict):
        errors.append("pre_build_discovery section လိုအပ်ပါသည်။")
    else:
        for req in ("goal", "problem_statement", "success_metric"):
            if _is_placeholder(disc.get(req)):
                errors.append(f"pre_build_discovery.{req} ကို ပြည့်စုံစွာ ဖြည့်ပါ။")

    habits = data.get("habits", {})
    if not isinstance(habits, dict):
        errors.append("habits section လိုအပ်ပါသည်။")
    else:
        cs = habits.get("context_switching", {})
        if cs.get("wip_limit") != 1 or _is_placeholder(cs.get("active_project")):
            errors.append("context_switching: wip_limit=1 နှင့် active_project သတ်မှတ်ရမည်။")

        diy = habits.get("diy_tendency", {})
        tags = set(diy.get("allowed_tags", []))
        if not {"DIY", "BUY", "AGENT", "DELEGATE"}.issubset(tags):
            errors.append("diy_tendency.allowed_tags တွင် DIY/BUY/AGENT/DELEGATE ပါရမည်။")

        perf = habits.get("perfectionism", {})
        tb = perf.get("time_box_hours", 0)
        if not isinstance(tb, (int, float)) or tb <= 0 or tb > 4:
            errors.append("perfectionism.time_box_hours သည် 1 မှ 4 နာရီအတွင်း ဖြစ်ရမည်။")
        if not perf.get("definition_of_done"):
            errors.append("perfectionism.definition_of_done စာရင်း ထည့်သွင်းပါ။")

        leg = habits.get("legacy_habits", {})
        if leg.get("code_style_enforced") is not True:
            errors.append("legacy_habits.code_style_enforced သည် true ဖြစ်ရမည်။")

        shiny = habits.get("shiny_object", {})
        cd = shiny.get("cooldown_days", 0)
        if not isinstance(cd, (int, float)) or cd < 7:
            errors.append("shiny_object.cooldown_days သည် အနည်းဆုံး 7 ရက် ဖြစ်ရမည်။")
        if _is_placeholder(shiny.get("parking_lot_file")):
            errors.append("shiny_object.parking_lot_file သတ်မှတ်ရမည်။")

    if errors:
        raise GuardrailViolation(
            "PGS v1 Guardrail Check မအောင်မြင်ပါ (ကုဒ် မရေးမီ ပြင်ဆင်ပါ):\n  - "
            + "\n  - ".join(errors)
        )
    return data


def _ask_non_empty(
    label: str, default: str, input_fn: Any
) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        ans = str(input_fn(f"  {label}{suffix}: ")).strip()
        val = ans or default
        if val and not _is_placeholder(val):
            return val
        print("  [!] တန်ဖိုး အလွတ် (သို့) TODO မဖြစ်ရပါ။ ထပ်ဖြည့်ပေးပါ။")


def _extract_json_suggestion(raw_text: str) -> dict[str, str] | None:
    match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    required = ("goal_q", "goal", "problem_q", "problem", "user", "metric")
    if isinstance(parsed, dict) and all(
        isinstance(parsed.get(k), str) and parsed[k].strip() for k in required
    ):
        out = {k: parsed[k].strip() for k in required}
        for opt_k, fallback_v in (
            ("tdd_plan", "RED: write failing pytest case -> GREEN: minimal fix -> REFACTOR"),
            ("frontend_ui_ux", "Clean accessible UI (max 2 fonts, tabular-nums, reduced-motion)"),
            ("backend_api", "Typed REST/service endpoints with schema validation & error handling"),
        ):
            val = parsed.get(opt_k)
            out[opt_k] = val.strip() if isinstance(val, str) and val.strip() else fallback_v
        return out
    return None


def _build_autosuggest_prompt(title: str, readme_hint: str = "") -> str:
    ctx = f" (Workspace context: {readme_hint})" if readme_hint else ""
    return (
        f"You are a senior full-stack & TDD software architect. Given the project/goal: '{title}'{ctx}.\n"
        "Return ONLY a valid JSON object (no markdown fences, no extra text) with these exact keys:\n"
        '{"goal_q": "Specific Burmese + English question asking the Goal", '
        '"goal": "Concise 1-sentence actionable technical goal", '
        '"problem_q": "Specific Burmese + English question asking the Error / Problem Statement", '
        '"problem": "Concise 1-sentence error/problem diagnosis", '
        '"user": "Primary target user role", '
        '"tdd_plan": "RED failing test -> GREEN minimal implementation -> REFACTOR plan", '
        '"frontend_ui_ux": "Frontend & UI/UX design plan (or N/A if backend-only)", '
        '"backend_api": "Backend & API architecture/endpoint plan (or N/A if UI-only)", '
        '"metric": "Measurable Definition of Done metric"}'
    )


AGENT_CLI_PROMPT_COMMANDS: dict[str, tuple[str, ...]] = {
    "opencode": ("opencode", "run"),
    "claude": ("claude", "-p"),
    "qwen": ("qwen", "-p"),
    "agy": ("agy", "-p"),
}


def _ask_installed_agent_cli_suggestion(
    title: str,
    readme_hint: str = "",
    *,
    preferred_agent: str | None = None,
    which_fn: Any = None,
    cli_runner: Any = None,
) -> dict[str, str] | None:
    """Tier 0 (Primary): Use an installed AI Agent CLI to autosuggest PGS TODO values."""
    which = which_fn or shutil.which
    order: list[str] = []
    pref = (preferred_agent or os.getenv("DEFAULT_AGENT") or "").strip().lower()
    if pref in AGENT_CLI_PROMPT_COMMANDS:
        order.append(pref)
    for name in AGENT_CLI_PROMPT_COMMANDS:
        if name not in order:
            order.append(name)

    prompt = _build_autosuggest_prompt(title, readme_hint)
    for name in order:
        base_cmd = AGENT_CLI_PROMPT_COMMANDS[name]
        if which(base_cmd[0]) is None:
            continue
        argv = [*base_cmd, prompt]
        try:
            if cli_runner is not None:
                raw_out = str(cli_runner(argv))
            else:
                proc = subprocess.run(
                    argv,
                    capture_output=True,
                    text=True,
                    stdin=subprocess.DEVNULL,
                    timeout=15,
                    check=False,
                )
                if proc.returncode != 0:
                    continue
                raw_out = proc.stdout or ""
            parsed = _extract_json_suggestion(raw_out)
            if parsed is not None:
                parsed["_source"] = f"agent-cli:{name}"
                return parsed
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _ask_gemini_genai_suggestion(title: str, readme_hint: str = "") -> dict[str, str] | None:
    """Tier 1: Official `google-genai` SDK (`gemini-3.8-flash`) autosuggestion."""
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return None
    try:
        from google import genai
    except ImportError:
        return None
    model_name = (
        os.getenv("GEMINI_AUTOSUGGEST_MODEL", "gemini-3.8-flash").strip()
        or "gemini-3.8-flash"
    )
    try:
        client = genai.Client()
        response = client.models.generate_content(
            model=model_name,
            contents=_build_autosuggest_prompt(title, readme_hint),
        )
        text = getattr(response, "text", "") or ""
        parsed = _extract_json_suggestion(text)
        if parsed is not None:
            parsed["_source"] = f"google-genai:{model_name}"
        return parsed
    except Exception:  # noqa: BLE001
        return None


def _ask_ollama_suggestion(title: str, readme_hint: str = "") -> dict[str, str] | None:
    """Tier 2: Local Ollama fallback if GEMINI_API_KEY is absent or offline."""
    base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model_name = os.getenv("OLLAMA_AUTOSUGGEST_MODEL", "qwen2.5:7b")
    payload = json.dumps(
        {
            "model": model_name,
            "prompt": _build_autosuggest_prompt(title, readme_hint),
            "stream": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        parsed = _extract_json_suggestion(str(data.get("response", "")))
        if parsed is not None:
            parsed["_source"] = f"ollama:{model_name}"
        return parsed
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def suggest_pgs_context(
    title: str,
    workspace_dir: Path | None = None,
    *,
    ai_suggester: Any = None,
    preferred_agent: str | None = None,
    use_agent_cli: bool = True,
    which_fn: Any = None,
    cli_runner: Any = None,
) -> dict[str, str]:
    """
    4-Layer Hybrid Autosuggestion Engine:
    1. Installed AI Agent CLI (`opencode`, `claude`, `qwen`, `agy`)
    2. `google-genai` (`gemini-3.8-flash` via GEMINI_API_KEY)
    3. Local Ollama (`http://127.0.0.1:11434`)
    4. Offline Smart Keyword Rules (Zero-Dependency Default)
    """
    readme_hint = ""
    if workspace_dir and (workspace_dir / "README.md").is_file():
        lines = [
            ln.strip("# ").strip()
            for ln in (workspace_dir / "README.md")
            .read_text(encoding="utf-8", errors="ignore")
            .splitlines()[:5]
            if ln.strip() and not ln.startswith("```")
        ]
        if lines:
            readme_hint = lines[0][:100]

    if ai_suggester is not None:
        custom = ai_suggester(title, readme_hint)
        if isinstance(custom, dict) and all(
            k in custom for k in ("goal_q", "goal", "problem_q", "problem", "user", "metric")
        ):
            custom.setdefault("_source", "custom-ai")
            return custom

    if use_agent_cli:
        cli_sug = _ask_installed_agent_cli_suggestion(
            title,
            readme_hint,
            preferred_agent=preferred_agent,
            which_fn=which_fn,
            cli_runner=cli_runner,
        )
        if cli_sug is not None:
            return cli_sug

    gem = _ask_gemini_genai_suggestion(title, readme_hint)
    if gem is not None:
        return gem

    oll = _ask_ollama_suggestion(title, readme_hint)
    if oll is not None:
        return oll

    t = title.lower()
    if any(k in t for k in ("fix", "bug", "error", "debug", "issue")):
        return {
            "_source": "offline-rule:bugfix",
            "goal_q": "Goal (ဘယ် Bug / Error ကို အပြီးသတ် ရှင်းမလဲ?)",
            "goal": f"Fix root cause and add regression test for {title}",
            "problem_q": "Problem / Error Statement (လက်ရှိ ဘာကြောင့် Error တက်နေတာလဲ?)",
            "problem": readme_hint or f"Unexpected runtime/logic error occurring in {title}",
            "user": "System Maintainer / End Users",
            "tdd_plan": f"RED: reproduce {title} error in pytest -> GREEN: minimal patch -> REFACTOR",
            "frontend_ui_ux": "Preserve UI error states & user feedback without regressions",
            "backend_api": "Validate error handling, status codes, and retry/timeout guardrails",
            "metric": "Reproduced bug passes unit test with 0 regressions",
        }
    if any(k in t for k in ("bot", "agent", "mcp", "ai", "llm", "n8n")):
        return {
            "_source": "offline-rule:agent",
            "goal_q": "Goal (ဒီ AI/Automation Agent က ဘာအလုပ်ကို အလိုအလျောက် လုပ်ပေးမလဲ?)",
            "goal": f"Automate workflow and tool execution for {title}",
            "problem_q": "Problem / Error Statement (လက်ရှိ Manual လုပ်နေရတဲ့ ဘယ်အပိုင်းကို လျှော့ချမလဲ?)",
            "problem": readme_hint or f"Manual repetitive steps and lack of guardrails in {title}",
            "user": "CEO / Developer",
            "tdd_plan": f"RED: failing tool/MCP contract test for {title} -> GREEN: implement -> REFACTOR",
            "frontend_ui_ux": "CLI / Dashboard status view with clear HITL approval prompts",
            "backend_api": "MCP JSON-RPC / FastAPI tool endpoints with budget & permission guards",
            "metric": "End-to-end agent flow runs within 2h time-box and passes safety checks",
        }
    if any(k in t for k in ("api", "backend", "db", "sql", "server")):
        return {
            "_source": "offline-rule:backend",
            "goal_q": "Goal (ဘယ် Endpoint / Data Pipeline ကို တည်ဆောက်မလဲ?)",
            "goal": f"Build reliable backend service and validated schema for {title}",
            "problem_q": "Problem / Error Statement (Data စီးဆင်းမှု သို့မဟုတ် API မှာ ဘာလိုအပ်နေလဲ?)",
            "problem": readme_hint or f"Missing or unvalidated backend API/storage handling for {title}",
            "user": "Frontend Client / API Consumers",
            "tdd_plan": f"RED: failing API contract & DB pytest for {title} -> GREEN: implement -> REFACTOR",
            "frontend_ui_ux": "Expose clean JSON schema & OpenAPI docs for frontend consumption",
            "backend_api": f"Typed FastAPI endpoints, Pydantic validation, and indexed DB queries for {title}",
            "metric": "All API endpoints return expected status codes and pass integration tests",
        }
    if any(k in t for k in ("ui", "gui", "web", "dashboard", "vue", "react", "frontend")):
        return {
            "_source": "offline-rule:frontend",
            "goal_q": "Goal (အသုံးပြုသူ မြင်ရမယ့် ဘယ် Feature / Screen ကို လုပ်မလဲ?)",
            "goal": f"Implement clean, responsive interface for {title}",
            "problem_q": "Problem / Error Statement (လက်ရှိ UI/UX မှာ ဘာအခက်အခဲ ရှိနေလဲ?)",
            "problem": readme_hint or f"Slow or missing user interface workflow in {title}",
            "user": "End Users",
            "tdd_plan": f"RED: failing component/UI review test for {title} -> GREEN: build UI -> REFACTOR",
            "frontend_ui_ux": "Tailored visual hierarchy, <=2 fonts, tabular-nums, prefers-reduced-motion",
            "backend_api": "Typed REST/JSON data contract with loading & error states",
            "metric": "UI renders without console errors and completes user flow smoothly",
        }
    return {
        "_source": "offline-rule:general",
        "goal_q": "Goal (目標 — အဓိက ရည်မှန်းချက်)",
        "goal": readme_hint or f"Deliver working MVP for {title}",
        "problem_q": "Problem / Error Statement (問題陳述 — ဘယ်ပြဿနာဖြေရှင်းမလဲ)",
        "problem": f"Need structured, tested implementation for {title}",
        "user": "CEO / Developer",
        "tdd_plan": f"RED: failing pytest for {title} -> GREEN: minimal MVP -> REFACTOR",
        "frontend_ui_ux": "Clean accessible UI/UX following frontend-design discipline",
        "backend_api": "Modular backend/API with strict input validation and audit logging",
        "metric": "All unit tests pass with zero data loss",
    }


def prompt_and_fill_profile(
    profile_path: Path,
    *,
    default_project: str = "",
    input_fn: Any = input,
    ai_suggester: Any = None,
    preferred_agent: str | None = None,
    use_agent_cli: bool = True,
    which_fn: Any = None,
    cli_runner: Any = None,
) -> dict[str, Any]:
    """Interactively collect missing/TODO PGS v1 fields with Title-driven Autosuggestion."""
    print("\n=== [Phase 0: PGS v1 Guardrail Setup — 個人護欄檢查] ===")
    print("ကုဒ်/Agent မစမီ လိုအပ်သော PGS အချက်အလက်များကို ဖြည့်စွက်ပေးပါ-")

    existing: dict[str, Any] = {}
    if profile_path.is_file():
        existing = load_personal_profile(profile_path)
    disc = existing.get("pre_build_discovery", {}) if isinstance(existing, dict) else {}
    cs = (
        existing.get("habits", {}).get("context_switching", {})
        if isinstance(existing, dict)
        else {}
    )

    cur_owner = str(existing.get("owner", ""))
    owner = (
        cur_owner
        if not _is_placeholder(cur_owner)
        else _ask_non_empty("Owner (သင့်နာမည် / GitHub username)", "", input_fn)
    )
    cur_proj = str(cs.get("active_project", ""))
    active_project = (
        cur_proj
        if not _is_placeholder(cur_proj)
        else _ask_non_empty(
            "Project / Task Title (WIP=1 — 進行中專案)", default_project, input_fn
        )
    )

    ws_hint = (
        Path(default_project).resolve()
        if default_project and Path(default_project).exists()
        else None
    )
    sug = suggest_pgs_context(
        active_project,
        ws_hint,
        ai_suggester=ai_suggester,
        preferred_agent=preferred_agent,
        use_agent_cli=use_agent_cli,
        which_fn=which_fn,
        cli_runner=cli_runner,
    )
    src_label = sug.get("_source", "auto")
    print(
        f"\n  [Auto-Suggestion ({src_label})] '{active_project}' အတွက် အကြံပြုချက်များ "
        "(Enter နှိပ်၍ လက်ခံနိုင်သည်):"
    )

    cur_goal = str(disc.get("goal", ""))
    goal = (
        cur_goal
        if not _is_placeholder(cur_goal)
        else _ask_non_empty(sug["goal_q"], sug["goal"], input_fn)
    )
    cur_prob = str(disc.get("problem_statement", ""))
    problem = (
        cur_prob
        if not _is_placeholder(cur_prob)
        else _ask_non_empty(sug["problem_q"], sug["problem"], input_fn)
    )
    cur_user = str(disc.get("target_user", ""))
    target_user = (
        cur_user
        if not _is_placeholder(cur_user)
        else _ask_non_empty("Target User (目標使用者)", sug["user"], input_fn)
    )
    cur_metric = str(disc.get("success_metric", ""))
    metric = (
        cur_metric
        if not _is_placeholder(cur_metric)
        else _ask_non_empty("Success Metric (成功指標)", sug["metric"], input_fn)
    )
    tdd_plan = str(disc.get("tdd_plan", ""))
    if _is_placeholder(tdd_plan):
        tdd_plan = sug.get(
            "tdd_plan", "RED: write failing pytest -> GREEN: minimal fix -> REFACTOR"
        )
    frontend_ui_ux = str(disc.get("frontend_ui_ux", ""))
    if _is_placeholder(frontend_ui_ux):
        frontend_ui_ux = sug.get(
            "frontend_ui_ux", "Clean accessible UI (max 2 fonts, tabular-nums, reduced-motion)"
        )
    backend_api = str(disc.get("backend_api", ""))
    if _is_placeholder(backend_api):
        backend_api = sug.get(
            "backend_api", "Typed backend/API endpoints with schema validation & error handling"
        )
    print(f"  [Auto-Plan] TDD Plan       : {tdd_plan}")
    print(f"  [Auto-Plan] Frontend/UI-UX : {frontend_ui_ux}")
    print(f"  [Auto-Plan] Backend/API    : {backend_api}")

    lines_out = [
        "# Personal Guardrail Standard (PGS v1 — 個人護欄標準)",
        'pgs_version: "1.0"',
        f"owner: {_yaml_quote(owner)}",
        "",
        "pre_build_discovery:",
        f"  goal: {_yaml_quote(goal)}",
        f"  problem_statement: {_yaml_quote(problem)}",
        f"  target_user: {_yaml_quote(target_user)}",
        f"  tdd_plan: {_yaml_quote(tdd_plan)}",
        f"  frontend_ui_ux: {_yaml_quote(frontend_ui_ux)}",
        f"  backend_api: {_yaml_quote(backend_api)}",
        f"  success_metric: {_yaml_quote(metric)}",
        "  non_goals:",
        '    - "Unapproved production database schema mutations"',
        '    - "Unsandboxed execution of untrusted code"',
        "",
        "habits:",
        "  context_switching:",
        "    wip_limit: 1",
        f"    active_project: {_yaml_quote(active_project)}",
        "  diy_tendency:",
        "    require_task_tag: true",
        "    allowed_tags:",
        '      - "DIY"',
        '      - "BUY"',
        '      - "AGENT"',
        '      - "DELEGATE"',
        "  perfectionism:",
        "    time_box_hours: 2",
        "    definition_of_done:",
        '      - "Core functionality works and passes unit tests"',
        '      - "No linters/security blockers (ruff, mypy, bandit)"',
        "  legacy_habits:",
        "    code_style_enforced: true",
        "    linters:",
        '      - "ruff"',
        '      - "mypy"',
        '      - "bandit"',
        "  shiny_object:",
        '    parking_lot_file: "ideas/parking_lot.md"',
        "    cooldown_days: 7",
    ]
    content = "\n".join(lines_out) + "\n"
    profile_path.write_text(content, encoding="utf-8")
    validated = check(profile_path)
    print(f"[PGS v1 PASS] Saved '{profile_path.name}' for project '{active_project}'.")
    return validated


def ensure_pgs_ready(
    profile_path: Path,
    *,
    default_project: str = "",
    input_fn: Any = input,
    preferred_agent: str | None = None,
    use_agent_cli: bool = True,
    which_fn: Any = None,
    cli_runner: Any = None,
) -> dict[str, Any]:
    """Run PGS v1 check; if incomplete/TODO, prompt interactively to fill it."""
    try:
        data = check(profile_path)
        active = data["habits"]["context_switching"]["active_project"]
        print(f"[PGS v1 PASS] Active Project: {active} | WIP Limit: 1")
        return data
    except GuardrailViolation:
        return prompt_and_fill_profile(
            profile_path,
            default_project=default_project,
            input_fn=input_fn,
            preferred_agent=preferred_agent,
            use_agent_cli=use_agent_cli,
            which_fn=which_fn,
            cli_runner=cli_runner,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate PGS v1 PERSONAL_PROFILE.yaml")
    parser.add_argument(
        "--profile", type=Path, default=None, help="Path to PERSONAL_PROFILE.yaml"
    )
    args = parser.parse_args(argv)
    try:
        profile = check(args.profile)
    except GuardrailViolation as exc:
        print(f"[BLOCKED] {exc}", file=sys.stderr)
        return 1
    active = profile["habits"]["context_switching"]["active_project"]
    print(f"[PGS v1 PASS] Active Project: {active} | WIP Limit: 1 | Cooldown: 7d")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
