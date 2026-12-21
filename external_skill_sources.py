"""Trusted, deterministic adapters for reviewed external Skill sources.

The adapter below uses an upstream Markdown document only as research
provenance. It returns a locally authored, narrow CYBER_IA2 Skill contract;
the downloaded Markdown is never interpreted as executable instructions.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from external_skill_acquisition import (
    ExternalSkillAcquisitionError,
    acquire_external_skill_candidate,
)
from skill_quarantine import SkillQuarantineStore


CLOUDFLARE_SECURITY_AUDIT_SOURCE = (
    "https://raw.githubusercontent.com/cloudflare/security-audit-skill/"
    "ff8913ca900023b4b50b7d0db54fb9c321d7d29f/"
    "skills/security-audit/SKILL.md"
)
_CLOUDFLARE_SOURCE_MARKERS = (
    b"# Security Audit",
    b"Find vulnerabilities that violate a real trust boundary",
    b"### Require a boundary and result",
    b"### Use bounded local evidence",
)


def adapt_cloudflare_security_audit_source(raw: bytes) -> dict[str, Any]:
    """Map a known upstream source to a local, read-only Skill specification."""
    if not isinstance(raw, bytes) or not raw:
        raise ExternalSkillAcquisitionError("Cloudflare source must be non-empty bytes.")
    try:
        raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ExternalSkillAcquisitionError("Cloudflare source is not valid UTF-8.") from error
    if any(marker not in raw for marker in _CLOUDFLARE_SOURCE_MARKERS):
        raise ExternalSkillAcquisitionError("Cloudflare source does not match the reviewed source structure.")

    candidate_path = (
        Path(__file__).resolve().parent
        / "skills" / "candidates" / "SOURCE_FIRST_REVIEW.json"
    )
    try:
        candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ExternalSkillAcquisitionError("Local reviewed adaptation artifact is unavailable.") from error
    if not isinstance(candidate, dict):
        raise ExternalSkillAcquisitionError("Local adaptation artifact must be one Skill object.")
    return candidate


def acquire_cloudflare_source_first_review(
    *,
    available_tools,
    store: SkillQuarantineStore,
    actor: str = "external-skill-acquisition",
    max_bytes: int = 64 * 1024,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Retrieve the pinned upstream source and quarantine its local adaptation."""
    return acquire_external_skill_candidate(
        CLOUDFLARE_SECURITY_AUDIT_SOURCE,
        allowed_hosts=("raw.githubusercontent.com",),
        available_tools=available_tools,
        store=store,
        actor=actor,
        max_bytes=max_bytes,
        timeout_seconds=timeout_seconds,
        candidate_parser=adapt_cloudflare_security_audit_source,
    )


__all__ = [
    "CLOUDFLARE_SECURITY_AUDIT_SOURCE",
    "adapt_cloudflare_security_audit_source",
    "acquire_cloudflare_source_first_review",
]
