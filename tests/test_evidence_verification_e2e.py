"""Cold end-to-end tests for authentication AND semantic claim assessment."""
import copy
import tempfile
import unittest
from pathlib import Path

from agent_runtime import build_independent_evidence_verifier
from evidence_sources import LocalFileEvidenceSource
from task_contract import create_task, load_task_checkpoint
from task_orchestrator import run_task
from task_supervisor import SupervisedStepExecutor


class EvidenceProducingExecutor:
    provider = "cold-test"
    model = "deterministic-fixture"

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def execute(self, task, step):
        self.calls += 1
        return copy.deepcopy(self.results.pop(0))


def _assessor(claim, evidence):
    # Deterministic test double only; production semantic assessment is not supplied here.
    return {
        "status": "supports",
        "assessor_id": "cold-test-fixture",
        "rationale": "The fixture explicitly marks this scenario as supported.",
    }


def _task(task_id="evidence-e2e-001"):
    return create_task(
        task_id,
        "Verify a claim using two independently configured evidence sources.",
        plan=[{
            "id": "verify-claim",
            "acceptance": {"checks": [
                {"path": "exit_code", "operator": "equals", "value": 0},
                {"path": "artifact", "operator": "non_empty"},
            ]},
            "verification": {"required": True, "min_independent_sources": 2},
            "budget": {"max_attempts": 2},
        }],
    )


def _result(evidence):
    return {
        "status": "completed",
        "exit_code": 0,
        "artifact": "claim-report.json",
        "claims": [{
            "id": "claim-1",
            "statement": "The two configured sources report the expected state.",
            "evidence": evidence,
        }],
    }


class ColdEvidenceVerificationE2ETests(unittest.TestCase):
    def _sources(self, root_a, root_b, *, group_b="admin-b"):
        Path(root_a, "report.txt").write_text("source A: state is ready", encoding="utf-8")
        Path(root_b, "report.txt").write_text("source B: state is ready", encoding="utf-8")
        return [
            LocalFileEvidenceSource("source-a", "admin-a", root_a),
            LocalFileEvidenceSource("source-b", group_b, root_b),
        ]

    def test_task_completes_only_after_authentication_and_semantic_assessment(self):
        with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b, tempfile.TemporaryDirectory() as checkpoints:
            adapters = self._sources(root_a, root_b)
            try:
                registry, verifier = build_independent_evidence_verifier(
                    adapters, claim_assessor=_assessor,
                )
                evidence = [
                    registry.observe("source-a", "report.txt"),
                    registry.observe("source-b", "report.txt"),
                ]
                tampered = copy.deepcopy(evidence)
                tampered[0]["content"]["content"] = "forged content"
                executor = EvidenceProducingExecutor([_result(tampered), _result(evidence)])
                supervised = SupervisedStepExecutor(
                    executor, max_attempts=2, evidence_verifier=verifier,
                )
                result = run_task(_task(), supervised, checkpoint_root=checkpoints)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(executor.calls, 2)
                attempts = result["results"]["verify-claim"]["supervision"]["attempts"]
                self.assertEqual(attempts[0]["verification"]["status"], "indeterminate")
                self.assertEqual(attempts[1]["verification"]["status"], "verified")
                self.assertEqual(
                    attempts[1]["verification"]["claims"][0]["semantic_assessment"]["assessor_id"],
                    "cold-test-fixture",
                )
                restored = load_task_checkpoint("evidence-e2e-001", root=checkpoints)
                self.assertEqual(restored["task"]["status"], "completed")
            finally:
                for adapter in adapters:
                    adapter.close()

    def test_authenticated_sources_without_assessor_never_complete_task(self):
        with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b, tempfile.TemporaryDirectory() as checkpoints:
            adapters = self._sources(root_a, root_b)
            try:
                registry, verifier = build_independent_evidence_verifier(adapters)
                evidence = [
                    registry.observe("source-a", "report.txt"),
                    registry.observe("source-b", "report.txt"),
                ]
                executor = EvidenceProducingExecutor([_result(evidence), _result(evidence)])
                supervised = SupervisedStepExecutor(
                    executor, max_attempts=2, evidence_verifier=verifier,
                )
                result = run_task(
                    _task("evidence-no-assessor-001"), supervised,
                    checkpoint_root=checkpoints,
                )
                self.assertEqual(result["status"], "blocked")
                attempts = result["results"]["verify-claim"]["supervision"]["attempts"]
                self.assertTrue(all(
                    item["verification"]["status"] == "indeterminate" for item in attempts
                ))
                self.assertTrue(all(
                    item["verification"]["claims"][0]["reason"] == "claim_assessor_not_configured"
                    for item in attempts
                ))
            finally:
                for adapter in adapters:
                    adapter.close()

    def test_same_administrative_group_cannot_satisfy_independence_threshold(self):
        with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b, tempfile.TemporaryDirectory() as checkpoints:
            adapters = self._sources(root_a, root_b, group_b="admin-a")
            try:
                registry, verifier = build_independent_evidence_verifier(
                    adapters, claim_assessor=_assessor,
                )
                evidence = [
                    registry.observe("source-a", "report.txt"),
                    registry.observe("source-b", "report.txt"),
                ]
                executor = EvidenceProducingExecutor([_result(evidence), _result(evidence)])
                supervised = SupervisedStepExecutor(
                    executor, max_attempts=2, evidence_verifier=verifier,
                )
                result = run_task(
                    _task("evidence-same-group-001"), supervised,
                    checkpoint_root=checkpoints,
                )
                self.assertEqual(result["status"], "blocked")
                last = result["results"]["verify-claim"]["supervision"]["attempts"][-1]
                self.assertEqual(last["verification"]["status"], "indeterminate")
                self.assertEqual(last["verification"]["claims"][0]["support_source_count"], 1)
            finally:
                for adapter in adapters:
                    adapter.close()

    def test_source_change_after_observation_is_not_authenticated(self):
        with tempfile.TemporaryDirectory() as root_a, tempfile.TemporaryDirectory() as root_b, tempfile.TemporaryDirectory() as checkpoints:
            adapters = self._sources(root_a, root_b)
            try:
                registry, verifier = build_independent_evidence_verifier(
                    adapters, claim_assessor=_assessor,
                )
                evidence = [
                    registry.observe("source-a", "report.txt"),
                    registry.observe("source-b", "report.txt"),
                ]
                Path(root_a, "report.txt").write_text("changed after observation", encoding="utf-8")
                executor = EvidenceProducingExecutor([_result(evidence), _result(evidence)])
                supervised = SupervisedStepExecutor(
                    executor, max_attempts=2, evidence_verifier=verifier,
                )
                result = run_task(
                    _task("evidence-source-changed-001"), supervised,
                    checkpoint_root=checkpoints,
                )
                self.assertEqual(result["status"], "blocked")
                attempts = result["results"]["verify-claim"]["supervision"]["attempts"]
                self.assertTrue(all(
                    item["verification"]["status"] == "indeterminate" for item in attempts
                ))
                self.assertEqual(
                    attempts[-1]["verification"]["claims"][0]["support_source_count"], 1,
                )
            finally:
                for adapter in adapters:
                    adapter.close()


if __name__ == "__main__":
    unittest.main()
