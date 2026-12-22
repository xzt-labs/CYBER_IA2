"""Versioned, provider-neutral contract for planner-produced execution plans."""
from __future__ import annotations

import copy
import re
from typing import Any

PLAN_SCHEMA = "cyber-ia2-plan-v1"
PLAN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
STEP_ID = PLAN_ID
MAX_SUBTASKS = 64
MAX_DEPENDENCIES = 32
MAX_TOOLS = 64
MAX_SKILLS = 32
MAX_BUDGET_SECONDS = 24 * 60 * 60


class PlanContractError(ValueError):
    """Invalid planner contract."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlanContractError(f"{field} must be non-empty text.")
    return value.strip()


def _string_list(value: Any, field: str, *, maximum: int = 128) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum:
        raise PlanContractError(f"{field} must be a bounded list.")
    normalized = []
    for item in value:
        normalized.append(_text(item, field))
    if len(normalized) != len(set(normalized)):
        raise PlanContractError(f"{field} must not contain duplicates.")
    return normalized


def validate_plan_shape(plan: Any) -> dict[str, Any]:
    if not isinstance(plan, dict):
        raise PlanContractError("Plan must be an object.")
    if plan.get("schema") != PLAN_SCHEMA or plan.get("schema_version") != 1:
        raise PlanContractError("Unsupported plan schema.")
    if not isinstance(plan.get("plan_id"), str) or not PLAN_ID.fullmatch(plan["plan_id"]):
        raise PlanContractError("plan_id is invalid.")
    _text(plan.get("objective"), "objective")

    assumptions = _string_list(plan.get("assumptions"), "assumptions")
    del assumptions

    research = plan.get("research")
    if not isinstance(research, dict) or not isinstance(research.get("required"), bool):
        raise PlanContractError("research.required must be boolean.")
    questions = _string_list(research.get("questions"), "research.questions")
    if research["required"] and not questions:
        raise PlanContractError("Research-required plans must declare research questions.")
    if not research["required"] and questions:
        raise PlanContractError("Research questions require research.required=true.")

    knowledge = plan.get("knowledge_assessment")
    if not isinstance(knowledge, dict):
        raise PlanContractError("knowledge_assessment must be an object.")
    _string_list(knowledge.get("available_skills"), "knowledge_assessment.available_skills", maximum=MAX_SKILLS)
    _string_list(knowledge.get("gaps"), "knowledge_assessment.gaps")

    subtasks = plan.get("subtasks")
    if not isinstance(subtasks, list) or not subtasks or len(subtasks) > MAX_SUBTASKS:
        raise PlanContractError(f"subtasks must contain between 1 and {MAX_SUBTASKS} items.")

    seen = set()
    for index, step in enumerate(subtasks):
        prefix = f"subtasks[{index}]"
        if not isinstance(step, dict):
            raise PlanContractError(f"{prefix} must be an object.")
        step_id = step.get("id")
        if not isinstance(step_id, str) or not STEP_ID.fullmatch(step_id):
            raise PlanContractError(f"{prefix}.id is invalid.")
        if step_id in seen:
            raise PlanContractError(f"Duplicate subtask id: {step_id}.")
        seen.add(step_id)
        _text(step.get("objective"), f"{prefix}.objective")
        _text(step.get("description"), f"{prefix}.description")
        dependencies = _string_list(step.get("depends_on"), f"{prefix}.depends_on", maximum=MAX_DEPENDENCIES)
        if step_id in dependencies:
            raise PlanContractError(f"{step_id} cannot depend on itself.")
        _string_list(step.get("skill_ids"), f"{prefix}.skill_ids", maximum=MAX_SKILLS)
        _text(step.get("agent_role"), f"{prefix}.agent_role")
        _string_list(step.get("required_capabilities"), f"{prefix}.required_capabilities")
        # New namespaced manifest requirements are separate from legacy runtime
        # capability IDs; never rewrite or infer one format from the other.
        _string_list(
            step.get("capability_requirements", []),
            f"{prefix}.capability_requirements",
        )
        _string_list(step.get("allowed_tools"), f"{prefix}.allowed_tools", maximum=MAX_TOOLS)
        _string_list(step.get("expected_evidence"), f"{prefix}.expected_evidence")
        _string_list(step.get("stop_conditions"), f"{prefix}.stop_conditions")
        budget = step.get("budget")
        if not isinstance(budget, dict):
            raise PlanContractError(f"{prefix}.budget must be an object.")
        limits = {
            "max_attempts": (1, 10),
            "max_model_turns": (1, 32),
            "max_tool_calls": (0, 128),
            "time_limit_seconds": (1, MAX_BUDGET_SECONDS),
        }
        for field, (minimum, maximum) in limits.items():
            value = budget.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                raise PlanContractError(f"{prefix}.budget.{field} is outside allowed bounds.")
        acceptance = step.get("acceptance")
        if not isinstance(acceptance, dict) or not isinstance(acceptance.get("checks"), list) or not acceptance["checks"]:
            raise PlanContractError(f"{prefix}.acceptance.checks must be non-empty.")
        for check in acceptance["checks"]:
            if not isinstance(check, dict):
                raise PlanContractError(f"{prefix}.acceptance contains a non-object check.")

    ids = {step["id"] for step in subtasks}
    for step in subtasks:
        missing = set(step["depends_on"]) - ids
        if missing:
            raise PlanContractError(f"{step['id']} has unknown dependencies: {sorted(missing)}.")

    # The current orchestrator is sequential. Require a topological order so
    # every dependency is completed before its dependent step is reached.
    prior = set()
    for step in subtasks:
        unresolved = set(step["depends_on"]) - prior
        if unresolved:
            raise PlanContractError(
                f"{step['id']} is not topologically ordered; dependencies must appear first: {sorted(unresolved)}."
            )
        prior.add(step["id"])

    return copy.deepcopy(plan)


__all__ = ["PLAN_SCHEMA", "PlanContractError", "validate_plan_shape", "MAX_SUBTASKS"]
