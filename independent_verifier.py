"""Fail-closed claim assessment over independently authenticated evidence.

Source authentication proves provenance/integrity, not semantic support. A separate,
operator-configured claim_assessor must evaluate each claim against authenticated
content. Without one, claims remain indeterminate.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime
from typing import Any, Callable


class EvidenceVerificationError(ValueError):
    """Malformed claim/evidence contract; invalid input is never a pass."""


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise EvidenceVerificationError("Evidence content must be finite JSON data.") from error


def evidence_sha256(content: Any) -> str:
    return hashlib.sha256(_canonical(content).encode("utf-8")).hexdigest()


def _aware_timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


class IndependentEvidenceVerifier:
    """Authenticate evidence, then separately assess its meaning for each claim.

    claim_assessor(claim, authenticated_evidence) must return:
      {"status": "supports"|"contradicts"|"indeterminate",
       "assessor_id": non-empty string, "rationale": non-empty string}

    The assessor is a separately configured trust dependency, not a source of
    permissions. Its verdict is recorded, not treated as proof of universal truth.
    """

    verifier_id = "cyber-ia2-independent-evidence-v2"
    ASSESSMENT_STATUSES = {"supports", "contradicts", "indeterminate"}

    def __init__(self, source_authenticator: Callable[[dict[str, Any]], bool],
                 *, min_independent_sources: int = 2,
                 claim_assessor: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]] | None = None):
        if not callable(source_authenticator):
            raise EvidenceVerificationError("A source_authenticator adapter is required.")
        if (isinstance(min_independent_sources, bool)
                or not isinstance(min_independent_sources, int)
                or not 1 <= min_independent_sources <= 16):
            raise EvidenceVerificationError("min_independent_sources must be between 1 and 16.")
        if claim_assessor is not None and not callable(claim_assessor):
            raise EvidenceVerificationError("claim_assessor must be callable when configured.")
        self.source_authenticator = source_authenticator
        self.min_independent_sources = min_independent_sources
        self.claim_assessor = claim_assessor

    def _authenticate(self, item: Any) -> tuple[bool, str]:
        required = {"source_id", "independence_group", "method", "observed_at",
                    "content", "sha256", "relation"}
        if not isinstance(item, dict) or not required.issubset(item):
            return False, "malformed_evidence"
        for field in ("source_id", "independence_group", "method"):
            if not isinstance(item[field], str) or not item[field].strip():
                return False, "missing_" + field
        if not _aware_timestamp(item["observed_at"]):
            return False, "invalid_observed_at"
        if item["relation"] not in {"supports", "contradicts"}:
            return False, "invalid_relation"
        digest = item["sha256"]
        if not isinstance(digest, str) or len(digest) != 64:
            return False, "invalid_sha256"
        try:
            actual_digest = evidence_sha256(item["content"])
        except EvidenceVerificationError:
            return False, "invalid_content"
        if not hmac.compare_digest(actual_digest, digest.lower()):
            return False, "content_hash_mismatch"
        try:
            authenticated = self.source_authenticator(dict(item))
        except Exception:
            return False, "source_authentication_error"
        if authenticated is not True:
            return False, "source_not_authenticated"
        return True, "authenticated"

    @staticmethod
    def _validate_assessment(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise EvidenceVerificationError("claim_assessor must return an object.")
        status, assessor_id, rationale = (
            value.get("status"), value.get("assessor_id"), value.get("rationale")
        )
        if status not in IndependentEvidenceVerifier.ASSESSMENT_STATUSES:
            raise EvidenceVerificationError("claim_assessor returned an unsupported status.")
        if not isinstance(assessor_id, str) or not assessor_id.strip():
            raise EvidenceVerificationError("claim_assessor must identify itself.")
        if not isinstance(rationale, str) or not rationale.strip():
            raise EvidenceVerificationError("claim_assessor must provide a rationale.")
        limitations = value.get("limitations", [])
        if (not isinstance(limitations, list) or len(limitations) > 20
                or any(not isinstance(item, str) or not item.strip() for item in limitations)):
            raise EvidenceVerificationError("claim_assessor limitations must be a list of non-empty strings.")
        return {"status": status, "assessor_id": assessor_id.strip(),
                "rationale": rationale.strip()[:2000],
                "limitations": [item.strip()[:500] for item in limitations]}

    def verify(self, result: Any) -> dict[str, Any]:
        """Return verified/rejected only after authentication AND semantic assessment."""
        if not isinstance(result, dict):
            raise EvidenceVerificationError("Executor result must be an object.")
        claims = result.get("claims")
        if not isinstance(claims, list) or not claims:
            return {"status": "indeterminate", "verifier_id": self.verifier_id,
                    "reason": "claims_missing", "claims": []}
        claim_ids: set[str] = set()
        outcomes = []
        for index, claim in enumerate(claims):
            if not isinstance(claim, dict):
                raise EvidenceVerificationError(f"claims[{index}] must be an object.")
            claim_id, statement = claim.get("id"), claim.get("statement")
            if (not isinstance(claim_id, str) or not claim_id.strip()
                    or claim_id in claim_ids):
                raise EvidenceVerificationError(f"claims[{index}].id must be unique non-empty text.")
            if not isinstance(statement, str) or not statement.strip():
                raise EvidenceVerificationError(f"claims[{index}].statement must be non-empty text.")
            claim_ids.add(claim_id)
            evidence = claim.get("evidence")
            if not isinstance(evidence, list):
                raise EvidenceVerificationError(f"claims[{index}].evidence must be a list.")

            authenticated = []
            rejected_evidence = []
            groups = {"supports": set(), "contradicts": set()}
            for evidence_index, item in enumerate(evidence):
                valid, reason = self._authenticate(item)
                if not valid:
                    rejected_evidence.append({"index": evidence_index, "reason": reason})
                    continue
                authenticated.append(dict(item))
                groups[item["relation"]].add(item["independence_group"])

            support_count = len(groups["supports"])
            contradiction_count = len(groups["contradicts"])
            assessment = None
            reason = None
            if self.claim_assessor is None:
                status, reason = "indeterminate", "claim_assessor_not_configured"
            elif not authenticated:
                status, reason = "indeterminate", "no_authenticated_evidence"
            else:
                try:
                    assessment = self._validate_assessment(
                        self.claim_assessor(
                            {key: value for key, value in claim.items() if key != "evidence"},
                            authenticated,
                        )
                    )
                except Exception as error:
                    status, reason = "indeterminate", "claim_assessment_error:" + type(error).__name__
                else:
                    enough_support = support_count >= self.min_independent_sources
                    enough_contradiction = contradiction_count >= self.min_independent_sources
                    mixed = support_count > 0 and contradiction_count > 0
                    if mixed:
                        status, reason = "indeterminate", "conflicting_evidence_directions"
                    elif assessment["status"] == "supports" and enough_support:
                        status = "verified"
                    elif assessment["status"] == "contradicts" and enough_contradiction:
                        status = "rejected"
                    else:
                        status, reason = "indeterminate", (
                            "insufficient_independent_support"
                            if assessment["status"] == "supports" else
                            "insufficient_independent_contradiction"
                            if assessment["status"] == "contradicts" else
                            "semantic_assessment_indeterminate"
                        )

            outcomes.append({
                "claim_id": claim_id, "status": status, "reason": reason,
                "authenticated_support_groups": sorted(groups["supports"]),
                "authenticated_contradiction_groups": sorted(groups["contradicts"]),
                "support_source_count": support_count,
                "contradiction_source_count": contradiction_count,
                "semantic_assessment": assessment,
                "rejected_evidence": rejected_evidence,
            })
        statuses = {item["status"] for item in outcomes}
        overall = ("rejected" if "rejected" in statuses else
                   "verified" if statuses == {"verified"} else "indeterminate")
        report = {
            "status": overall, "verifier_id": self.verifier_id,
            "min_independent_sources": self.min_independent_sources,
            "semantic_assessment_configured": self.claim_assessor is not None,
            "claims": outcomes,
        }
        report["report_sha256"] = evidence_sha256(report)
        return report


__all__ = ["EvidenceVerificationError", "IndependentEvidenceVerifier", "evidence_sha256"]
