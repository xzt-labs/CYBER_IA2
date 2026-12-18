"""Strict, provider-neutral contract for reusable CYBER_IA2 skills.

A skill is declarative procedure metadata. It never grants tools or executes code.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Iterable

SKILL_SCHEMA = "cyber-ia2-skill-v1"
_SKILL_ID = re.compile(r"^[A-Z][A-Z0-9_-]{1,63}$")
_VERSION = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-[0-9A-Za-z.-]+)?$")
_TEXT_LIMIT = 2000
_LIST_LIMITS = {
    "inputs": 32, "steps": 64, "outputs": 32,
    "acceptance": 32, "allowed_tools": 64, "safety_constraints": 32,
}
_REQUIRED = {
    "schema", "schema_version", "id", "version", "name", "description",
    "objective", "inputs", "steps", "outputs", "acceptance",
    "allowed_tools", "safety_constraints",
}
_ALLOWED = _REQUIRED


class SkillContractError(ValueError):
    """A skill definition violates its versioned contract."""


def _text(value: Any, field: str, *, maximum: int = _TEXT_LIMIT) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise SkillContractError(f"{field} must be non-empty text of at most {maximum} characters.")
    return value.strip()


def _string_list(value: Any, field: str, *, maximum: int) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        raise SkillContractError(f"{field} must contain between 1 and {maximum} items.")
    result = [_text(item, f"{field}[{index}]") for index, item in enumerate(value)]
    if len(result) != len(set(result)):
        raise SkillContractError(f"{field} must not contain duplicates.")
    return result


def validate_skill_spec(spec: Any, *, available_tools: Iterable[str] | None = None) -> dict:
    """Validate a declarative skill and optionally constrain its tool references."""
    if not isinstance(spec, dict):
        raise SkillContractError("Skill definition must be an object.")
    unknown = set(spec) - _ALLOWED
    missing = _REQUIRED - set(spec)
    if unknown:
        raise SkillContractError(f"Unsupported fields: {sorted(unknown)}.")
    if missing:
        raise SkillContractError(f"Missing fields: {sorted(missing)}.")
    if spec["schema"] != SKILL_SCHEMA or spec["schema_version"] != 1:
        raise SkillContractError("Unsupported skill schema.")
    identifier = spec["id"]
    if not isinstance(identifier, str) or not _SKILL_ID.fullmatch(identifier):
        raise SkillContractError("Skill id must be a stable uppercase identifier.")
    version = spec["version"]
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise SkillContractError("Skill version must use semantic version syntax.")
    checked = {
        "schema": SKILL_SCHEMA,
        "schema_version": 1,
        "id": identifier,
        "version": version,
        "name": _text(spec["name"], "name", maximum=120),
        "description": _text(spec["description"], "description", maximum=500),
        "objective": _text(spec["objective"], "objective"),
    }
    for field, maximum in _LIST_LIMITS.items():
        checked[field] = _string_list(spec[field], field, maximum=maximum)
    if available_tools is not None:
        if isinstance(available_tools, (str, bytes)):
            raise SkillContractError("available_tools must be an iterable of tool names, not a string.")
        try:
            tools = set(available_tools)
        except TypeError as error:
            raise SkillContractError("available_tools must be an iterable of tool names.") from error
        if any(not isinstance(item, str) or not item.strip() for item in tools):
            raise SkillContractError("available_tools contains an invalid name.")
        unknown_tools = set(checked["allowed_tools"]) - tools
        if unknown_tools:
            raise SkillContractError(f"Skill requests unavailable tools: {sorted(unknown_tools)}.")
    return copy.deepcopy(checked)


__all__ = ["SKILL_SCHEMA", "SkillContractError", "validate_skill_spec"]
