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


def fixture_assessor(status="supports"):
    def assess(claim, evidence):
        return {
            "status": status, "assessor_id": "deterministic-test-fixture",
            "rationale": "Explicit test fixture; not a production semantic model.",
        }
    return assess


class IndependentEvidenceVerifierTests(unittest.TestCase):
    def setUp(self):
        self.authenticator = lambda evidence: evidence.get("source_id") in {
            "source-a", "source-b", "source-c"
        }
        self.verifier = IndependentEvidenceVerifier(
            self.authenticator, claim_assessor=fixture_assessor()
        )

    def test_two_authenticated_independent_sources_plus_assessment_verify_claim(self):
        report = self.verifier.verify(result([
            item("source-a", "operator-a"), item("source-b", "operator-b")
        ]))
        self.assertEqual(report["status"], "verified")
        self.assertEqual(report["claims"][0]["support_source_count"], 2)
        self.assertEqual(report["claims"][0]["semantic_assessment"]["assessor_id"],
                         "deterministic-test-fixture")
        self.assertEqual(len(report["report_sha256"]), 64)

    def test_authenticated_sources_without_semantic_assessor_are_indeterminate(self):
        verifier = IndependentEvidenceVerifier(self.authenticator)
        report = verifier.verify(result([
            item("source-a", "operator-a"), item("source-b", "operator-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["reason"], "claim_assessor_not_configured")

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

    def test_independent_semantic_contradiction_rejects_claim(self):
        verifier = IndependentEvidenceVerifier(
            self.authenticator, claim_assessor=fixture_assessor("contradicts")
        )
        report = verifier.verify(result([
            item("source-a", "group-a", "contradicts"),
            item("source-b", "group-b", "contradicts"),
        ]))
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["claims"][0]["semantic_assessment"]["status"], "contradicts")

    def test_declared_contradiction_without_semantic_assessment_is_not_rejected(self):
        verifier = IndependentEvidenceVerifier(self.authenticator)
        report = verifier.verify(result([
            item("source-a", "group-a", "contradicts"),
            item("source-b", "group-b", "contradicts"),
        ]))
        self.assertEqual(report["status"], "indeterminate")

    def test_mixed_support_and_contradiction_is_indeterminate(self):
        report = self.verifier.verify(result([
            item("source-a", "group-a", "supports"),
            item("source-b", "group-b", "contradicts"),
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["reason"], "conflicting_evidence_directions")

    def test_single_contradiction_is_insufficient(self):
        verifier = IndependentEvidenceVerifier(
            self.authenticator, claim_assessor=fixture_assessor("contradicts")
        )
        report = verifier.verify(result([item("source-a", "group-a", "contradicts")]))
        self.assertEqual(report["status"], "indeterminate")

    def test_semantic_assessor_indeterminate_never_passes(self):
        verifier = IndependentEvidenceVerifier(
            self.authenticator, claim_assessor=fixture_assessor("indeterminate")
        )
        report = verifier.verify(result([
            item("source-a", "group-a"), item("source-b", "group-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")

    def test_assessor_exception_fails_closed(self):
        verifier = IndependentEvidenceVerifier(
            self.authenticator,
            claim_assessor=lambda *_: (_ for _ in ()).throw(RuntimeError()),
        )
        report = verifier.verify(result([
            item("source-a", "group-a"), item("source-b", "group-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["reason"], "claim_assessment_error:RuntimeError")

    def test_malformed_assessor_response_fails_closed(self):
        verifier = IndependentEvidenceVerifier(
            self.authenticator, claim_assessor=lambda *_: {"status": "supported"}
        )
        report = verifier.verify(result([
            item("source-a", "group-a"), item("source-b", "group-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")

    def test_missing_claims_are_indeterminate(self):
        self.assertEqual(self.verifier.verify({"status": "completed"})["status"],
                         "indeterminate")

    def test_malformed_claim_contract_raises(self):
        with self.assertRaises(EvidenceVerificationError):
            self.verifier.verify({"claims": [{"id": "x", "statement": "", "evidence": []}]})

    def test_authenticator_exception_fails_closed(self):
        verifier = IndependentEvidenceVerifier(
            lambda _: (_ for _ in ()).throw(RuntimeError()),
            claim_assessor=fixture_assessor(),
        )
        report = verifier.verify(result([
            item("source-a", "group-a"), item("source-b", "group-b")
        ]))
        self.assertEqual(report["status"], "indeterminate")


if __name__ == "__main__":
    unittest.main()
