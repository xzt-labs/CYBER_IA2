"""Independent deterministic validation for planner output."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from audit_skill_registry import (
    AuditSkillRegistry, AuditSkillRegistryError, parse_skill_roles,
)
from plan_contract import PlanContractError, validate_plan_shape
from result_comparator import ResultComparisonError, validate_acceptance
from skill_registry import SkillRegistry, SkillRegistryError


class PlanValidationError(ValueError):
    """Planner output violates a deterministic policy or catalog constraint."""


def load_skill_catalog(path: str | Path | None = None, *,
                      audit_skill_root: str | Path | None = None,
                      audit_skill_activation_public_key: bytes | None = None) -> dict[str, dict]:
    """Merge existing playbook templates with explicitly activated audit skills."""
    try:
        catalog = SkillRegistry(path).as_catalog()
        audit_catalog = AuditSkillRegistry(
            audit_skill_root,
            activation_public_key=audit_skill_activation_public_key,
        ).as_active_catalog()
    except (SkillRegistryError, AuditSkillRegistryError) as error:
        raise PlanValidationError("Unable to load the skill catalog.") from error
    collisions = set(catalog) & set(audit_catalog)
    if collisions:
        raise PlanValidationError(f"Duplicate skill identifiers across catalogs: {sorted(collisions)}.")
    catalog.update(audit_catalog)
    return catalog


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
    if not isinstance(catalog, dict):
        raise PlanValidationError("skill_catalog must be an object.")
    known_skills = set(catalog)
    declared_skills = set(checked["knowledge_assessment"]["available_skills"])
    unknown_declared = declared_skills - known_skills
    if unknown_declared:
        raise PlanValidationError(f"Unknown declared skills: {sorted(unknown_declared)}.")

    tool_allowlist = None if available_tools is None else set(available_tools)
    if tool_allowlist is not None and any(not isinstance(name, str) or not name.strip() for name in tool_allowlist):
        raise PlanValidationError("available_tools contains an invalid name.")

    for step in checked["subtasks"]:
        selected = set(step["skill_ids"])
        unknown_skills = selected - known_skills
        if unknown_skills:
            raise PlanValidationError(
                f"{step['id']} references unknown skills: {sorted(unknown_skills)}."
            )
        if not selected.issubset(declared_skills):
            raise PlanValidationError(
                f"{step['id']} uses skills absent from knowledge_assessment.available_skills."
            )
        required_skill_tools = set()
        for skill_id in selected:
            skill = catalog[skill_id]
            if not isinstance(skill, dict):
                raise PlanValidationError(f"Catalog entry {skill_id} is malformed.")
            required_skill_tools.update(skill.get("allowed_tools", []))
            declared_roles = skill.get("roles")
            if declared_roles is None and "role" in skill:
                try:
                    declared_roles = parse_skill_roles(skill["role"])
                except AuditSkillRegistryError as error:
                    raise PlanValidationError(f"{skill_id} has an invalid specialist role.") from error
            if declared_roles is not None:
                if (not isinstance(declared_roles, (list, tuple))
                        or not declared_roles
                        or any(not isinstance(role, str) or not role.strip() for role in declared_roles)):
                    raise PlanValidationError(f"{skill_id} has an invalid specialist role list.")
                if step["agent_role"] not in declared_roles:
                    raise PlanValidationError(
                        f"{step['id']} assigns {skill_id} to {step['agent_role']}; "
                        f"required specialist role: {' or '.join(declared_roles)}."
                    )
        if tool_allowlist is not None:
            unknown_tools = set(step["allowed_tools"]) - tool_allowlist
            if unknown_tools:
                raise PlanValidationError(
                    f"{step['id']} requests tools unavailable to this agent: {sorted(unknown_tools)}."
                )
        missing_skill_tools = required_skill_tools - set(step["allowed_tools"])
        if missing_skill_tools:
            raise PlanValidationError(
                f"{step['id']} omits tools declared by selected skills: {sorted(missing_skill_tools)}."
            )
        try:
            validate_acceptance(step["acceptance"])
        except ResultComparisonError as error:
            raise PlanValidationError(f"{step['id']} has invalid acceptance: {error}") from error

    return checked


__all__ = ["PlanValidationError", "load_skill_catalog", "validate_plan"]
