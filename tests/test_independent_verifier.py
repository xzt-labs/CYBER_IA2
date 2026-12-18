import unittest
from datetime import datetime, timezone

from independent_verifier import (
    EvidenceVerificationError, IndependentEvidenceVerifier, evidence_sha256,
)


def item(source, group, relation="supports", content=None):
    payload = content if content is not None else {"observation": source}
    return {
        "source_id": source, "independence_group": group,
        "method": "independent_read_only_probe",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "content": payload, "sha256": evidence_sha256(payload),
        "relation": relation,
    }


def result(evidence):
    return {"status": "completed", "claims": [
        {"id": "claim-1", "statement": "The target is healthy", "evidence": evidence}
    ]}


class IndependentEvidenceVerifierTests(unittest.TestCase):
    def setUp(self):
        self.verifier = IndependentEvidenceVerifier(lambda evidence: evidence.get("source_id") in {
            "source-a", "source-b", "source-c"
        })

    def test_two_authenticated_independent_sources_verify_claim(self):
        report = self.verifier.verify(result([
            item("source-a", "operator-a"), item("source-b", "operator-b")
        ]))
        self.assertEqual(report["status"], "verified")
        self.assertEqual(report["claims"][0]["support_source_count"], 2)
        self.assertEqual(len(report["report_sha256"]), 64)

    def test_same_independence_group_does_not_count_twice(self):
        report = self.verifier.verify(result([
            item("source-a", "same-owner"), item("source-b", "same-owner")
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["support_source_count"], 1)

    def test_unauthenticated_source_never_supports_claim(self):
        report = self.verifier.verify(result([
            item("untrusted", "group-a"), item("source-b", "group-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["support_source_count"], 1)

    def test_tampered_content_hash_is_rejected_as_evidence(self):
        evidence = [item("source-a", "group-a"), item("source-b", "group-b")]
        evidence[0]["content"] = {"observation": "tampered"}
        report = self.verifier.verify(result(evidence))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["rejected_evidence"][0]["reason"],
                         "content_hash_mismatch")

    def test_independent_contradiction_rejects_claim(self):
        report = self.verifier.verify(result([
            item("source-a", "group-a", "supports"),
            item("source-b", "group-b", "contradicts"),
            item("source-c", "group-c", "contradicts"),
        ]))
        self.assertEqual(report["status"], "rejected")

    def test_single_contradiction_makes_claim_indeterminate(self):
        report = self.verifier.verify(result([
            item("source-a", "group-a", "supports"),
            item("source-b", "group-b", "supports"),
            item("source-c", "group-c", "contradicts"),
        ]))
        self.assertEqual(report["status"], "indeterminate")

    def test_missing_claims_are_indeterminate(self):
        self.assertEqual(self.verifier.verify({"status": "completed"})["status"],
                         "indeterminate")

    def test_malformed_claim_contract_raises(self):
        with self.assertRaises(EvidenceVerificationError):
            self.verifier.verify({"claims": [{"id": "x", "statement": "", "evidence": []}]})

    def test_authenticator_receives_claim_context_for_relation_validation(self):
        seen = []
        def authenticate(record):
            seen.append(record)
            claim = record.get("claim", {})
            content = record.get("content", {})
            return (
                claim.get("statement") == "The target is healthy"
                and record.get("relation") == "supports"
                and content.get("observation") == "healthy"
                and record.get("source_id") in {"source-a", "source-b"}
            )
        verifier = IndependentEvidenceVerifier(authenticate)
        evidence = [
            item("source-a", "group-a", content={"observation": "healthy"}),
            item("source-b", "group-b", content={"observation": "healthy"}),
        ]
        report = verifier.verify(result(evidence))
        self.assertEqual(report["status"], "verified")
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0]["claim"]["id"], "claim-1")
        self.assertEqual(seen[0]["claim"]["statement"], "The target is healthy")

    def test_authenticator_can_reject_evidence_unrelated_to_claim(self):
        def authenticate(record):
            return (
                record.get("claim", {}).get("statement") == "The target is healthy"
                and record.get("relation") == "supports"
                and record.get("content", {}).get("observation") == "healthy"
            )
        verifier = IndependentEvidenceVerifier(authenticate)
        report = verifier.verify(result([
            item("source-a", "group-a", content={"observation": "database version"}),
            item("source-b", "group-b", content={"observation": "database version"}),
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["support_source_count"], 0)

    def test_authenticator_exception_fails_closed(self):
        verifier = IndependentEvidenceVerifier(lambda _: (_ for _ in ()).throw(RuntimeError()))
        report = verifier.verify(result([item("source-a", "group-a"),
                                         item("source-b", "group-b")]))
        self.assertEqual(report["status"], "indeterminate")


if __name__ == "__main__":
    unittest.main()
