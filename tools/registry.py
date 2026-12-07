"""Tool Registry & Permission Enforcer (`permissions={}` = Deny All)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from harness.persistence.audit_logger import AuditLogger, redact_sensitive_data

DEFAULT_TOOL_PERMISSIONS: dict[str, set[str]] = {
    "assistant_ai": {"memory_read"},
    "manager_ai": {
        "memory_read",
        "memory_write",
        "artifact_logger",
        "get_language_profile",
        "deep_research",
        "pytest_runner",
    },
    "researcher": {"web_search", "log_reader", "rag_retrieval", "hybrid_rag", "deep_research"},
    "coder": {"docker_python_runner", "pytest_runner", "artifact_logger"},
    "reviewer": {"code_review", "ui_review", "pytest_runner"},
    "writer_tutor": {"memory_read", "memory_write", "get_language_profile"},
    "devops": {"docker_python_runner", "log_reader", "pytest_runner"},
    "security_auditor": {"code_review", "log_reader"},
}


class ToolRegistry:
    def __init__(
        self,
        audit_logger: AuditLogger,
        permissions: dict[str, set[str]] | None = None,
    ) -> None:
        self.audit_logger = audit_logger
        src = DEFAULT_TOOL_PERMISSIONS if permissions is None else permissions
        self.permissions = {k: set(v) for k, v in src.items()}
        self._tools: dict[str, Callable[..., Any]] = {}
        self._schemas: dict[str, dict[str, Any]] = {}

    def register(
        self,
        tool_name: str,
        fn: Callable[..., Any],
        *,
        description: str = "",
        parameters: dict[str, Any] | None = None,
    ) -> None:
        self._tools[tool_name] = fn
        self._schemas[tool_name] = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": description or f"Execute {tool_name} tool.",
                "parameters": parameters or {"type": "object", "properties": {}},
            },
        }

    def has_tool(self, agent_name: str, tool_name: str) -> bool:
        return tool_name in self.permissions.get(agent_name, set()) and tool_name in self._tools

    def export_tool_schemas(self, agent_name: str) -> list[dict[str, Any]]:
        """Export Function-Calling JSON Schemas strictly scoped to `agent_name` permissions."""
        allowed = self.permissions.get(agent_name, set())
        return [
            self._schemas[name]
            for name in sorted(allowed)
            if name in self._tools and name in self._schemas
        ]

    def invoke(self, session_id: str, agent_name: str, tool_name: str, **kwargs: Any) -> Any:
        if tool_name not in self.permissions.get(agent_name, set()):
            self.audit_logger.log_action(
                session_id, agent_name, tool_name, "DENIED", {"reason": "Toolbelt violation"}
            )
            raise PermissionError(
                f"Toolbelt Violation: Agent '{agent_name}' cannot use '{tool_name}'."
            )
        if tool_name not in self._tools:
            raise KeyError(f"Tool '{tool_name}' is not registered.")

        safe_args = redact_sensitive_data({
            k: (f"<str len={len(v)}>" if isinstance(v, str) and len(v) > 80 else v)
            for k, v in kwargs.items()
        })
        try:
            res = self._tools[tool_name](**kwargs)
            self.audit_logger.log_action(
                session_id,
                agent_name,
                tool_name,
                "SUCCESS",
                {"args": safe_args, "result_type": type(res).__name__},
            )
            return res
        except Exception as exc:
            self.audit_logger.log_action(
                session_id,
                agent_name,
                tool_name,
                "FAIL",
                {"args": safe_args, "error": f"{type(exc).__name__}: {exc}"},
            )
            raise
