"""Deterministic bridge from capability gaps to the persistent Skill quarantine.

Only locally supplied declarative Skill specifications are accepted. This
module does not research, download, execute, activate, register tools, or grant
permissions. A quarantined candidate never makes a blocked plan executable.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from capability_assessment import validate_capability_catalog
from skill_contract import SkillContractError, validate_skill_spec
from skill_quarantine import SkillQuarantineError, SkillQuarantineStore


class CapabilityAcquisitionError(ValueError):
    """Invalid acquisition request or candidate input."""


def acquire_missing_skills(
    assessment: Any,
    *,
    capability_catalog: Mapping[str, Any],
    candidate_specs: Mapping[str, Any],
    provenance_by_skill: Mapping[str, Any],
    available_tools_by_capability: Mapping[str, Any],
    store: SkillQuarantineStore,
    actor: str = "local-capability-acquisition",
) -> dict[str, Any]:
    """Place eligible local Skill candidates in quarantine; never unblock a plan.

    A candidate is eligible only when a known missing capability explicitly
    declares the Skill ID as a dependency, the capability has no missing tool
    dependencies, and every tool declared by the Skill is in the caller's
    capability-specific runtime allowlist.
    """
    if not isinstance(store, SkillQuarantineStore):
        raise CapabilityAcquisitionError("store must be a SkillQuarantineStore.")
    if not isinstance(assessment, dict) or set(assessment) != {
        "available", "missing", "unknown"
    }:
        raise CapabilityAcquisitionError("assessment must contain available, missing and unknown lists.")
    if any(not isinstance(assessment[key], list) for key in assessment):
        raise CapabilityAcquisitionError("assessment categories must be lists.")
    if not isinstance(candidate_specs, Mapping) or not isinstance(provenance_by_skill, Mapping):
        raise CapabilityAcquisitionError("Candidate specifications and provenance must be mappings.")
    if not isinstance(available_tools_by_capability, Mapping):
        raise CapabilityAcquisitionError("available_tools_by_capability must be a mapping.")
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
        raise CapabilityAcquisitionError("actor must be non-empty text of at most 128 characters.")

    try:
        catalog = validate_capability_catalog(dict(capability_catalog))
    except (TypeError, ValueError) as error:
        raise CapabilityAcquisitionError("Capability catalog is invalid.") from error

    eligible: dict[str, set[str]] = {}
    blocked: list[dict[str, Any]] = []
    for item in assessment["missing"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise CapabilityAcquisitionError("Malformed missing-capability assessment item.")
        capability_id = item["id"]
        entry = catalog.get(capability_id)
        if entry is None:
            blocked.append({"capability_id": capability_id, "reason": "unknown_capability"})
            continue
        if item.get("reason") == "runtime_dependencies_unavailable":
            missing_tools = item.get("missing_tools")
            missing_skills = item.get("missing_skills")
            if not isinstance(missing_tools, list) or not isinstance(missing_skills, list):
                raise CapabilityAcquisitionError("Malformed runtime dependency assessment.")
            if missing_tools:
                blocked.append({
                    "capability_id": capability_id,
                    "reason": "missing_tools_require_separate_adapter_work",
                    "missing_tools": list(missing_tools),
                })
                continue
            requested = set(missing_skills)
        elif item.get("reason") == "capability_not_active":
            requested = set(entry["required_skills"])
        else:
            blocked.append({"capability_id": capability_id, "reason": "unsupported_gap_type"})
            continue

        if not requested:
            blocked.append({
                "capability_id": capability_id,
                "reason": "no_missing_skill_dependency_to_acquire",
            })
            continue
        declared = set(entry["required_skills"])
        if not requested.issubset(declared):
            raise CapabilityAcquisitionError(
                f"{capability_id} assessment names a Skill not declared by its catalog entry."
            )
        eligible.setdefault(capability_id, set()).update(requested)

    acquired: list[dict[str, Any]] = []
    for capability_id in sorted(eligible):
        tools = available_tools_by_capability.get(capability_id)
        if tools is None or isinstance(tools, (str, bytes)):
            blocked.append({
                "capability_id": capability_id,
                "reason": "capability_specific_tool_allowlist_missing",
            })
            continue
        for skill_id in sorted(eligible[capability_id]):
            raw_spec = candidate_specs.get(skill_id)
            provenance = provenance_by_skill.get(skill_id)
            if raw_spec is None or provenance is None:
                blocked.append({
                    "capability_id": capability_id,
                    "skill_id": skill_id,
                    "reason": "local_candidate_or_provenance_missing",
                })
                continue
            try:
                checked = validate_skill_spec(raw_spec, available_tools=tools)
                if checked["id"] != skill_id:
                    raise CapabilityAcquisitionError(
                        "Candidate mapping key must match the Skill specification ID."
                    )
                item = store.propose(
                    checked, provenance, available_tools=tools, actor=actor.strip()
                )
                item = store.transition(
                    skill_id, checked["version"], "acquired",
                    actor=actor.strip(),
                    evidence={"acquisition_method": "local_candidate_input"},
                )
            except (SkillContractError, SkillQuarantineError) as error:
                raise CapabilityAcquisitionError(
                    f"Candidate {skill_id} was rejected by contract or quarantine validation."
                ) from error
            acquired.append({
                "capability_id": capability_id,
                "skill_id": skill_id,
                "version": checked["version"],
                "state": item["state"],
                "selectable": item["selectable"],
                "grants_permissions": item["grants_permissions"],
            })

    return {
        "status": "candidates_quarantined" if acquired else "no_candidates_acquired",
        "acquired_candidates": acquired,
        "blocked": blocked,
        "plan_unblocked": False,
        "activation_performed": False,
        "tool_registration_performed": False,
        "permissions_granted": False,
    }


def create_capability_gap_handler(
    *,
    capability_catalog: Mapping[str, Any],
    candidate_specs: Mapping[str, Any],
    provenance_by_skill: Mapping[str, Any],
    store: SkillQuarantineStore,
    actor: str = "local-capability-acquisition",
):
    """Bind local candidates and quarantine storage to a TaskPlanner gap callback.

    The callback is invoked only after the planner detects a capability gap. It
    may quarantine eligible local Skill specifications, but it cannot make the
    plan executable or change runtime permissions.
    """
    if not isinstance(store, SkillQuarantineStore):
        raise CapabilityAcquisitionError("store must be a SkillQuarantineStore.")
    try:
        catalog = validate_capability_catalog(dict(capability_catalog))
    except (TypeError, ValueError) as error:
        raise CapabilityAcquisitionError("Capability catalog is invalid.") from error
    if not isinstance(candidate_specs, Mapping) or not isinstance(provenance_by_skill, Mapping):
        raise CapabilityAcquisitionError("Candidate specifications and provenance must be mappings.")

    def handle(assessment, *, step_id, agent_role, available_tools):
        if not isinstance(step_id, str) or not step_id.strip():
            raise CapabilityAcquisitionError("step_id must be non-empty text.")
        if not isinstance(agent_role, str) or not agent_role.strip():
            raise CapabilityAcquisitionError("agent_role must be non-empty text.")
        if isinstance(available_tools, (str, bytes)):
            raise CapabilityAcquisitionError("available_tools must be an iterable of tool names.")
        try:
            role_tools = tuple(available_tools)
        except TypeError as error:
            raise CapabilityAcquisitionError("available_tools must be iterable.") from error
        capability_ids = [
            item.get("id") for item in assessment.get("missing", [])
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]
        tool_allowlists = {identifier: role_tools for identifier in capability_ids}
        result = acquire_missing_skills(
            assessment, capability_catalog=catalog, candidate_specs=candidate_specs,
            provenance_by_skill=provenance_by_skill,
            available_tools_by_capability=tool_allowlists, store=store, actor=actor,
        )
        result["trigger"] = {"step_id": step_id, "agent_role": agent_role}
        return result

    return handle


__all__ = ["CapabilityAcquisitionError", "acquire_missing_skills", "create_capability_gap_handler"]
