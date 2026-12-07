"""
Visual & UX Pre-Delivery Critique Tool (`tools/ui_review_tool.py`)
Enforces Frontend Design Discipline:
1. Blocks generic `transition: all` or Tailwind `transition-all` (require explicit properties).
2. Flags generic AI marketing filler words (`seamless`, `elevate`, `reimagined`, `unleash`).
3. Requires `@media (prefers-reduced-motion: reduce)` whenever CSS `@keyframes` or `animation:` is used.
4. Warns on inline `< 13px` font sizes above the fold.
"""

from __future__ import annotations

import re
from typing import Any

TRANSITION_ALL_RE = re.compile(r"(transition\s*:\s*all\b|\btransition-all\b)", re.IGNORECASE)
FILLER_WORDS_RE = re.compile(
    r"\b(seamless|seamlessly|elevate|reimagined|unleash|game-changing|revolutionary)\b",
    re.IGNORECASE,
)
ANIMATION_RE = re.compile(r"(@keyframes\b|\banimation\s*:)", re.IGNORECASE)
REDUCED_MOTION_RE = re.compile(r"prefers-reduced-motion\s*:\s*reduce", re.IGNORECASE)
SMALL_FONT_RE = re.compile(r"font-size\s*:\s*(1[0-2]|[1-9])px", re.IGNORECASE)


def ui_review(code_text: str) -> dict[str, Any]:
    issues: list[str] = []

    if TRANSITION_ALL_RE.search(code_text):
        issues.append(
            "UI Critique: Avoid 'transition: all' / 'transition-all'; animate explicit properties only."
        )

    filler_hits = sorted({m.group(1).lower() for m in FILLER_WORDS_RE.finditer(code_text)})
    if filler_hits:
        issues.append(
            f"UI Critique: Generic AI filler copy detected {filler_hits}; use concrete specifics."
        )

    if ANIMATION_RE.search(code_text) and not REDUCED_MOTION_RE.search(code_text):
        issues.append(
            "UI Critique: CSS animation detected without '@media (prefers-reduced-motion: reduce)'."
        )

    if SMALL_FONT_RE.search(code_text):
        issues.append("UI Critique: Font size < 13px detected; keep readable typography >= 13px.")

    return {
        "review_type": "visual_ux_pre_delivery_check",
        "approved": len(issues) == 0,
        "issue_count": len(issues),
        "issues": issues,
    }
