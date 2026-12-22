"""Composition root for a planner, role-specific executors and verification."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_router import RoleBasedStepExecutor
from capability_contract import AgentCapabilityManifest
from autonomous_controller import AutonomousTaskController
from task_planner import TaskPlanner


def _tool_names(value, *, label):
    if isinstance(value, (str, bytes)):
        raise ValueError(f"{label} must be an iterable of tool names, not a string.")
    try:
        names = tuple(sorted(set(value)))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label} must contain hashable tool names.") from error
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError(f"{label} must contain non-empty string tool names.")
    return names


def _discover_role_tools(role, specialist):
    configured = getattr(specialist, "allowed_tools", None)
    if configured is not None:
        return _tool_names(configured, label=f"allowed_tools for role {role}")
    runtime = getattr(specialist, "runtime", None)
    agent_id = getattr(specialist, "agent_id", None)
    registry = getattr(runtime, "registry", None)
    discover = getattr(registry, "discover", None)
    if callable(discover) and isinstance(agent_id, str) and agent_id.strip():
        discovered = discover(agent_id)
        if not isinstance(discovered, list):
            raise ValueError(f"Tool discovery for role {role} returned an invalid result.")
        names = []
        for item in discovered:
            if not isinstance(item, Mapping) or not isinstance(item.get("name"), str):
                raise ValueError(f"Tool discovery for role {role} returned a malformed entry.")
            names.append(item["name"])
        return _tool_names(names, label=f"discovered tools for role {role}")
    return None


def build_autonomous_controller(
    *,
    planner_gateway,
    executors_by_role: Mapping[str, Any],
    evidence_verifier,
    investigator,
    available_tools=(),
    research_tools=(),
    allowed_tools_by_role: Mapping[str, Any] | None = None,
    capabilities_by_role: Mapping[str, Any] | None = None,
    capability_manifests_by_role: Mapping[str, AgentCapabilityManifest] | None = None,
    planner_options: dict | None = None,
    controller_options: dict | None = None,
    resource_budget=None,
) -> AutonomousTaskController:
    """Compose existing components without creating a second orchestration path.

    An empty global allowlist means derive its ceiling from the explicitly
    configured specialists. A non-empty caller allowlist is a hard upper bound.
    Role-specific tool allowlists can only narrow that global set. Legacy
    capability profiles declare runtime-enabled functions. Optional
    provider/model-bound manifests additionally check namespaced functional,
    model, tool and independently evidenced competence requirements. Neither
    declaration path replaces independent result verification by VERITAS.
    """
    if not isinstance(executors_by_role, Mapping) or not executors_by_role:
        raise ValueError("At least one explicitly configured specialist role is required.")
    for role, specialist in executors_by_role.items():
        if not isinstance(role, str) or not role.strip():
            raise ValueError("Specialist role names must be non-empty strings.")
        if specialist is None or not callable(getattr(specialist, "execute", None)):
            raise ValueError(f"Specialist for role {role!r} must implement execute(task, step).")

    supplied_global = _tool_names(available_tools, label="available_tools")
    discovered_by_role = {
        role: _discover_role_tools(role, specialist)
        for role, specialist in executors_by_role.items()
    }
    if allowed_tools_by_role is not None:
        if not isinstance(allowed_tools_by_role, Mapping):
            raise ValueError("allowed_tools_by_role must be a role-to-tool mapping.")
        if set(allowed_tools_by_role) != set(executors_by_role):
            raise ValueError("allowed_tools_by_role must define exactly the configured specialist roles.")
        role_allowlists = {
            role: _tool_names(names, label=f"allowed_tools_by_role[{role}]")
            for role, names in allowed_tools_by_role.items()
        }
    else:
        role_allowlists = {
            role: discovered_by_role[role] if discovered_by_role[role] is not None
            else supplied_global
            for role in executors_by_role
        }

    role_union = set().union(*(set(names) for names in role_allowlists.values()))
    if supplied_global:
        if not role_union.issubset(set(supplied_global)):
            raise ValueError("A specialist role allows tools outside the global available_tools ceiling.")
        global_tools = supplied_global
    else:
        global_tools = tuple(sorted(role_union))
    for role, names in role_allowlists.items():
        if not set(names).issubset(set(global_tools)):
            raise ValueError(f"Role {role} allows a tool outside the global tool allowlist.")

    if capability_manifests_by_role is not None:
        if not isinstance(capability_manifests_by_role, Mapping):
            raise ValueError("capability_manifests_by_role must be a role-to-manifest mapping.")
        unknown_manifest_roles = set(capability_manifests_by_role) - set(executors_by_role)
        if unknown_manifest_roles:
            raise ValueError(
                "Capability manifests must name configured executor roles."
            )
        for role, manifest in capability_manifests_by_role.items():
            if not isinstance(manifest, AgentCapabilityManifest):
                raise ValueError(f"Capability manifest for role {role!r} has an invalid type.")
            actual_tools = set(role_allowlists[role])
            declared_tools = set(manifest.enabled_tools)
            if not declared_tools.issubset(actual_tools):
                raise ValueError(
                    f"Capability manifest for role {role!r} declares tools outside its runtime allowlist."
                )
            actual_agent_id = getattr(executors_by_role[role], "agent_id", None)
            if (isinstance(actual_agent_id, str) and actual_agent_id.strip()
                    and actual_agent_id != manifest.agent_id):
                raise ValueError(
                    f"Capability manifest agent_id does not match executor role {role!r}."
                )

    planner = TaskPlanner(
        planner_gateway,
        available_tools=global_tools,
        research_tools=research_tools,
        allowed_tools_by_role=role_allowlists,
        resource_budget=resource_budget,
        **dict(planner_options or {}),
    )
    if resource_budget is not None:
        required_budget_methods = (
            "reserve_model_turn", "settle_model_turn",
            "reserve_tool_call", "settle_tool_call",
        )
        if any(not callable(getattr(resource_budget, name, None))
               for name in required_budget_methods):
            raise ValueError("resource_budget does not implement the required reservation contract.")
        for role, specialist in executors_by_role.items():
            if not hasattr(specialist, "resource_budget"):
                raise ValueError(
                    f"Specialist role {role!r} does not expose resource_budget; "
                    "global accounting cannot be guaranteed."
                )
            configured = getattr(specialist, "resource_budget")
            if configured is not None and configured is not resource_budget:
                raise ValueError("All specialists must share the composition resource_budget.")
            specialist.resource_budget = resource_budget
    dispatcher = RoleBasedStepExecutor(
        executors_by_role,
        capabilities_by_role=capabilities_by_role,
        capability_manifests_by_role=capability_manifests_by_role,
    )
    controller_kwargs = dict(controller_options or {})
    configured_budget = controller_kwargs.pop("resource_budget", None)
    if configured_budget is not None and configured_budget is not resource_budget:
        raise ValueError("Planner, controller and specialists must share one resource_budget instance.")
    return AutonomousTaskController(
        planner=planner,
        executor=dispatcher,
        evidence_verifier=evidence_verifier,
        investigator=investigator,
        resource_budget=resource_budget,
        **controller_kwargs,
    )


__all__ = ["build_autonomous_controller"]
