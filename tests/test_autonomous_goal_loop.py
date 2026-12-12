import tempfile
import unittest
from pathlib import Path

from autonomous_goal_loop import AutonomousGoalLoop, GoalLoopError
from execution_ledger import ExecutionLedger


class AutonomousGoalLoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ledger = ExecutionLedger(self.root / "ledger.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_failed_verification_investigates_adapts_and_retries_until_verified(self):
        calls = {"plans": 0, "actions": [], "verifications": 0, "investigations": 0}

        def planner(state, investigation):
            calls["plans"] += 1
            return {
                "plan": [{"id": "inspect", "description": "Inspect the target"}],
                "success_criteria": {"target_state": "healthy"},
            }

        def executor(state, step):
            calls["actions"].append((state["iteration"], step["id"]))
            return {"status": "completed", "output": "Inspection performed"}

        def verifier(state, criteria):
            calls["verifications"] += 1
            if calls["verifications"] == 1:
                return {"verified": False, "reason": "Health check still failing",
                        "evidence": {"health_check": "failed"}}
            return {"verified": True, "evidence": {"health_check": "passed", "source": "independent-probe"}}

        def investigator(state, failed_iteration):
            calls["investigations"] += 1
            self.assertFalse(failed_iteration["verification"]["verified"])
            return {
                "findings": ["The first approach did not resolve the failing health check."],
                "plan": [{"id": "repair", "description": "Apply an authorized corrective action"}],
            }

        loop = AutonomousGoalLoop(
            planner=planner, executor=executor, verifier=verifier,
            investigator=investigator, ledger=self.ledger,
            checkpoint_root=self.root / "checkpoints",
            max_iterations=3, max_actions=5,
        )
        result = loop.start(
            "goal-loop-retry-001", "Restore the test service",
            success_criteria={"target_state": "healthy"},
            constraints=["Only authorized changes"],
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["iteration"], 2)
        self.assertEqual(result["action_count"], 2)
        self.assertEqual(calls["actions"], [(1, "inspect"), (2, "repair")])
        self.assertEqual(calls["investigations"], 1)
        self.assertTrue(result["final_report"]["verified"])
        self.assertTrue(self.ledger.verify()["valid"])

    def test_model_claim_without_independent_verification_evidence_never_succeeds(self):
        loop = AutonomousGoalLoop(
            planner=lambda state, investigation: {"plan": [{"id": "do"}]},
            executor=lambda state, step: {"status": "completed", "output": "I succeeded"},
            verifier=lambda state, criteria: {"verified": True, "evidence": None},
            investigator=lambda state, failed: {"findings": ["not used"], "plan": [{"id": "retry"}]},
            checkpoint_root=self.root / "checkpoints",
        )
        result = loop.start("goal-loop-no-proof", "Prove the target state", success_criteria=["target is true"])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["stop_reason"], "verifier_did_not_supply_evidence")
        self.assertIsNone(result["final_report"])

    def test_repeated_plan_is_stopped_to_prevent_infinite_loop(self):
        calls = {"verify": 0}

        def verifier(state, criteria):
            calls["verify"] += 1
            return {"verified": False, "evidence": {"check": calls["verify"]}}

        loop = AutonomousGoalLoop(
            planner=lambda state, investigation: {"plan": [{"id": "same"}]},
            executor=lambda state, step: {"status": "completed"},
            verifier=verifier,
            investigator=lambda state, failed: {
                "findings": ["No new approach found."],
                "plan": [{"id": "same"}],
            },
            checkpoint_root=self.root / "checkpoints",
            max_iterations=5,
        )
        result = loop.start("goal-loop-repeat", "Reach a state", success_criteria={"done": True})
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["stop_reason"], "investigation_repeated_identical_plan")
        self.assertEqual(calls["verify"], 1)

    def test_action_limit_stops_before_unbounded_execution(self):
        calls = []
        loop = AutonomousGoalLoop(
            planner=lambda state, investigation: {
                "plan": [{"id": "one"}, {"id": "two"}]
            },
            executor=lambda state, step: calls.append(step["id"]) or {"status": "completed"},
            verifier=lambda state, criteria: {"verified": False, "evidence": {"probe": False}},
            investigator=lambda state, failed: {
                "findings": ["Need another attempt."],
                "plan": [{"id": "three"}],
            },
            checkpoint_root=self.root / "checkpoints",
            max_iterations=3, max_actions=1,
        )
        result = loop.start("goal-loop-budget", "Complete bounded work", success_criteria={"done": True})
        self.assertEqual(result["status"], "exhausted")
        self.assertEqual(result["stop_reason"], "action_limit")
        self.assertEqual(calls, ["one"])

    def test_requires_explicit_success_criteria(self):
        loop = AutonomousGoalLoop(
            planner=lambda *_: {}, executor=lambda *_: {},
            verifier=lambda *_: {}, investigator=lambda *_: {},
        )
        with self.assertRaises(GoalLoopError):
            loop.start("goal-loop-no-criteria", "Do something", success_criteria={})


if __name__ == "__main__":
    unittest.main()
