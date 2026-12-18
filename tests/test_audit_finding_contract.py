import copy
import unittest

from audit_finding_contract import (
    FINDING_SCHEMA, REPORT_SCHEMA, AuditFindingContractError,
    validate_audit_report, validate_finding,
)


def finding(**changes):
    value = {
        "schema": FINDING_SCHEMA, "schema_version": 1,
        "finding_id": "F-001", "asset_id": "lab-web-01",
        "title": "Missing authorization check",
        "description": "A synthetic test route returned protected content without the expected role.",
        "status": "suspected", "evidence_refs": ["EV-001"],
        "preconditions": ["Synthetic user is authenticated."],
        "impact_observed": "Protected synthetic fixture content was returned.",
        "impact_potential": "A real deployment with the same behavior could expose restricted data.",
        "severity": "medium", "confidence": 0.7,
        "severity_methodology": {
            "name": "CVSS", "version": "4.0",
            "inputs": {"vector": "not_assessed", "reason": "Synthetic fixture only"},
        },
        "limitations": ["Only the isolated fixture was tested."],
        "recommendations": ["Enforce role authorization at the server boundary."],
        "verification": {"status": "indeterminate"},
    }
    value.update(changes)
    return value


def report(findings=None):
    return {
        "schema": REPORT_SCHEMA, "schema_version": 1,
        "report_id": "R-001", "generated_at": "2026-12-18T12:00:00Z",
        "summary": "Synthetic laboratory review; no production systems were tested.",
        "scope": {
            "description": "Isolated synthetic web application fixture.",
            "included_assets": ["lab-web-01"],
            "excluded_assets": ["production"],
            "authorization_ref": "LAB-AUTH-001",
        },
        "methodology": {"name": "CYBER Team A", "version": "0.1.0"},
        "findings": findings if findings is not None else [finding()],
        "limitations": ["Results apply only to the synthetic fixture."],
    }


class AuditFindingContractTests(unittest.TestCase):
    def test_accepts_suspected_finding_with_indeterminate_verification(self):
        checked = validate_finding(finding())
        self.assertEqual(checked["status"], "suspected")

    def test_confirmed_finding_requires_verified_verdict_and_digest(self):
        value = finding(
            status="confirmed",
            verification={"status": "verified", "verifier_id": "VERITAS-v1",
                          "report_sha256": "a" * 64},
        )
        self.assertEqual(validate_finding(value)["verification"]["status"], "verified")

    def test_confirmed_finding_cannot_bypass_verification(self):
        with self.assertRaisesRegex(AuditFindingContractError, "require verification.status=verified"):
            validate_finding(finding(status="confirmed"))

    def test_false_positive_requires_rejected_verdict(self):
        value = finding(status="false_positive", verification={"status": "rejected"})
        self.assertEqual(validate_finding(value)["status"], "false_positive")
        with self.assertRaises(AuditFindingContractError):
            validate_finding(finding(status="false_positive", verification={"status": "verified",
                "verifier_id": "VERITAS-v1", "report_sha256": "b" * 64}))

    def test_not_reproducible_requires_indeterminate_verdict(self):
        value = finding(status="not_reproducible", verification={"status": "indeterminate"})
        self.assertEqual(validate_finding(value)["status"], "not_reproducible")

    def test_rejects_missing_evidence_refs(self):
        with self.assertRaises(AuditFindingContractError):
            validate_finding(finding(evidence_refs=[]))

    def test_rejects_invalid_confidence_and_boolean_confidence(self):
        for confidence in (-0.1, 1.1, True, "0.8"):
            with self.subTest(confidence=confidence), self.assertRaises(AuditFindingContractError):
                validate_finding(finding(confidence=confidence))

    def test_rejects_unhashable_status_values_without_leaking_type_errors(self):
        for field in ("status", "severity"):
            value = finding(**{field: []})
            with self.subTest(field=field), self.assertRaises(AuditFindingContractError):
                validate_finding(value)
        value = finding(verification={"status": []})
        with self.assertRaises(AuditFindingContractError):
            validate_finding(value)

    def test_rejects_unversioned_or_unknown_finding_fields(self):
        value = finding()
        value["unexpected"] = "not allowed"
        with self.assertRaises(AuditFindingContractError):
            validate_finding(value)

    def test_accepts_report_with_in_scope_finding(self):
        checked = validate_audit_report(report())
        self.assertEqual(checked["findings"][0]["finding_id"], "F-001")

    def test_rejects_findings_outside_declared_scope(self):
        value = finding(asset_id="other-asset")
        with self.assertRaisesRegex(AuditFindingContractError, "outside report scope"):
            validate_audit_report(report([value]))

    def test_rejects_asset_scope_overlap(self):
        value = report([])
        value["scope"]["excluded_assets"].append("lab-web-01")
        with self.assertRaisesRegex(AuditFindingContractError, "both included and excluded"):
            validate_audit_report(value)

    def test_rejects_duplicate_finding_ids(self):
        with self.assertRaisesRegex(AuditFindingContractError, "duplicate finding IDs"):
            validate_audit_report(report([finding(), finding(asset_id="lab-web-01")]))

    def test_rejects_timezone_free_report_timestamp(self):
        value = report([])
        value["generated_at"] = "2026-12-18T12:00:00"
        with self.assertRaises(AuditFindingContractError):
            validate_audit_report(value)


if __name__ == "__main__":
    unittest.main()
