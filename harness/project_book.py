"""Project Book runtime writer — scaffolds and updates living project documents."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_BOOK_SECTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "01_project_charter.md": (
        "Project Charter & CSFs",
        (
            "Purpose",
            "Problem Statement",
            "Target User",
            "Success Metric / CSFs",
            "Non-Goals",
            "Stakeholders & Roles",
        ),
    ),
    "02_project_plan.md": (
        "Project Plan (v16)",
        ("Current Scope", "Approved Plan", "Out of Scope", "Definition of Done"),
    ),
    "03_key_action_planner.md": (
        "Key Action Planner",
        ("Key Actions", "Owners", "Done-When Criteria"),
    ),
    "04_key_staffing_log.md": (
        "Key Staffing Log",
        ("Roster", "Delegation Policy", "Budget Tiers"),
    ),
    "05_project_calendar.md": (
        "Project Calendar",
        ("Milestones", "Timebox Policy", "Status Cadence"),
    ),
    "06_change_control_log.md": (
        "Change Control Log",
        ("Change Requests", "CEO Approval Log", "Rollback Plan"),
    ),
    "07_risk_register.md": (
        "Risk Register",
        ("Risk Register", "Escalation Triggers", "Open Blockers"),
    ),
    "08_quality_log.md": (
        "Quality Log",
        ("TDD Policy", "Verification Commands", "Quality Gates"),
    ),
    "09_communication_plan.md": (
        "Communication Plan",
        ("Status Updates", "Escalation Path", "Decision Log"),
    ),
    "10_status_dashboard.md": (
        "Project Status Dashboard",
        ("Current Status", "Workflow Runs", "Open Risks"),
    ),
}


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _render_stub(
    filename: str,
    title: str,
    sections: tuple[str, ...],
    *,
    project_name: str,
) -> str:
    lines = [
        f"# {title}",
        "",
        f"- **Project:** {project_name}",
        f"- **Document:** `{filename}`",
        f"- **Last Updated:** {_now_iso()}",
        "- **Owner:** CEO (approval) / Manager AI (maintenance)",
        "",
    ]
    for section in sections:
        lines.extend([f"## {section}", "", "_(Not recorded yet.)_", ""])
    return "\n".join(lines)


def ensure_project_book(
    project_root: Path,
    *,
    project_name: str = "",
    charter: dict[str, Any] | None = None,
) -> Path:
    """Create missing project-book documents without overwriting user edits."""
    root = project_root.resolve()
    book_dir = root / "project_book"
    book_dir.mkdir(parents=True, exist_ok=True)
    name = project_name.strip() or root.name

    for filename, (title, sections) in PROJECT_BOOK_SECTIONS.items():
        path = book_dir / filename
        if path.exists():
            continue
        content = _render_stub(filename, title, sections, project_name=name)
        if filename == "01_project_charter.md" and charter:
            replacements = {
                "Purpose": str(charter.get("goal", "")),
                "Problem Statement": str(charter.get("problem_statement", "")),
                "Target User": str(charter.get("target_user", "")),
                "Success Metric / CSFs": str(charter.get("success_metric", "")),
            }
            for section, value in replacements.items():
                if value and value != "TODO":
                    content = content.replace(
                        f"## {section}\n\n_(Not recorded yet.)_",
                        f"## {section}\n\n{value}",
                    )
        path.write_text(content, encoding="utf-8")

    index_path = book_dir / "00_index.md"
    if not index_path.exists():
        index_lines = [f"# {name} — Project Book Index", "", f"_Generated: {_now_iso()}_", ""]
        for filename, (title, _sections) in PROJECT_BOOK_SECTIONS.items():
            index_lines.append(f"- [{title}]({filename})")
        index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    return book_dir


def record_workflow(
    project_root: Path,
    *,
    directive: str,
    status: str,
    summary: str,
    plan_markdown: str = "",
    session_id: str = "",
    trace_id: str = "",
    reason: str = "",
) -> dict[str, str]:
    """Append a workflow run to the living status dashboard + plan snapshot."""
    book_dir = ensure_project_book(project_root)
    stamp = _now_iso()
    entry_lines = [
        f"## {stamp} — {status}",
        "",
        f"- **Directive:** {directive or '(unspecified)'}",
        f"- **Summary:** {summary or '(none)'}",
    ]
    if session_id:
        entry_lines.append(f"- **Session:** `{session_id}`")
    if trace_id:
        entry_lines.append(f"- **Trace:** `{trace_id}`")
    if reason:
        entry_lines.append(f"- **Reason:** {reason}")
    entry_lines.append("")
    if plan_markdown:
        entry_lines.extend(["### Plan Snapshot", "", plan_markdown.strip(), ""])
    entry = "\n".join(entry_lines) + "\n---\n"

    status_path = book_dir / "10_status_dashboard.md"
    existing = status_path.read_text(encoding="utf-8") if status_path.is_file() else ""
    existing = existing.replace("## Workflow Runs\n\n_(Not recorded yet.)_", "## Workflow Runs")
    if existing and not existing.endswith("\n"):
        existing += "\n"
    status_path.write_text(existing + "\n" + entry, encoding="utf-8")

    if plan_markdown:
        plan_path = book_dir / "02_project_plan.md"
        with plan_path.open("a", encoding="utf-8") as handle:
            handle.write(f"\n### Plan Snapshot — {stamp}\n\n{plan_markdown.strip()}\n")
    return {"project_book_dir": str(book_dir), "status_log": str(status_path)}
