"""Fail-closed verification of claims against independently authenticated evidence.

This module verifies evidence envelopes, not the truth of arbitrary statements by
itself. A trusted source_authenticator adapter must independently establish that
each evidence item really came from its declared source. Declared provenance alone
is never sufficient for a verified verdict.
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
    """Verify claim evidence using a separately supplied source authenticator.

    Evidence item fields:
      source_id, independence_group, method, observed_at, content, sha256,
      relation ("supports" or "contradicts").

    The authenticator receives the complete evidence item plus its claim context
    under the reserved claim key. It must independently fetch/validate the source
    and establish that the evidence relation applies to that claim. It must not
    trust fields supplied by the executor or planner. Exceptions and non-True
    responses fail closed.
    """

    verifier_id = "cyber-ia2-independent-evidence-v1"

    def __init__(self, source_authenticator: Callable[[dict[str, Any]], bool],
                 *, min_independent_sources: int = 2):
        if not callable(source_authenticator):
            raise EvidenceVerificationError("A source_authenticator adapter is required.")
        if (isinstance(min_independent_sources, bool)
                or not isinstance(min_independent_sources, int)
                or not 1 <= min_independent_sources <= 16):
            raise EvidenceVerificationError("min_independent_sources must be between 1 and 16.")
        self.source_authenticator = source_authenticator
        self.min_independent_sources = min_independent_sources

    def _authenticate(self, item: Any, claim: dict[str, Any]) -> tuple[bool, str]:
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
            authenticated_record = dict(item)
            authenticated_record["claim"] = {
                "id": claim["id"], "statement": claim["statement"],
            }
            authenticated = self.source_authenticator(authenticated_record)
        except Exception:
            return False, "source_authentication_error"
        if authenticated is not True:
            return False, "source_not_authenticated"
        return True, "authenticated"

    def verify(self, result: Any) -> dict[str, Any]:
        """Return verified, rejected, or indeterminate with claim-level evidence."""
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
            authenticated_groups = {"supports": set(), "contradicts": set()}
            rejected_evidence = []
            for evidence_index, item in enumerate(evidence):
                valid, reason = self._authenticate(item, claim)
                if not valid:
                    rejected_evidence.append({"index": evidence_index, "reason": reason})
                    continue
                authenticated_groups[item["relation"]].add(item["independence_group"])
            support_count = len(authenticated_groups["supports"])
            contradiction_count = len(authenticated_groups["contradicts"])
            if contradiction_count >= self.min_independent_sources:
                status = "rejected"
            elif support_count >= self.min_independent_sources and contradiction_count == 0:
                status = "verified"
            else:
                status = "indeterminate"
            outcomes.append({
                "claim_id": claim_id, "status": status,
                "authenticated_support_groups": sorted(authenticated_groups["supports"]),
                "authenticated_contradiction_groups": sorted(authenticated_groups["contradicts"]),
                "support_source_count": support_count,
                "contradiction_source_count": contradiction_count,
                "rejected_evidence": rejected_evidence,
            })
        statuses = {item["status"] for item in outcomes}
        overall = ("rejected" if "rejected" in statuses else
                   "verified" if statuses == {"verified"} else "indeterminate")
        report = {
            "status": overall, "verifier_id": self.verifier_id,
            "min_independent_sources": self.min_independent_sources,
            "claims": outcomes,
        }
        report["report_sha256"] = evidence_sha256(report)
        return report


__all__ = ["EvidenceVerificationError", "IndependentEvidenceVerifier", "evidence_sha256"]
