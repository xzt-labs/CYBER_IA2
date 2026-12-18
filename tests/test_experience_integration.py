import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger
from experience_history import build_report
from experience_integration import record_iteration_experience


class ExperienceIntegrationTests(unittest.TestCase):
    def test_records_only_verified_acceptance_as_validated_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ExecutionLedger(Path(tmp) / "experience.sqlite3")
            task = {"task_id": "integration-task", "objective": "Verify one fact"}
            steps = [{
                "id": "step-1", "agent_role": "researcher",
                "objective": "Find independent evidence", "skill_ids": [],
            }]
            result = {
                "status": "completed",
                "results": {
                    "step-1": {
                        "status": "completed", "model": "research-model",
                        "evidence_refs": [{"tool": "sources.lookup"}],
                        "supervision": {
                            "status": "passed",
                            "acceptance": {"status": "passed", "checks": [{"passed": True}]},
                            "verification": {
                                "status": "verified", "verifier_id": "fixture-independent-verifier",
                                "report_sha256": "b" * 64,
                            },
                            "attempts": [{"executor_status": "completed"}],
                        },
                    },
                },
            }
            self.assertEqual(record_iteration_experience(
                ledger=ledger, task=task, steps=steps, result=result, iteration=1,
            ), 1)
            report = build_report("cyber_ia2.experience.autonomous", ledger=ledger)
            summary = report["summary_by_task_type"]["researcher"]
            self.assertEqual(summary["attempts"], 1)
            self.assertEqual(summary["validated_successes"], 1)
            self.assertEqual(summary["tools"], ["sources.lookup"])

    def test_unverified_completion_is_not_recorded_as_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ExecutionLedger(Path(tmp) / "experience.sqlite3")
            task = {"task_id": "integration-task-2", "objective": "Do not trust a claim"}
            steps = [{"id": "step-1", "agent_role": "researcher", "objective": "Check"}]
            result = {
                "status": "completed",
                "results": {
                    "step-1": {
                        "status": "completed",
                        "supervision": {
                            "status": "blocked",
                            "acceptance": {"status": "passed", "checks": [{"passed": True}]},
                            "verification": {"status": "indeterminate"},
                            "attempts": [{"executor_status": "completed"}],
                        },
                    },
                },
            }
            record_iteration_experience(
                ledger=ledger, task=task, steps=steps, result=result, iteration=1,
            )
            report = build_report("cyber_ia2.experience.autonomous", ledger=ledger)
            summary = report["summary_by_task_type"]["researcher"]
            self.assertEqual(summary["completed"], 0)
            self.assertEqual(summary["failed"], 1)
            self.assertEqual(summary["validated_successes"], 0)


if __name__ == "__main__":
    unittest.main()
