"""Strict, provider-neutral contracts for audit findings and reports."""
from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any

FINDING_SCHEMA = "cyber-ia2-audit-finding-v1"
REPORT_SCHEMA = "cyber-ia2-audit-report-v1"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_FINDING_STATUSES = {
    "observed", "suspected", "confirmed", "not_reproducible",
    "false_positive", "indeterminate",
}
_SEVERITIES = {"critical", "high", "medium", "low", "info", "unassessed"}
_VERIFICATION_STATUSES = {"verified", "rejected", "indeterminate"}


class AuditFindingContractError(ValueError):
    """Invalid audit finding or report; invalid input is never accepted."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuditFindingContractError(f"{field} must be non-empty text.")
    return value.strip()


def _string_list(value: Any, field: str, *, minimum: int = 0,
                 maximum: int = 256) -> list[str]:
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise AuditFindingContractError(f"{field} must be a list with {minimum}..{maximum} items.")
    normalized = [_text(item, field) for item in value]
    if len(normalized) != len(set(normalized)):
        raise AuditFindingContractError(f"{field} must not contain duplicates.")
    return normalized


def _timestamp(value: Any, field: str) -> str:
    text = _text(value, field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise AuditFindingContractError(f"{field} must be an ISO-8601 timestamp.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AuditFindingContractError(f"{field} must include a timezone.")
    return text


def _object(value: Any, field: str, required: set[str], allowed: set[str]) -> dict:
    if not isinstance(value, dict):
        raise AuditFindingContractError(f"{field} must be an object.")
    missing = required - value.keys()
    unknown = value.keys() - allowed
    if missing or unknown:
        raise AuditFindingContractError(
            f"{field} fields invalid; missing={sorted(missing)}, unknown={sorted(unknown)}."
        )
    return value


def validate_finding(finding: Any) -> dict[str, Any]:
    """Validate one finding and enforce consistency with independent verification."""
    fields = {
        "schema", "schema_version", "finding_id", "asset_id", "title", "description",
        "status", "evidence_refs", "preconditions", "impact_observed", "impact_potential",
        "severity", "confidence", "severity_methodology", "limitations", "recommendations",
        "verification",
    }
    data = _object(finding, "finding", fields, fields)
    if data["schema"] != FINDING_SCHEMA or data["schema_version"] != 1:
        raise AuditFindingContractError("Unsupported finding schema.")
    for field in ("finding_id", "asset_id"):
        value = _text(data[field], field)
        if not _ID.fullmatch(value):
            raise AuditFindingContractError(f"{field} has an invalid format.")
    for field in ("title", "description", "impact_observed", "impact_potential"):
        _text(data[field], field)
    status = data["status"]
    if not isinstance(status, str) or status not in _FINDING_STATUSES:
        raise AuditFindingContractError("finding.status is not allowed.")
    severity = data["severity"]
    if not isinstance(severity, str) or severity not in _SEVERITIES:
        raise AuditFindingContractError("finding.severity is not allowed.")
    confidence = data["confidence"]
    if (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1):
        raise AuditFindingContractError("finding.confidence must be a number from 0 to 1.")
    evidence_refs = _string_list(data["evidence_refs"], "evidence_refs", minimum=1)
    _string_list(data["preconditions"], "preconditions")
    _string_list(data["limitations"], "limitations")
    _string_list(data["recommendations"], "recommendations")

    methodology = _object(
        data["severity_methodology"], "severity_methodology",
        {"name", "version", "inputs"}, {"name", "version", "inputs"},
    )
    _text(methodology["name"], "severity_methodology.name")
    _text(methodology["version"], "severity_methodology.version")
    if not isinstance(methodology["inputs"], dict):
        raise AuditFindingContractError("severity_methodology.inputs must be an object.")

    verification = _object(
        data["verification"], "verification", {"status"},
        {"status", "verifier_id", "report_sha256"},
    )
    verification_status = verification["status"]
    if not isinstance(verification_status, str) or verification_status not in _VERIFICATION_STATUSES:
        raise AuditFindingContractError("verification.status is not allowed.")
    if verification_status == "verified":
        _text(verification.get("verifier_id"), "verification.verifier_id")
        digest = verification.get("report_sha256")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise AuditFindingContractError("Verified findings require a valid report_sha256.")
    elif "report_sha256" in verification and not _SHA256.fullmatch(
        verification["report_sha256"] if isinstance(verification["report_sha256"], str) else ""
    ):
        raise AuditFindingContractError("verification.report_sha256 must be a SHA-256 digest.")

    required_verification = {
        "confirmed": "verified",
        "false_positive": "rejected",
        "not_reproducible": "indeterminate",
        "indeterminate": "indeterminate",
    }
    expected = required_verification.get(status)
    if expected is not None and verification_status != expected:
        raise AuditFindingContractError(
            f"{status} findings require verification.status={expected}."
        )
    normalized = copy.deepcopy(data)
    normalized["finding_id"] = data["finding_id"].strip()
    normalized["asset_id"] = data["asset_id"].strip()
    normalized["evidence_refs"] = evidence_refs
    return normalized


def validate_audit_report(report: Any) -> dict[str, Any]:
    """Validate a report envelope and every contained finding."""
    fields = {
        "schema", "schema_version", "report_id", "generated_at", "summary",
        "scope", "methodology", "findings", "limitations",
    }
    data = _object(report, "report", fields, fields)
    if data["schema"] != REPORT_SCHEMA or data["schema_version"] != 1:
        raise AuditFindingContractError("Unsupported audit report schema.")
    report_id = _text(data["report_id"], "report_id")
    if not _ID.fullmatch(report_id):
        raise AuditFindingContractError("report_id has an invalid format.")
    generated_at = _timestamp(data["generated_at"], "generated_at")
    _text(data["summary"], "summary")

    scope = _object(
        data["scope"], "scope",
        {"description", "included_assets", "excluded_assets", "authorization_ref"},
        {"description", "included_assets", "excluded_assets", "authorization_ref"},
    )
    _text(scope["description"], "scope.description")
    _text(scope["authorization_ref"], "scope.authorization_ref")
    included = _string_list(scope["included_assets"], "scope.included_assets", minimum=1)
    excluded = _string_list(scope["excluded_assets"], "scope.excluded_assets")
    overlap = set(included) & set(excluded)
    if overlap:
        raise AuditFindingContractError(f"Assets cannot be both included and excluded: {sorted(overlap)}.")

    methodology = _object(
        data["methodology"], "methodology", {"name", "version"}, {"name", "version"},
    )
    _text(methodology["name"], "methodology.name")
    _text(methodology["version"], "methodology.version")

    raw_findings = data["findings"]
    if not isinstance(raw_findings, list) or len(raw_findings) > 1000:
        raise AuditFindingContractError("report.findings must be a list of at most 1000 items.")
    findings = [validate_finding(item) for item in raw_findings]
    identifiers = [item["finding_id"] for item in findings]
    if len(identifiers) != len(set(identifiers)):
        raise AuditFindingContractError("report.findings contains duplicate finding IDs.")
    included_set = set(included)
    out_of_scope = sorted({item["asset_id"] for item in findings} - included_set)
    if out_of_scope:
        raise AuditFindingContractError(f"Findings reference assets outside report scope: {out_of_scope}.")
    limitations = _string_list(data["limitations"], "report.limitations")

    normalized = copy.deepcopy(data)
    normalized["report_id"] = report_id
    normalized["generated_at"] = generated_at
    normalized["findings"] = findings
    normalized["limitations"] = limitations
    return normalized


__all__ = [
    "FINDING_SCHEMA", "REPORT_SCHEMA", "AuditFindingContractError",
    "validate_finding", "validate_audit_report",
]
