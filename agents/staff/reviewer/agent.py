"""ReviewerAgent — Tier 2 Budget Staff Agent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agents.base_agent import BaseAgent
from llm.client import LLMClient
from tools.registry import ToolRegistry


class ReviewerAgent(BaseAgent):
    def __init__(
        self, tool_registry: ToolRegistry, llm_client: LLMClient | None = None
    ) -> None:
        super().__init__(
            "reviewer",
            "Code & Visual/UX Reviewer",
            Path(__file__).parent / "system_prompt.md",
            tool_registry,
            tier=2,
            llm_client=llm_client,
        )

    def review_code(
        self, session_id: str, code_text: str, feedback: str | None = None
    ) -> dict[str, Any]:
        sec = dict(self.use_tool(session_id, 'code_review', code_text=code_text))
        low = code_text.lower()
        if any(tok in low for tok in ('<html', '<div', 'css', 'transition', '@keyframes', 'style=')):
            ux = dict(self.use_tool(session_id, 'ui_review', code_text=code_text))
            if not ux.get('approved', True):
                sec['approved'] = False
                sec['issues'] = list(sec.get('issues', [])) + list(ux.get('issues', []))
                sec['issue_count'] = len(sec['issues'])
        return sec
