"""Strict role-to-executor dispatch with explicit capability gating."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class AgentRoutingError(ValueError):
    """Invalid specialist executor or capability configuration."""


def _validated_capability_ids(value: Any, *, field: str, allow_set: bool = False) -> tuple[str, ...]:
    accepted = (list, tuple, set, frozenset) if allow_set else (list,)
    if not isinstance(value, accepted):
        raise AgentRoutingError(f"{field} must be a list of capability identifiers.")
    items = list(value)
    if any(
        not isinstance(item, str) or not item or item != item.strip()
        for item in items
    ):
        raise AgentRoutingError(f"{field} must contain non-empty, trimmed strings.")
    if len(items) != len(set(items)):
        raise AgentRoutingError(f"{field} must not contain duplicate capability identifiers.")
    return tuple(items)


class RoleBasedStepExecutor:
    """Dispatch only to a configured role whose enabled capabilities satisfy a step.

    Capability profiles describe runtime-enabled functions, not proven semantic
    competence. The selected executor must still enforce its own tool allowlists.
    """

    def __init__(
        self,
        executors: Mapping[str, Any],
        *,
        default_role: str | None = None,
        capabilities_by_role: Mapping[str, Any] | None = None,
    ):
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

        profiles: dict[str, frozenset[str]] = {}
        if capabilities_by_role is not None:
            if not isinstance(capabilities_by_role, Mapping):
                raise AgentRoutingError("capabilities_by_role must be a role-to-capabilities mapping.")
            for role, capabilities in capabilities_by_role.items():
                if not isinstance(role, str) or role not in cleaned:
                    raise AgentRoutingError("Capability profiles must name configured executor roles.")
                ids = _validated_capability_ids(
                    capabilities, field=f"capabilities_by_role[{role!r}]", allow_set=True
                )
                profiles[role] = frozenset(ids)

        self.executors = dict(cleaned)
        self.default_role = default_role
        self.capabilities_by_role = profiles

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

        required_value = step.get("required_capabilities", []) if isinstance(step, dict) else []
        try:
            required = _validated_capability_ids(
                required_value, field="required_capabilities"
            )
        except AgentRoutingError:
            return {
                "status": "blocked",
                "reason": "invalid_required_capabilities",
                "agent_role": role,
                "evidence_refs": [],
            }

        if required:
            enabled = self.capabilities_by_role.get(role)
            if enabled is None:
                return {
                    "status": "blocked",
                    "reason": "unknown_agent_capabilities",
                    "agent_role": role,
                    "required_capabilities": list(required),
                    "evidence_refs": [],
                }
            missing = sorted(set(required) - enabled)
            if missing:
                return {
                    "status": "blocked",
                    "reason": "missing_agent_capabilities",
                    "agent_role": role,
                    "missing_capabilities": missing,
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
