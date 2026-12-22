"""Provider-neutral, evidence-aware agent capability contract.

This module describes declarations and consumes independently verified
competency evidence. It does not discover provider features or verify evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping


CAPABILITY_MANIFEST_SCHEMA = "cyber-agent-capability-v1"
_VERIFICATION_STATUSES = frozenset({"verified", "rejected", "indeterminate"})
_CAPABILITY_KINDS = frozenset({"agent", "model", "tool", "competence"})


class CapabilityContractError(ValueError):
    """A capability manifest or requirement violates the contract."""


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise CapabilityContractError(f"{field} must be non-empty trimmed text.")
    return value


def _identifier_list(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise CapabilityContractError(f"{field} must be a collection of identifiers.")
    items = tuple(value)
    for item in items:
        _required_text(item, field)
    if len(items) != len(set(items)):
        raise CapabilityContractError(f"{field} must not contain duplicates.")
    return tuple(sorted(items))


def _aware_datetime(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value:
        raise CapabilityContractError(f"{field} must be an ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise CapabilityContractError(f"{field} must be an ISO-8601 timestamp.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise CapabilityContractError(f"{field} must include a timezone.")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class CapabilityEvidence:
    """A reference to an independent competency assessment for one exact model."""

    capability_id: str
    verification_status: str
    evidence_refs: tuple[str, ...]
    provider: str
    model: str
    tested_at: str
    expires_at: str | None = None

    def __post_init__(self):
        _required_text(self.capability_id, "capability_id")
        if (not isinstance(self.verification_status, str)
                or self.verification_status not in _VERIFICATION_STATUSES):
            raise CapabilityContractError("verification_status is unsupported.")
        refs = _identifier_list(self.evidence_refs, "evidence_refs")
        if self.verification_status == "verified" and not refs:
            raise CapabilityContractError("Verified competency evidence requires evidence_refs.")
        object.__setattr__(self, "evidence_refs", refs)
        _required_text(self.provider, "provider")
        _required_text(self.model, "model")
        _aware_datetime(self.tested_at, "tested_at")
        if self.expires_at is not None:
            _aware_datetime(self.expires_at, "expires_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "verification_status": self.verification_status,
            "evidence_refs": list(self.evidence_refs),
            "provider": self.provider,
            "model": self.model,
            "tested_at": self.tested_at,
            "expires_at": self.expires_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "CapabilityEvidence":
        if not isinstance(value, Mapping):
            raise CapabilityContractError("Competency evidence must be an object.")
        return cls(
            capability_id=value.get("capability_id"),
            verification_status=value.get("verification_status"),
            evidence_refs=value.get("evidence_refs", ()),
            provider=value.get("provider"),
            model=value.get("model"),
            tested_at=value.get("tested_at"),
            expires_at=value.get("expires_at"),
        )


@dataclass(frozen=True)
class AgentCapabilityManifest:
    """Declared runtime/model capabilities plus externally verified competence."""

    agent_id: str
    provider: str
    model: str
    functional_capabilities: tuple[str, ...] = ()
    model_capabilities: tuple[str, ...] = ()
    enabled_tools: tuple[str, ...] = ()
    competency_evidence: tuple[CapabilityEvidence, ...] = ()
    schema: str = CAPABILITY_MANIFEST_SCHEMA

    def __post_init__(self):
        if self.schema != CAPABILITY_MANIFEST_SCHEMA:
            raise CapabilityContractError("Unsupported capability manifest schema.")
        for field in ("agent_id", "provider", "model"):
            _required_text(getattr(self, field), field)
        for field in ("functional_capabilities", "model_capabilities", "enabled_tools"):
            object.__setattr__(self, field, _identifier_list(getattr(self, field), field))
        evidence = self.competency_evidence
        if not isinstance(evidence, (list, tuple)) or any(
            not isinstance(item, CapabilityEvidence) for item in evidence
        ):
            raise CapabilityContractError("competency_evidence must contain CapabilityEvidence items.")
        object.__setattr__(self, "competency_evidence", tuple(evidence))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "agent_id": self.agent_id,
            "provider": self.provider,
            "model": self.model,
            "functional_capabilities": list(self.functional_capabilities),
            "model_capabilities": list(self.model_capabilities),
            "enabled_tools": list(self.enabled_tools),
            "competency_evidence": [item.to_dict() for item in self.competency_evidence],
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "AgentCapabilityManifest":
        if not isinstance(value, Mapping):
            raise CapabilityContractError("Capability manifest must be an object.")
        raw_evidence = value.get("competency_evidence", ())
        if not isinstance(raw_evidence, (list, tuple)):
            raise CapabilityContractError("competency_evidence must be a list.")
        return cls(
            schema=value.get("schema", CAPABILITY_MANIFEST_SCHEMA),
            agent_id=value.get("agent_id"),
            provider=value.get("provider"),
            model=value.get("model"),
            functional_capabilities=value.get("functional_capabilities", ()),
            model_capabilities=value.get("model_capabilities", ()),
            enabled_tools=value.get("enabled_tools", ()),
            competency_evidence=tuple(CapabilityEvidence.from_dict(item) for item in raw_evidence),
        )


@dataclass(frozen=True)
class CapabilityCompatibility:
    """Deterministic compatibility decision; indeterminate never means pass."""

    status: str
    satisfied: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    indeterminate: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "satisfied": list(self.satisfied),
            "missing": list(self.missing),
            "indeterminate": list(self.indeterminate),
        }


def evaluate_capability_requirements(
    manifest: AgentCapabilityManifest,
    required_capabilities: list[str] | tuple[str, ...],
    *,
    now: datetime | None = None,
    max_age_seconds: int = 90 * 24 * 60 * 60,
) -> CapabilityCompatibility:
    """Check namespaced requirements without treating declarations as competence.

    Namespaces:
      agent.<id>      runtime-enabled functional capability
      model.<id>      provider/model technical feature
      tool.<id>       tool enabled for the agent
      competence.<id> independently verified competency evidence

    Competency evidence is bound to the exact provider/model identity and is
    stale after max_age_seconds (90 days by default), or at expires_at if sooner.
    Unknown namespaces and absent/stale competency evidence are indeterminate.
    Missing runtime/model/tool declarations and rejected competency are missing.
    """
    if not isinstance(manifest, AgentCapabilityManifest):
        raise CapabilityContractError("manifest must be an AgentCapabilityManifest.")
    requirements = _identifier_list(required_capabilities, "required_capabilities")
    instant = now or datetime.now(timezone.utc)
    if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
        raise CapabilityContractError("now must be a timezone-aware datetime.")
    if (isinstance(max_age_seconds, bool) or not isinstance(max_age_seconds, int)
            or max_age_seconds < 1):
        raise CapabilityContractError("max_age_seconds must be a positive integer.")
    instant = instant.astimezone(timezone.utc)

    satisfied, missing, indeterminate = [], [], []
    declared = {
        "agent": set(manifest.functional_capabilities),
        "model": set(manifest.model_capabilities),
        "tool": set(manifest.enabled_tools),
    }
    evidence_by_id: dict[str, list[CapabilityEvidence]] = {}
    for item in manifest.competency_evidence:
        evidence_by_id.setdefault(item.capability_id, []).append(item)

    for requirement in requirements:
        kind, separator, identifier = requirement.partition(".")
        if (
            not separator
            or not identifier
            or kind != kind.strip()
            or any(character.isspace() for character in kind)
            or identifier != identifier.strip()
            or any(character.isspace() for character in identifier)
            or "." in identifier and any(not part for part in identifier.split("."))
        ):
            raise CapabilityContractError(
                f"Malformed capability requirement: {requirement!r}."
            )
        if kind not in _CAPABILITY_KINDS:
            indeterminate.append(requirement)
            continue
        if kind in declared:
            (satisfied if identifier in declared[kind] else missing).append(requirement)
            continue

        records = evidence_by_id.get(identifier, [])
        applicable = [
            item for item in records
            if item.provider == manifest.provider and item.model == manifest.model
        ]
        if not applicable:
            indeterminate.append(requirement)
            continue
        fresh_verified = False
        rejected = False
        uncertain = False
        for item in applicable:
            if item.verification_status == "rejected":
                rejected = True
            elif item.verification_status != "verified":
                uncertain = True
            else:
                tested_at = _aware_datetime(item.tested_at, "tested_at")
                expired = (
                    item.expires_at is not None
                    and _aware_datetime(item.expires_at, "expires_at") <= instant
                )
                stale = (instant - tested_at).total_seconds() > max_age_seconds
                if tested_at > instant or expired or stale:
                    uncertain = True
                else:
                    fresh_verified = True
        if fresh_verified and not rejected and not uncertain:
            satisfied.append(requirement)
        elif rejected and not fresh_verified and not uncertain:
            missing.append(requirement)
        else:
            indeterminate.append(requirement)

    status = "incompatible" if missing else "indeterminate" if indeterminate else "compatible"
    return CapabilityCompatibility(
        status=status,
        satisfied=tuple(satisfied),
        missing=tuple(missing),
        indeterminate=tuple(indeterminate),
    )


__all__ = [
    "CAPABILITY_MANIFEST_SCHEMA",
    "CapabilityContractError",
    "CapabilityEvidence",
    "AgentCapabilityManifest",
    "CapabilityCompatibility",
    "evaluate_capability_requirements",
]
