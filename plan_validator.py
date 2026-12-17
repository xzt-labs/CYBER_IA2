"""Independent deterministic validation for planner output."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from plan_contract import PlanContractError, validate_plan_shape
from result_comparator import ResultComparisonError, validate_acceptance
from skill_registry import SkillRegistry, SkillRegistryError


class PlanValidationError(ValueError):
    """Planner output violates a deterministic policy or catalog constraint."""


def load_skill_catalog(path: str | Path | None = None) -> dict[str, dict]:
    """Read the existing playbook catalog through the unified skill registry."""
    try:
        return SkillRegistry(path).as_catalog()
    except SkillRegistryError as error:
        raise PlanValidationError("Unable to load the skill catalog.") from error


def validate_plan(
    plan,
    *,
    expected_objective: str | None = None,
    available_tools: Iterable[str] | None = None,
    skill_catalog: dict[str, dict] | None = None,
) -> dict:
    """Validate structure, dependency order, skill references, tools and acceptance.

    This validator is deliberately deterministic and separate from the planner
    model. It does not claim semantic truth or evidence authenticity.
    """
    try:
        checked = validate_plan_shape(plan)
    except PlanContractError as error:
        raise PlanValidationError(str(error)) from error

    if expected_objective is not None:
        if not isinstance(expected_objective, str) or not expected_objective.strip():
            raise PlanValidationError("expected_objective must be non-empty text.")
        if checked["objective"].strip() != expected_objective.strip():
            raise PlanValidationError("Planner changed the requested objective.")

    catalog = skill_catalog if skill_catalog is not None else load_skill_catalog()
    known_skills = set(catalog)
    declared_skills = set(checked["knowledge_assessment"]["available_skills"])
    unknown_declared = declared_skills - known_skills
    if unknown_declared:
        raise PlanValidationError(f"Unknown declared skills: {sorted(unknown_declared)}.")

    tool_allowlist = None if available_tools is None else set(available_tools)
    if tool_allowlist is not None and any(not isinstance(name, str) or not name.strip() for name in tool_allowlist):
        raise PlanValidationError("available_tools contains an invalid name.")

    for step in checked["subtasks"]:
        unknown_skills = set(step["skill_ids"]) - known_skills
        if unknown_skills:
            raise PlanValidationError(
                f"{step['id']} references unknown skills: {sorted(unknown_skills)}."
            )
        if not set(step["skill_ids"]).issubset(declared_skills):
            raise PlanValidationError(
                f"{step['id']} uses skills absent from knowledge_assessment.available_skills."
            )
        if tool_allowlist is not None:
            unknown_tools = set(step["allowed_tools"]) - tool_allowlist
            if unknown_tools:
                raise PlanValidationError(
                    f"{step['id']} requests tools unavailable to this agent: {sorted(unknown_tools)}."
                )
        try:
            validate_acceptance(step["acceptance"])
        except ResultComparisonError as error:
            raise PlanValidationError(f"{step['id']} has invalid acceptance: {error}") from error

    return checked


__all__ = ["PlanValidationError", "load_skill_catalog", "validate_plan"]
