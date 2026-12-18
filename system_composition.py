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
    planner = TaskPlanner(
        planner_gateway,
        available_tools=available_tools,
        research_tools=research_tools,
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
