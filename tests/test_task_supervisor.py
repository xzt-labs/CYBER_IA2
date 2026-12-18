import tempfile
import unittest
from pathlib import Path

from result_comparator import ResultComparisonError, compare_result
from task_contract import create_task
from task_supervisor import SupervisedStepExecutor, TaskSupervisorError
from task_orchestrator import run_task


class FakeExecutor:
    provider = "fake"
    model = "deterministic"

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, task, step):
        self.calls.append({
            "attempt": step.get("supervision_attempt", 1),
            "feedback": step.get("retry_feedback"),
        })
        return self.results.pop(0)


class ResultComparatorTests(unittest.TestCase):
    def test_exact_comparison_and_numeric_bounds(self):
        actual = {"exit_code": 0, "tests": {"passed": 12}, "output": "READY"}
        acceptance = {"checks": [
            {"path": "exit_code", "operator": "equals", "value": 0},
            {"path": "tests.passed", "operator": "min", "value": 10},
            {"path": "output", "operator": "contains", "value": "READY"},
        ]}
        self.assertEqual(compare_result(actual, acceptance)["status"], "passed")

    def test_missing_path_fails_and_reports_exact_check(self):
        result = compare_result({"status": "completed"}, {
            "checks": [{"path": "exit_code", "operator": "equals", "value": 0}]
        })
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["checks"][0]["passed"])

    def test_exists_and_non_empty_checks(self):
        result = compare_result({"artifact": "report.txt"}, {"checks": [
            {"path": "artifact", "operator": "exists", "value": True},
            {"path": "artifact", "operator": "non_empty"},
        ]})
        self.assertEqual(result["status"], "passed")

    def test_absent_acceptance_is_indeterminate_not_pass(self):
        self.assertEqual(compare_result({}, None)["status"], "indeterminate")

    def test_invalid_acceptance_fails_closed(self):
        with self.assertRaises(ResultComparisonError):
            compare_result({"exit_code": 0}, {"checks": []})
        with self.assertRaises(ResultComparisonError):
            compare_result({"exit_code": 0}, {
                "checks": [{"path": "exit_code", "operator": "eval", "value": "0"}]
            })


class TaskSupervisorTests(unittest.TestCase):
    def task(self):
        return create_task(
            "supervisor-task-001", "Produce a successful deterministic result",
            plan=[{
                "id": "build",
                "acceptance": {"checks": [
                    {"path": "exit_code", "operator": "equals", "value": 0},
                    {"path": "artifact", "operator": "non_empty"},
                ]},
            }],
        )

    def test_retries_failed_acceptance_and_passes_only_after_match(self):
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 2, "artifact": "partial"},
            {"status": "completed", "exit_code": 0, "artifact": "build.bin"},
        ])
        supervised = SupervisedStepExecutor(executor, max_attempts=3)
        result = supervised.execute(self.task(), self.task()["plan"][0])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["supervision"]["status"], "passed")
        self.assertEqual(len(result["supervision"]["attempts"]), 2)
        self.assertIsNotNone(executor.calls[1]["feedback"])
        self.assertEqual(executor.calls[1]["attempt"], 2)

    def test_attempt_budget_exhaustion_blocks_instead_of_false_success(self):
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 1, "artifact": "bad"},
            {"status": "completed", "exit_code": 1, "artifact": "bad"},
        ])
        result = SupervisedStepExecutor(executor, max_attempts=2).execute(
            self.task(), self.task()["plan"][0]
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["supervision"]["status"], "exhausted")
        self.assertEqual(len(result["supervision"]["attempts"]), 2)

    def test_blocked_executor_is_not_retried(self):
        executor = FakeExecutor([{"status": "blocked", "reason": "approval_required"}])
        result = SupervisedStepExecutor(executor, max_attempts=4).execute(
            self.task(), self.task()["plan"][0]
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(executor.calls), 1)

    def test_invalid_acceptance_is_rejected_before_execution(self):
        executor = FakeExecutor([])
        with self.assertRaises(TaskSupervisorError):
            SupervisedStepExecutor(executor).execute(
                self.task(), {"id": "bad", "acceptance": {"checks": []}}
            )
        self.assertEqual(executor.calls, [])

    def test_missing_acceptance_blocks_by_default(self):
        executor = FakeExecutor([])
        result = SupervisedStepExecutor(executor).execute(
            self.task(), {"id": "unverified"}
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["supervision"]["status"], "indeterminate")
        self.assertEqual(executor.calls, [])

    def test_legacy_step_requires_explicit_compatibility_mode(self):
        executor = FakeExecutor([{"status": "completed", "output": "legacy"}])
        result = SupervisedStepExecutor(
            executor, require_acceptance=False
        ).execute(self.task(), {"id": "legacy"})
        self.assertEqual(result["output"], "legacy")
        self.assertEqual(len(executor.calls), 1)

    def test_orchestrator_persists_supervision_and_only_completes_after_pass(self):
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 1, "artifact": "bad"},
            {"status": "completed", "exit_code": 0, "artifact": "good.bin"},
        ])
        with tempfile.TemporaryDirectory() as directory:
            result = run_task(
                self.task(), SupervisedStepExecutor(executor),
                checkpoint_root=Path(directory) / "checkpoints",
            )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["results"]["build"]["supervision"]["status"], "passed")
        self.assertEqual(result["completed_steps"], ["build"])


    def test_per_step_retry_budget_can_be_lower_than_supervisor_cap(self):
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 1, "artifact": "bad"},
            {"status": "completed", "exit_code": 0, "artifact": "good"},
        ])
        step = dict(self.task()["plan"][0])
        step["budget"] = {"max_attempts": 1}
        result = SupervisedStepExecutor(executor, max_attempts=3).execute(self.task(), step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "supervisor_attempt_budget_exhausted")
        self.assertEqual(len(executor.calls), 1)
        self.assertEqual(result["supervision"]["max_attempts"], 1)


    def test_verification_required_blocks_without_independent_verifier(self):
        executor = FakeExecutor([{"status": "completed", "exit_code": 0, "artifact": "good"}])
        step = dict(self.task()["plan"][0], verification={
            "required": True, "min_independent_sources": 2
        })
        result = SupervisedStepExecutor(executor).execute(self.task(), step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "independent_verifier_not_configured")

    def test_verification_required_passes_only_with_verified_report(self):
        class Verifier:
            min_independent_sources = 2
            def verify(self, result):
                return {"status": "verified", "verifier_id": "test-verifier"}
        executor = FakeExecutor([{"status": "completed", "exit_code": 0, "artifact": "good"}])
        step = dict(self.task()["plan"][0], verification={
            "required": True, "min_independent_sources": 2
        })
        result = SupervisedStepExecutor(
            executor, evidence_verifier=Verifier()
        ).execute(self.task(), step)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["verification"]["status"], "verified")
        self.assertEqual(result["supervision"]["verification"]["status"], "verified")

    def test_verification_indeterminate_never_completes(self):
        class Verifier:
            min_independent_sources = 2
            def verify(self, result):
                return {"status": "indeterminate"}
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 0, "artifact": "good"},
            {"status": "completed", "exit_code": 0, "artifact": "good"},
        ])
        step = dict(self.task()["plan"][0], verification={
            "required": True, "min_independent_sources": 2
        })
        result = SupervisedStepExecutor(
            executor, max_attempts=2, evidence_verifier=Verifier()
        ).execute(self.task(), step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "supervisor_attempt_budget_exhausted")
        self.assertEqual(result["supervision"]["attempts"][-1]["verification"]["status"],
                         "indeterminate")

    def test_verifier_below_step_source_threshold_is_blocked(self):
        class WeakVerifier:
            min_independent_sources = 1
            def verify(self, result):
                return {"status": "verified"}
        executor = FakeExecutor([{"status": "completed", "exit_code": 0, "artifact": "good"}])
        step = dict(self.task()["plan"][0], verification={
            "required": True, "min_independent_sources": 2
        })
        result = SupervisedStepExecutor(
            executor, evidence_verifier=WeakVerifier()
        ).execute(self.task(), step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "independent_verifier_policy_too_weak")


    def test_attempt_callbacks_publish_started_and_finished_boundaries(self):
        executor = FakeExecutor([
            {"status": "completed", "exit_code": 1, "artifact": "partial"},
            {"status": "completed", "exit_code": 0, "artifact": "good.bin"},
        ])
        events = []
        result = SupervisedStepExecutor(executor, max_attempts=2).execute_with_attempt_callbacks(
            self.task(), self.task()["plan"][0],
            on_attempt_started=lambda number, history: events.append(("started", number, len(history))),
            on_attempt_finished=lambda record, history, feedback, status:
                events.append(("finished", record["attempt"], len(history), status)),
        )
        self.assertEqual(result["supervision"]["status"], "passed")
        self.assertEqual(events, [
            ("started", 1, 0), ("finished", 1, 1, "in_progress"),
            ("started", 2, 1), ("finished", 2, 2, "passed"),
        ])


if __name__ == "__main__":
    unittest.main()
