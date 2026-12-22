"""Strict role-to-executor dispatch with explicit capability gating."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from capability_contract import (
    AgentCapabilityManifest,
    CapabilityContractError,
    evaluate_capability_requirements,
)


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

    Legacy profiles gate runtime-enabled functions. Optional manifests add
    provider/model-bound checks; they do not replace executor tool enforcement
    or independent verification of execution results.
    """

    def __init__(
        self,
        executors: Mapping[str, Any],
        *,
        default_role: str | None = None,
        capabilities_by_role: Mapping[str, Any] | None = None,
        capability_manifests_by_role: Mapping[str, AgentCapabilityManifest] | None = None,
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

        manifests: dict[str, AgentCapabilityManifest] = {}
        if capability_manifests_by_role is not None:
            if not isinstance(capability_manifests_by_role, Mapping):
                raise AgentRoutingError(
                    "capability_manifests_by_role must be a role-to-manifest mapping."
                )
            for role, manifest in capability_manifests_by_role.items():
                if not isinstance(role, str) or role not in cleaned:
                    raise AgentRoutingError(
                        "Capability manifests must name configured executor roles."
                    )
                if not isinstance(manifest, AgentCapabilityManifest):
                    raise AgentRoutingError(
                        f"Capability manifest for role {role!r} has an invalid type."
                    )
                executor = cleaned[role]
                provider = getattr(executor, "provider", None)
                model = getattr(executor, "model", None)
                if (not isinstance(provider, str) or not provider.strip()
                        or not isinstance(model, str) or not model.strip()
                        or provider != manifest.provider or model != manifest.model):
                    raise AgentRoutingError(
                        f"Capability manifest identity does not match executor role {role!r}."
                    )
                manifests[role] = manifest

        self.executors = dict(cleaned)
        self.default_role = default_role
        self.capabilities_by_role = profiles
        self.capability_manifests_by_role = manifests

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

        manifest_value = step.get("capability_requirements", []) if isinstance(step, dict) else []
        try:
            manifest_requirements = _validated_capability_ids(
                manifest_value, field="capability_requirements"
            )
            if manifest_requirements:
                manifest = self.capability_manifests_by_role.get(role)
                if manifest is None:
                    return {
                        "status": "blocked",
                        "reason": "unknown_agent_capability_manifest",
                        "agent_role": role,
                        "capability_requirements": list(manifest_requirements),
                        "evidence_refs": [],
                    }
                executor = self.executors[role]
                if (getattr(executor, "provider", None) != manifest.provider
                        or getattr(executor, "model", None) != manifest.model):
                    return {
                        "status": "blocked",
                        "reason": "capability_manifest_identity_mismatch",
                        "agent_role": role,
                        "evidence_refs": [],
                    }
                compatibility = evaluate_capability_requirements(
                    manifest, list(manifest_requirements)
                )
                if compatibility.status != "compatible":
                    reason = (
                        "capability_requirements_incompatible"
                        if compatibility.status == "incompatible"
                        else "capability_requirements_indeterminate"
                    )
                    return {
                        "status": "blocked",
                        "reason": reason,
                        "agent_role": role,
                        "capability_compatibility": compatibility.to_dict(),
                        "evidence_refs": [],
                    }
        except (CapabilityContractError, AgentRoutingError):
            return {
                "status": "blocked",
                "reason": "invalid_capability_requirements",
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
