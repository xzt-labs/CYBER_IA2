import copy
import json
import unittest
from pathlib import Path

from audit_finding_contract import (
    FINDING_SCHEMA, REPORT_SCHEMA, AuditFindingContractError,
    validate_audit_report, validate_finding,
)
from independent_verifier import IndependentEvidenceVerifier, evidence_sha256


FIXTURE = Path(__file__).parent / "fixtures" / "audit_team_a" / "synthetic_access_control_case.json"


def load_case():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def authenticated_source(record, expected_groups=None):
    expected_groups = expected_groups or {
        "fixture-observer-a": "lab-owner-a",
        "fixture-observer-b": "lab-owner-b",
    }
    claim = record.get("claim", {})
    content = record.get("content", {})
    case = load_case()
    return (
        record.get("source_id") in expected_groups
        and record.get("independence_group") == expected_groups[record["source_id"]]
        and claim.get("id") == case["claim"]["id"]
        and claim.get("statement") == case["claim"]["statement"]
        and record.get("relation") == "supports"
        and content == {
            "case_id": "SYNTH-AC-001",
            "principal": "synthetic-user-unauthorized",
            "resource": "synthetic-protected-record",
            "result": "allowed",
            "expected": "denied",
        }
    )


def verification_result(case, source_authenticator=authenticated_source):
    evidence = []
    for source in case["evidence"]:
        content = copy.deepcopy(case["expected_observation"])
        evidence.append({
            **source, "content": content, "sha256": evidence_sha256(content),
        })
    verifier = IndependentEvidenceVerifier(source_authenticator, min_independent_sources=2)
    return verifier.verify({"claims": [{
        **case["claim"], "evidence": evidence,
    }]})


def finding_from_verification(case, verification):
    outcome = verification["claims"][0]
    confirmed = verification["status"] == "verified" and outcome["status"] == "verified"
    return {
        "schema": FINDING_SCHEMA, "schema_version": 1,
        "finding_id": "F-SYNTH-AC-001", "asset_id": "synthetic-app-01",
        "title": "Synthetic access-control boundary failure",
        "description": case["claim"]["statement"],
        "status": "confirmed" if confirmed else "indeterminate",
        "evidence_refs": ["EV-SYNTH-A", "EV-SYNTH-B"],
        "preconditions": ["Synthetic user has no privileged role."],
        "impact_observed": "The fixture returned a synthetic protected record.",
        "impact_potential": "A similar defect in a real application could expose restricted records.",
        "severity": "medium" if confirmed else "unassessed",
        "confidence": 0.95 if confirmed else 0.35,
        "severity_methodology": {
            "name": "Synthetic fixture rubric", "version": "1.0",
            "inputs": {"production_impact": "not_assessed"},
        },
        "limitations": ["This test uses a static synthetic fixture and no network service."],
        "recommendations": ["Enforce authorization on the server-side resource boundary."],
        "verification": {
            "status": verification["status"],
            **({"verifier_id": verification["verifier_id"],
                "report_sha256": verification["report_sha256"]} if confirmed else {}),
        },
    }


def report_from_finding(case, finding):
    return {
        "schema": REPORT_SCHEMA, "schema_version": 1,
        "report_id": "R-SYNTH-AC-001", "generated_at": "2026-12-18T12:05:00Z",
        "summary": "Synthetic-only access-control validation; no production systems were contacted.",
        "scope": case["scope"],
        "methodology": {"name": "CYBER Team A synthetic test", "version": "1.0"},
        "findings": [finding],
        "limitations": ["No live host, network, account or customer data was accessed."],
    }


class AuditTeamASyntheticEndToEndTests(unittest.TestCase):
    def test_two_independent_authenticated_sources_produce_confirmed_report(self):
        case = load_case()
        verification = verification_result(case)
        self.assertEqual(verification["status"], "verified")
        finding = finding_from_verification(case, verification)
        checked_finding = validate_finding(finding)
        self.assertEqual(checked_finding["status"], "confirmed")
        report = validate_audit_report(report_from_finding(case, checked_finding))
        self.assertEqual(report["findings"][0]["verification"]["status"], "verified")

    def test_shared_source_owner_cannot_be_counted_as_two_independent_sources(self):
        case = load_case()
        case["evidence"][1]["independence_group"] = "lab-owner-a"
        same_owner_authenticator = lambda record: authenticated_source(
            record, {"fixture-observer-a": "lab-owner-a",
                     "fixture-observer-b": "lab-owner-a"}
        )
        verification = verification_result(case, same_owner_authenticator)
        self.assertEqual(verification["status"], "indeterminate")
        finding = finding_from_verification(case, verification)
        self.assertEqual(finding["status"], "indeterminate")
        checked = validate_finding(finding)
        self.assertEqual(checked["verification"]["status"], "indeterminate")

    def test_unrelated_evidence_cannot_confirm_the_claim(self):
        case = load_case()
        case["expected_observation"]["result"] = "denied"
        verification = verification_result(case)
        self.assertEqual(verification["status"], "indeterminate")
        finding = finding_from_verification(case, verification)
        self.assertEqual(finding["status"], "indeterminate")
        validate_audit_report(report_from_finding(case, finding))

    def test_unverified_claim_cannot_be_promoted_to_confirmed(self):
        case = load_case()
        verification = {"status": "indeterminate", "claims": [{
            "claim_id": case["claim"]["id"], "status": "indeterminate",
        }]}
        finding = finding_from_verification(case, verification)
        finding["status"] = "confirmed"
        with self.assertRaises(AuditFindingContractError):
            validate_finding(finding)


if __name__ == "__main__":
    unittest.main()
