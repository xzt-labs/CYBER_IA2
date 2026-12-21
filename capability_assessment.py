"""Deterministic assessment of declared task capabilities.

Capability declarations are metadata only: this module never registers tools,
grants permissions, downloads packages, or activates Skills.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping
from typing import Any

_CAPABILITY_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")
_LIFECYCLES = {"proposed", "acquired", "validated", "approved", "active", "disabled", "rejected"}
_REQUIRED_FIELDS = {
    "id", "description", "required_tools", "required_skills",
    "lifecycle", "validation", "provenance",
}
_VALIDATION_GATES = {
    "contract_tests_passed",
    "scenario_tests_passed",
    "independent_review_passed",
    "security_review_passed",
    "provenance_recorded",
    "operator_approved",
}


class CapabilityAssessmentError(ValueError):
    """Capability inventory or assessment input is invalid."""


def _names(value: Any, field: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise CapabilityAssessmentError(f"{field} must be an iterable of names.")
    try:
        items = tuple(value)
    except TypeError as error:
        raise CapabilityAssessmentError(f"{field} must be iterable.") from error
    if (any(not isinstance(item, str) or not item.strip() for item in items)
            or len(items) != len(set(items))):
        raise CapabilityAssessmentError(f"{field} must contain unique non-empty strings.")
    return items


def validate_capability_catalog(catalog: Any) -> dict[str, dict[str, Any]]:
    """Validate an explicit capability catalog; active entries require every gate."""
    if not isinstance(catalog, dict):
        raise CapabilityAssessmentError("Capability catalog must be an object.")
    checked: dict[str, dict[str, Any]] = {}
    for identifier, entry in catalog.items():
        if not isinstance(identifier, str) or not _CAPABILITY_ID.fullmatch(identifier):
            raise CapabilityAssessmentError("Capability identifiers must be stable lowercase IDs.")
        if not isinstance(entry, dict) or set(entry) != _REQUIRED_FIELDS:
            raise CapabilityAssessmentError(f"{identifier} has missing or unsupported fields.")
        if entry.get("id") != identifier:
            raise CapabilityAssessmentError(f"{identifier} has a mismatched id.")
        description = entry.get("description")
        if not isinstance(description, str) or not description.strip() or len(description) > 1000:
            raise CapabilityAssessmentError(f"{identifier} has an invalid description.")
        tools = _names(entry.get("required_tools"), f"{identifier}.required_tools")
        skills = _names(entry.get("required_skills"), f"{identifier}.required_skills")
        lifecycle = entry.get("lifecycle")
        if lifecycle not in _LIFECYCLES:
            raise CapabilityAssessmentError(f"{identifier} has an unsupported lifecycle.")
        validation = entry.get("validation")
        if not isinstance(validation, dict) or set(validation) - _VALIDATION_GATES:
            raise CapabilityAssessmentError(f"{identifier} has invalid validation metadata.")
        if any(not isinstance(value, bool) for value in validation.values()):
            raise CapabilityAssessmentError(f"{identifier} validation gates must be booleans.")
        provenance = entry.get("provenance")
        if not isinstance(provenance, dict):
            raise CapabilityAssessmentError(f"{identifier} provenance must be an object.")
        if lifecycle == "active" and any(validation.get(gate) is not True for gate in _VALIDATION_GATES):
            raise CapabilityAssessmentError(f"{identifier} cannot be active without all validation gates.")
        checked[identifier] = {
            "id": identifier,
            "description": description.strip(),
            "required_tools": list(tools),
            "required_skills": list(skills),
            "lifecycle": lifecycle,
            "validation": copy.deepcopy(validation),
            "provenance": copy.deepcopy(provenance),
        }
    return checked


class CapabilityInventory:
    """Read-only view of capability declarations against live runtime facts."""

    def __init__(self, catalog: Mapping[str, Any]):
        self._catalog = validate_capability_catalog(dict(catalog))

    def list(self) -> list[dict[str, Any]]:
        return [
            {
                "id": item["id"],
                "description": item["description"],
                "lifecycle": item["lifecycle"],
                "grants_permissions": False,
            }
            for _, item in sorted(self._catalog.items())
        ]

    def assess(
        self,
        required_capabilities: Iterable[str],
        *,
        available_tools: Iterable[str],
        active_skill_ids: Iterable[str],
    ) -> dict[str, list[dict[str, Any]]]:
        required = _names(required_capabilities, "required_capabilities")
        tools = set(_names(available_tools, "available_tools"))
        skills = set(_names(active_skill_ids, "active_skill_ids"))
        result = {"available": [], "missing": [], "unknown": []}
        for identifier in required:
            entry = self._catalog.get(identifier)
            if entry is None:
                result["unknown"].append({
                    "id": identifier, "reason": "not_in_capability_catalog",
                })
                continue
            if entry["lifecycle"] != "active":
                result["missing"].append({
                    "id": identifier, "reason": "capability_not_active",
                    "lifecycle": entry["lifecycle"],
                })
                continue
            missing_tools = sorted(set(entry["required_tools"]) - tools)
            missing_skills = sorted(set(entry["required_skills"]) - skills)
            if missing_tools or missing_skills:
                result["missing"].append({
                    "id": identifier,
                    "reason": "runtime_dependencies_unavailable",
                    "missing_tools": missing_tools,
                    "missing_skills": missing_skills,
                })
                continue
            result["available"].append({
                "id": identifier,
                "required_tools": list(entry["required_tools"]),
                "required_skills": list(entry["required_skills"]),
            })
        return result


__all__ = [
    "CapabilityAssessmentError",
    "CapabilityInventory",
    "validate_capability_catalog",
]
