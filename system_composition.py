"""Composition root for a planner, role-specific executors and verification."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_router import RoleBasedStepExecutor
from autonomous_controller import AutonomousTaskController
from task_planner import TaskPlanner


def build_autonomous_controller(
    *,
    planner_gateway,
    executors_by_role: Mapping[str, Any],
    evidence_verifier,
    investigator,
    available_tools=(),
    research_tools=(),
    allowed_tools_by_role: Mapping[str, Any] | None = None,
    planner_options: dict | None = None,
    controller_options: dict | None = None,
) -> AutonomousTaskController:
    """Compose existing components without creating a second orchestration path.

    The caller supplies already-configured model/tool executors for each role.
    This factory does not enable audit Skills, create trust roots, or connect
    external authorization providers.
    """
    if not isinstance(executors_by_role, Mapping) or not executors_by_role:
        raise ValueError("At least one explicitly configured specialist role is required.")
    if allowed_tools_by_role is None:
        global_tools = available_tools
        if isinstance(global_tools, (str, bytes)):
            global_tools = ()
        else:
            global_tools = tuple(global_tools)
            available_tools = global_tools
        role_allowlists = {}
        for role, specialist in executors_by_role.items():
            configured = getattr(specialist, "allowed_tools", None)
            if configured is None:
                runtime = getattr(specialist, "runtime", None)
                agent_id = getattr(specialist, "agent_id", None)
                registry = getattr(runtime, "registry", None)
                discover = getattr(registry, "discover", None)
                if callable(discover) and isinstance(agent_id, str) and agent_id:
                    configured = [item["name"] for item in discover(agent_id)]
            role_allowlists[role] = global_tools if configured is None else configured
    else:
        if not isinstance(allowed_tools_by_role, Mapping):
            raise ValueError("allowed_tools_by_role must be a role-to-tool mapping.")
        role_allowlists = allowed_tools_by_role
        if set(role_allowlists) != set(executors_by_role):
            raise ValueError("allowed_tools_by_role must define exactly the configured specialist roles.")

    planner = TaskPlanner(
        planner_gateway,
        available_tools=available_tools,
        research_tools=research_tools,
        allowed_tools_by_role=role_allowlists,
        **dict(planner_options or {}),
    )
    dispatcher = RoleBasedStepExecutor(executors_by_role)
    return AutonomousTaskController(
        planner=planner,
        executor=dispatcher,
        evidence_verifier=evidence_verifier,
        investigator=investigator,
        **dict(controller_options or {}),
    )


__all__ = ["build_autonomous_controller"]
