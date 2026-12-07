#!/usr/bin/env python3
"""Personal AI Workforce v16 — Interactive Agent CLI Launcher Entrypoint."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from demo import run_demo_simulation
from guardrail_gate import GuardrailViolation, ensure_pgs_ready
from harness.env_loader import load_dotenv_file
from harness.memory.workspace_memory import (
    format_memory_snapshot_markdown,
    open_workspace_memory,
)
from harness.project_bootstrap import bootstrap_project
from launcher import (
    AGENT_PROFILES,
    get_installed_agents,
    launch_agent,
    run_doctor,
    validate_agent_available,
)
from tools.memory_access_tool import make_memory_read_tool, make_memory_write_tool

try:
    from rich.console import Console
    from rich.table import Table

    HAS_RICH = True
except ImportError:
    HAS_RICH = False

MENU_ROWS = [
    ("1", "opencode", "OpenCode CLI", "Open-source AI coding agent"),
    ("2", "claude", "Claude CLI", "Anthropic official CLI"),
    ("3", "qwen", "Qwen-CLI", "Alibaba Qwen coding agent"),
    ("4", "agy", "Agy (Antigravity)", "Antigravity CLI agent"),
    ("5", "demo", "Demo Simulation", "Local 4-Tier workflow demo"),
    ("q", "quit", "Quit", "Exit launcher"),
]


def show_menu() -> str:
    if HAS_RICH:
        console = Console()
        table = Table(title="Personal AI Workforce v16 — Agent CLI Launcher")
        table.add_column("#", style="bold cyan")
        table.add_column("Agent CLI", style="bold green")
        table.add_column("Status")
        table.add_column("Description")
        for key, slug, label, desc in MENU_ROWS:
            if slug in AGENT_PROFILES:
                ok = validate_agent_available(AGENT_PROFILES[slug])
                status = "[green]Installed[/]" if ok else "[yellow]Not Found[/]"
            else:
                status = "[cyan]Built-in[/]"
            table.add_row(key, label, status, desc)
        console.print(table)
        return console.input("[bold yellow]ရွေးချယ်ပါ (1-5/q): [/]").strip().lower()

    print("\n=== Personal AI Workforce v16 — Agent CLI Launcher ===")
    for key, slug, label, desc in MENU_ROWS:
        if slug in AGENT_PROFILES:
            status = "Installed" if validate_agent_available(AGENT_PROFILES[slug]) else "Not Found"
        else:
            status = "Built-in"
        print(f"  [{key}] {label:<18} ({status:<9}) — {desc}")
    return input("ရွေးချယ်ပါ (1-5/q): ").strip().lower()


def run_memory_read(root: Path, ws_root: Path | None, query: str) -> int:
    ctx, ltm, vec = open_workspace_memory(root, ws_root)
    print(format_memory_snapshot_markdown(root, ws_root, recent_limit=8))
    data = make_memory_read_tool(ltm, vec)(query)
    print()
    print(f"### Semantic Matches for: {query}")
    hits = data.get("semantic_hits") or []
    if not hits:
        print("- _(No semantic matches in the persisted vector index.)_")
    for hit in hits:
        meta = hit.get("metadata", {})
        score = hit.get("score", 0)
        print(f"- `{score}` **{meta.get('topic', 'episode')}**: {hit.get('text', '')[:160]}")
    print(f"- Workspace scope: `{ctx.workspace_slug}`")
    return 0


def run_memory_write(
    root: Path, ws_root: Path | None, topic: str, summary: str, approved: bool
) -> int:
    if not approved:
        print("[!] Memory write blocked: CEO approval required. Re-run with --approve.")
        return 2
    ctx, ltm, vec = open_workspace_memory(root, ws_root)
    result = make_memory_write_tool(ltm, vec)(
        topic,
        summary,
        tags=["cli"],
        ceo_approved=True,
        workspace=ctx.workspace_slug,
    )
    print(f"[DONE] Memory saved to `{ctx.long_term_path}`: {result['topic']}")
    print(f"[DONE] Vector index updated: `{ctx.vector_index_path}` (doc={result['doc_id']})")
    return 0


def run_research(root: Path, ws_root: Path | None, query: str) -> int:
    from tools.deep_research_tool import make_deep_research_tool
    from tools.hybrid_rag_tool import make_hybrid_rag_tool
    from tools.web_search_tool import web_search

    target = ws_root or root
    rag_fn = make_hybrid_rag_tool(target)
    research = make_deep_research_tool(
        web_search, rag_fn=rag_fn, docs_dir=str(target / "docs")
    )
    result = research(query)
    print(result.get("report_markdown", ""))
    if not result.get("cross_verified"):
        print("[!] Cross-verification failed: fewer than 2 independent sources found.")
        return 1
    return 0


def run_bootstrap(root: Path, target_dir: Path) -> int:
    try:
        result = bootstrap_project(root, target_dir)
    except GuardrailViolation as exc:
        print(f"[!] PGS gate blocked bootstrap: {exc}")
        return 1
    print(f"[DONE] PRD: {result['prd_path']}")
    print(f"[DONE] Project book: {result['project_book_dir']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Personal AI Workforce v17 CLI Launcher")
    parser.add_argument("--agent", choices=list(AGENT_PROFILES.keys()))
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Target existing project directory (Pattern B zero-pollution mode)",
    )
    parser.add_argument(
        "--create-branch",
        default=None,
        help="Optional new git branch to create in target workspace before launch",
    )
    parser.add_argument(
        "--intent",
        default=None,
        help="Optional user goal/intent to autoload matching built-in & downloaded skills",
    )
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--doctor", action="store_true", help="Diagnose CLI asset wiring")
    parser.add_argument(
        "--print-launch", action="store_true", help="Print launch argv without running"
    )
    parser.add_argument("--memory-read", metavar="QUERY", default=None)
    parser.add_argument(
        "--memory-write",
        nargs=2,
        metavar=("TOPIC", "SUMMARY"),
        default=None,
        help="Persist a CEO-approved memory episode (requires --approve)",
    )
    parser.add_argument(
        "--approve", action="store_true", help="CEO approval flag for --memory-write"
    )
    parser.add_argument("--research", metavar="QUERY", default=None)
    parser.add_argument("--bootstrap", type=Path, metavar="PROJECT_DIR", default=None)
    args = parser.parse_args(argv)

    root = Path(__file__).parent.resolve()
    load_dotenv_file(root / ".env")
    ws_root = args.workspace.resolve() if args.workspace else None

    if args.approve and not args.memory_write:
        print("[!] --approve requires --memory-write TOPIC SUMMARY.")
        return 2
    if args.memory_read is not None:
        return run_memory_read(root, ws_root, args.memory_read)
    if args.memory_write:
        return run_memory_write(
            root, ws_root, args.memory_write[0], args.memory_write[1], args.approve
        )
    if args.research:
        return run_research(root, ws_root, args.research)
    if args.bootstrap:
        return run_bootstrap(root, args.bootstrap)

    if args.doctor:
        return run_doctor(root, workspace_root=ws_root, user_intent=args.intent)
    if not (args.demo or args.dry_run or args.print_launch):
        default_proj = ws_root.name if ws_root is not None else root.name
        ensure_pgs_ready(
            root / "PERSONAL_PROFILE.yaml",
            default_project=default_proj,
            preferred_agent=args.agent,
        )
    if args.demo:
        return run_demo_simulation(root, workspace_root=ws_root)

    installed = get_installed_agents()

    if args.agent:
        chosen = AGENT_PROFILES[args.agent]
        if args.dry_run or args.print_launch or validate_agent_available(chosen):
            return launch_agent(
                chosen,
                root,
                workspace_root=ws_root,
                create_branch=args.create_branch,
                dry_run=args.dry_run,
                print_launch=args.print_launch,
                user_intent=args.intent,
            )
        print(f"[!] '{chosen.command[0]}' CLI ကို မတွေ့ပါ။")
        if installed:
            fallback = installed[0]
            print(f"[*] Installed AI Agent CLI ({fallback.display_name}) ဖြင့် ဆက်လုပ်ပါမည်။")
            return launch_agent(
                fallback,
                root,
                workspace_root=ws_root,
                create_branch=args.create_branch,
                dry_run=args.dry_run,
                print_launch=args.print_launch,
                user_intent=args.intent,
            )
        print("[*] Installed AI Agent CLI မရှိပါ — Default built-in workflow ကို run ပါမည်။")
        return run_demo_simulation(root, workspace_root=ws_root)

    if not installed:
        print(
            "[!] Installed AI Agent CLI မတွေ့ပါ (opencode/claude/qwen/agy) — "
            "Default built-in workflow ကို အလိုအလျောက် run ပါမည်။"
        )
        return run_demo_simulation(root, workspace_root=ws_root)

    if os.getenv("AUTO_LAUNCH", "false").lower() == "true":
        default_agent = os.getenv("DEFAULT_AGENT", "opencode").lower()
        if default_agent in AGENT_PROFILES and validate_agent_available(
            AGENT_PROFILES[default_agent]
        ):
            return launch_agent(
                AGENT_PROFILES[default_agent],
                root,
                workspace_root=ws_root,
                create_branch=args.create_branch,
                dry_run=args.dry_run,
                print_launch=args.print_launch,
                user_intent=args.intent,
            )

    if len(installed) == 1:
        only_agent = installed[0]
        print(f"[*] Installed AI Agent CLI ({only_agent.display_name}) ကို အလိုအလျောက် ဖွင့်ပါမည်။")
        return launch_agent(
            only_agent,
            root,
            workspace_root=ws_root,
            create_branch=args.create_branch,
            dry_run=args.dry_run,
            print_launch=args.print_launch,
            user_intent=args.intent,
        )

    mapping = {"1": "opencode", "2": "claude", "3": "qwen", "4": "agy"}
    while True:
        choice = show_menu()
        if choice == "q":
            return 0
        if choice in mapping:
            selected = AGENT_PROFILES[mapping[choice]]
            if not (args.dry_run or args.print_launch or validate_agent_available(selected)):
                print(
                    f"[!] '{selected.command[0]}' CLI မရှိပါ။ "
                    "Installed CLI တစ်ခုခု သို့မဟုတ် [5] Default Demo ကို ရွေးပါ။"
                )
                continue
            return launch_agent(
                selected,
                root,
                workspace_root=ws_root,
                create_branch=args.create_branch,
                dry_run=args.dry_run,
                print_launch=args.print_launch,
                user_intent=args.intent,
            )
        if choice == "5":
            return run_demo_simulation(
                root, workspace_root=ws_root, interactive=sys.stdin.isatty()
            )
        print("[!] မမှန်ကန်သော ရွေးချယ်မှု။ 1 မှ 5 သို့မဟုတ် q ကို ရွေးပါ။")


if __name__ == "__main__":
    sys.exit(main())
