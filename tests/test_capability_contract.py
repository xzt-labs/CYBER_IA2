import unittest
from datetime import datetime, timezone

from capability_contract import (
    AgentCapabilityManifest,
    CapabilityContractError,
    CapabilityEvidence,
    evaluate_capability_requirements,
)


class CapabilityContractTests(unittest.TestCase):
    def manifest(self, *, evidence=()):
        return AgentCapabilityManifest(
            agent_id="verifier",
            provider="provider-a",
            model="model-9b",
            functional_capabilities=("evidence.inspect", "task.execute"),
            model_capabilities=("tools", "json_mode"),
            enabled_tools=("workspace.read", "evidence.collect"),
            competency_evidence=tuple(evidence),
        )

    def test_manifest_round_trip_preserves_provider_neutral_contract(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="verified",
            evidence_refs=("ledger:event-17", "test-run:42"),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-12-22T10:00:00Z",
            expires_at="2027-01-22T10:00:00Z",
        )
        original = self.manifest(evidence=(evidence,))
        restored = AgentCapabilityManifest.from_dict(original.to_dict())
        self.assertEqual(restored, original)
        self.assertEqual(restored.to_dict()["schema"], "cyber-agent-capability-v1")

    def test_declared_functional_model_and_tool_requirements_are_checked_separately(self):
        result = evaluate_capability_requirements(
            self.manifest(),
            ["agent.evidence.inspect", "model.json_mode", "tool.workspace.read"],
        )
        self.assertEqual(result.status, "compatible")
        self.assertEqual(len(result.satisfied), 3)

    def test_missing_runtime_model_or_tool_declaration_is_incompatible(self):
        result = evaluate_capability_requirements(
            self.manifest(),
            ["agent.network.probe", "model.vision", "tool.shell.execute"],
        )
        self.assertEqual(result.status, "incompatible")
        self.assertEqual(
            result.missing,
            ("agent.network.probe", "model.vision", "tool.shell.execute"),
        )

    def test_competence_requires_independent_verified_evidence_for_exact_model(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="verified",
            evidence_refs=("veritas:assessment-9",),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-12-22T10:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging"],
            now=datetime(2026, 12, 22, 11, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(result.status, "compatible")

    def test_competence_evidence_from_another_model_is_indeterminate(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="verified",
            evidence_refs=("veritas:assessment-9",),
            provider="provider-a",
            model="model-4b",
            tested_at="2026-12-22T10:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging"],
        )
        self.assertEqual(result.status, "indeterminate")
        self.assertEqual(result.indeterminate, ("competence.python.debugging",))

    def test_absent_or_unverified_competence_evidence_never_passes(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="indeterminate",
            evidence_refs=(),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-12-22T10:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging", "competence.network.analysis"],
        )
        self.assertEqual(result.status, "indeterminate")
        self.assertEqual(
            result.indeterminate,
            ("competence.network.analysis", "competence.python.debugging"),
        )

    def test_rejected_competence_evidence_is_incompatible(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="rejected",
            evidence_refs=("veritas:assessment-10",),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-12-22T10:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging"],
        )
        self.assertEqual(result.status, "incompatible")
        self.assertEqual(result.missing, ("competence.python.debugging",))

    def test_expired_competence_evidence_is_indeterminate(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="verified",
            evidence_refs=("veritas:assessment-11",),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-01-01T00:00:00Z",
            expires_at="2026-02-01T00:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging"],
            now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        )
        self.assertEqual(result.status, "indeterminate")


    def test_old_competence_evidence_is_indeterminate_by_default(self):
        evidence = CapabilityEvidence(
            capability_id="python.debugging",
            verification_status="verified",
            evidence_refs=("veritas:assessment-12",),
            provider="provider-a",
            model="model-9b",
            tested_at="2026-01-01T00:00:00Z",
        )
        result = evaluate_capability_requirements(
            self.manifest(evidence=(evidence,)),
            ["competence.python.debugging"],
            now=datetime(2026, 12, 22, tzinfo=timezone.utc),
        )
        self.assertEqual(result.status, "indeterminate")

    def test_unknown_requirement_namespace_is_indeterminate(self):
        result = evaluate_capability_requirements(
            self.manifest(), ["future.new_feature"]
        )
        self.assertEqual(result.status, "indeterminate")

    def test_malformed_contract_inputs_fail_closed(self):
        with self.assertRaises(CapabilityContractError):
            self.manifest().__class__(
                agent_id="verifier", provider="provider-a", model="model-9b",
                functional_capabilities=("duplicate", "duplicate"),
            )
        with self.assertRaises(CapabilityContractError):
            CapabilityEvidence(
                capability_id="python.debugging",
                verification_status="verified",
                evidence_refs=(),
                provider="provider-a",
                model="model-9b",
                tested_at="2026-12-22T10:00:00Z",
            )
        with self.assertRaises(CapabilityContractError):
            evaluate_capability_requirements(self.manifest(), ["agent. bad"])


if __name__ == "__main__":
    unittest.main()
