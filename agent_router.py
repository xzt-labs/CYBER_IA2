"""Strict role-to-executor dispatch for validated task steps."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class AgentRoutingError(ValueError):
    """Invalid specialist executor configuration."""


class RoleBasedStepExecutor:
    """Dispatch each step only to the executor registered for its declared role.

    No implicit fallback is performed: an unknown or missing role is blocked.
    The role is planner metadata validated before this boundary; it never grants
    tools. Each selected executor still enforces its own runtime/tool allowlists.
    """

    def __init__(self, executors: Mapping[str, Any], *, default_role: str | None = None):
        if not isinstance(executors, Mapping) or not executors:
            raise AgentRoutingError("executors must be a non-empty role-to-executor mapping.")
        cleaned = {}
        for role, executor in executors.items():
            if not isinstance(role, str) or not role.strip():
                raise AgentRoutingError("Executor role names must be non-empty strings.")
            if executor is None or not callable(getattr(executor, "execute", None)):
                raise AgentRoutingError(f"Executor for role {role!r} must implement execute(task, step).")
            cleaned[role] = executor
        if default_role is not None and default_role not in cleaned:
            raise AgentRoutingError("default_role must name a configured executor.")
        self.executors = dict(cleaned)
        self.default_role = default_role

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        role = step.get("agent_role") if isinstance(step, dict) else None
        if role is None:
            role = self.default_role
        if not isinstance(role, str) or role not in self.executors:
            return {
                "status": "blocked",
                "reason": "unconfigured_agent_role",
                "output": str(role) if role is not None else "missing agent_role",
                "agent_role": role,
                "evidence_refs": [],
            }
        executor = self.executors[role]
        result = executor.execute(task, step)
        if not isinstance(result, dict):
            return {
                "status": "blocked", "reason": "invalid_specialist_result",
                "agent_role": role, "evidence_refs": [],
            }
        enriched = dict(result)
        enriched["agent_role"] = role
        enriched.setdefault("provider", getattr(executor, "provider", "unknown"))
        enriched.setdefault("model", getattr(executor, "model", "unknown"))
        return enriched


__all__ = ["AgentRoutingError", "RoleBasedStepExecutor"]
