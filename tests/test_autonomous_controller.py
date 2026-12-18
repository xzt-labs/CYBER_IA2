import tempfile
import unittest
from pathlib import Path

from autonomous_controller import AutonomousControllerError, AutonomousTaskController


class FakePlanner:
    def __init__(self, plans):
        self.plans = list(plans)
        self.contexts = []

    def create_plan(self, objective, *, context=None):
        self.contexts.append(context)
        if len(self.plans) == 1:
            return self.plans[0]
        return self.plans.pop(0)

    def to_task_steps(self, plan):
        return plan["steps"]


class FakeVerifier:
    min_independent_sources = 2

    def __init__(self, statuses=None):
        self.statuses = list(statuses or ["verified"])

    def verify(self, result):
        status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        return {"status": status, "verifier_id": "fake-independent-v1"}


class FakeExecutor:
    provider = "cold-test"
    model = "deterministic"

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, task, step):
        self.calls.append((task["task_id"], step["id"]))
        result = self.results.pop(0)
        return result


def step(identifier="step-1"):
    return {
        "id": identifier,
        "objective": "Perform one bounded operation",
        "acceptance": {"checks": [{"path": "output", "operator": "non_empty"}]},
        "verification": {"required": True, "min_independent_sources": 2},
        "budget": {"max_attempts": 1},
        "allowed_tools": [],
    }


def plan(identifier="step-1"):
    return {"plan_id": "cold-plan", "steps": [step(identifier)]}


class AutonomousTaskControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def controller(self, planner, executor, verifier=None, investigator=None, **limits):
        return AutonomousTaskController(
            planner=planner, executor=executor,
            evidence_verifier=verifier or FakeVerifier(),
            investigator=investigator or (lambda data: {"findings": ["root cause isolated"]}),
            checkpoint_root=self.root, **limits,
        )

    def test_completes_only_after_acceptance_and_independent_verification(self):
        planner = FakePlanner([plan()])
        executor = FakeExecutor([{"status": "completed", "output": "done"}])
        result = self.controller(planner, executor).run("cold-run-1", "Complete a verified task")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["stop_reason"], "all_steps_independently_verified")
        self.assertEqual(result["action_count"], 1)

    def test_failed_task_is_investigated_and_replanned(self):
        planner = FakePlanner([plan("first"), plan("second")])
        executor = FakeExecutor([
            {"status": "failed", "error": "controlled failure"},
            {"status": "completed", "output": "recovered"},
        ])
        investigations = []
        def investigate(data):
            investigations.append(data)
            return {"findings": ["the first approach was invalid"]}
        result = self.controller(
            planner, executor, investigator=investigate, max_iterations=2,
        ).run("cold-run-2", "Recover from a failed approach")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["iteration"], 2)
        self.assertEqual(len(investigations), 1)
        self.assertIn("latest_investigation", planner.contexts[1])

    def test_indeterminate_verification_blocks_without_bypassing_gate(self):
        planner = FakePlanner([plan()])
        executor = FakeExecutor([{"status": "completed", "output": "claimed done"}])
        result = self.controller(
            planner, executor, verifier=FakeVerifier(["indeterminate"]),
        ).run("cold-run-3", "Do not trust unsupported completion")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stop_reason"], "execution_blocked")

    def test_repeated_plan_stops_loop(self):
        planner = FakePlanner([plan(), plan()])
        executor = FakeExecutor([
            {"status": "failed", "error": "controlled failure"},
        ])
        result = self.controller(planner, executor, max_iterations=3).run(
            "cold-run-4", "Stop repeated planning",
        )
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["stop_reason"], "repeated_identical_plan")

    def test_action_budget_stops_before_unbounded_execution(self):
        planner = FakePlanner([{"plan_id": "two", "steps": [step("one"), step("two")]}])
        executor = FakeExecutor([
            {"status": "completed", "output": "first"},
            {"status": "completed", "output": "second"},
        ])
        result = self.controller(
            planner, executor, max_actions=1,
        ).run("cold-run-5", "Respect the action budget")
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["stop_reason"], "action_limit")
        self.assertEqual(executor.calls, [("cold-run-5.i1", "one")])


    def test_global_action_budget_counts_supervisor_retries(self):
        planner = FakePlanner([plan()])
        executor = FakeExecutor([
            {"status": "failed", "error": "first attempt failed"},
            {"status": "completed", "output": "must not run"},
        ])
        result = self.controller(
            planner, executor, max_actions=1, max_attempts=2,
        ).run("cold-run-budget", "Count failed attempts")
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["stop_reason"], "action_limit")
        self.assertEqual(result["action_count"], 1)
        self.assertEqual(len(executor.calls), 1)

    def test_rejects_missing_or_weak_verifier(self):
        planner = FakePlanner([plan()])
        executor = FakeExecutor([])
        with self.assertRaises(AutonomousControllerError):
            AutonomousTaskController(
                planner=planner, executor=executor, evidence_verifier=None,
                investigator=lambda data: {"findings": ["x"]},
            )
        class WeakVerifier:
            min_independent_sources = 1
            def verify(self, result):
                return {"status": "verified"}
        with self.assertRaisesRegex(AutonomousControllerError, "two independent"):
            AutonomousTaskController(
                planner=planner, executor=executor, evidence_verifier=WeakVerifier(),
                investigator=lambda data: {"findings": ["x"]},
            )

    def test_invalid_investigation_blocks(self):
        planner = FakePlanner([plan(), plan("retry")])
        executor = FakeExecutor([{"status": "failed", "error": "failure"}])
        result = self.controller(
            planner, executor, investigator=lambda data: {"findings": []},
            max_iterations=2,
        ).run("cold-run-6", "Require useful investigation")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stop_reason"], "investigation_produced_no_findings")


    def test_resumes_from_durable_iteration_boundary_without_repeating_prior_execution(self):
        class InterruptSecondPlan(FakePlanner):
            def __init__(self, plans):
                super().__init__(plans)
                self.interrupted = False
            def create_plan(self, objective, *, context=None):
                if len(self.contexts) == 1 and not self.interrupted:
                    self.interrupted = True
                    raise RuntimeError("simulated process interruption during planning")
                return super().create_plan(objective, context=context)

        first = plan("first")
        second = plan("second")
        planner = InterruptSecondPlan([first, second])
        executor = FakeExecutor([
            {"status": "failed", "error": "controlled failure"},
            {"status": "completed", "output": "recovered"},
        ])
        controller = self.controller(planner, executor, max_iterations=2)
        with self.assertRaisesRegex(RuntimeError, "simulated process interruption"):
            controller.run("cold-resume-1", "Resume after a completed failed iteration")

        resumed = self.controller(FakePlanner([second]), executor, max_iterations=2).resume(
            "cold-resume-1"
        )
        self.assertEqual(resumed["status"], "succeeded")
        self.assertEqual(resumed["iteration"], 2)
        self.assertEqual(resumed["action_count"], 2)
        self.assertEqual(executor.calls, [
            ("cold-resume-1.i1", "first"),
            ("cold-resume-1.i2", "second"),
        ])
        self.assertEqual(len(resumed["investigations"]), 1)

    def test_refuses_automatic_resume_from_inflight_execution_checkpoint(self):
        from autonomous_controller_checkpoint import save_controller_checkpoint

        state = {
            "schema": "cyber-ia2-autonomous-controller-v1",
            "task_id": "cold-resume-inflight",
            "objective": "Do not replay uncertain work",
            "status": "running",
            "phase": "executing",
            "iteration": 1,
            "action_count": 1,
            "executor_attempt_count": 1,
            "action_count_unit": "executor_invocations",
            "planner_call_count": 1,
            "investigation_call_count": 0,
            "task_ids": ["cold-resume-inflight.i1"],
            "iterations": [],
            "investigations": [],
            "seen_plan_fingerprints": [],
            "stop_reason": None,
            "base_context": {},
            "previous_context": {},
            "scope": None,
            "constraints": None,
            "config": {
                "max_iterations": 3, "max_actions": 24,
                "max_wall_seconds": 1800.0, "max_attempts": 2,
                "max_planner_calls": 10, "max_investigation_calls": 8,
            },
            "elapsed_wall_seconds": 0.0,
            "active_task_id": "cold-resume-inflight.i1",
        }
        save_controller_checkpoint("cold-resume-inflight", state, root=self.root)
        with self.assertRaisesRegex(AutonomousControllerError, "reconcile"):
            self.controller(FakePlanner([plan()]), FakeExecutor([])).resume(
                "cold-resume-inflight"
            )



    def test_resumes_after_durable_supervisor_attempt_without_replaying_it(self):
        from unittest.mock import patch
        import autonomous_controller as controller_module
        class SimulatedCrash(BaseException):
            pass
        class CrashSupervisor:
            def __init__(self, executor, **kwargs):
                self.executor = executor
            def execute(self, task, step):
                raise AssertionError("callback path must be used")
            def execute_with_attempt_callbacks(self, task, step, *, on_attempt_started, on_attempt_finished):
                on_attempt_started(1, [])
                raw = {"status": "completed", "output": "first attempt did not pass"}
                record = {
                    "attempt": 1, "executor_status": "completed",
                    "comparison": {"status": "failed", "checks": [
                        {"path": "output", "passed": False}
                    ]},
                    "result": raw, "terminal_success": False,
                }
                on_attempt_finished(record, [record], {"reason": "acceptance_checks_failed"}, "in_progress")
                raise SimulatedCrash()

        retry_plan = plan()
        retry_plan["steps"][0]["budget"]["max_attempts"] = 2
        first = FakeExecutor([])
        controller = self.controller(FakePlanner([retry_plan]), first, max_attempts=2)
        with patch.object(controller_module, "SupervisedStepExecutor", CrashSupervisor):
            with self.assertRaises(SimulatedCrash):
                controller.run("controller-attempt-resume", "Resume from a durable attempt boundary")
        second = FakeExecutor([{"status": "completed", "output": "recovered result"}])
        resumed = self.controller(FakePlanner([plan()]), second, max_attempts=2).resume(
            "controller-attempt-resume"
        )
        self.assertEqual(resumed["status"], "succeeded")
        self.assertEqual(resumed["action_count"], 2)
        self.assertEqual(second.calls, [("controller-attempt-resume.i1", "step-1")])


if __name__ == "__main__":
    unittest.main()
