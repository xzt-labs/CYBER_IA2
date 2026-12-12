import json
import tempfile
import unittest
from pathlib import Path

from goal_loop_runtime import build_agent_goal_loop


class FakeAgent:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def execute(self, task, step):
        self.calls.append((task, step))
        output = self.outputs.pop(0)
        return {"status": "completed", "output": output, "evidence_refs": []}


class GoalLoopRuntimeTests(unittest.TestCase):
    def test_role_agents_plan_execute_investigate_and_report_verified_success(self):
        with tempfile.TemporaryDirectory() as temp:
            planner = FakeAgent([
                json.dumps({"plan": [{"id": "inspect", "description": "Inspect service"}]})
            ])
            action = FakeAgent([
                "Inspection failed; service still unavailable.",
                "Service repaired; health endpoint responds.",
            ])
            investigator = FakeAgent([
                json.dumps({
                    "findings": [{"type": "failure", "detail": "Service process was stopped."}],
                    "plan": [{"id": "repair", "description": "Start authorized service"}],
                })
            ])
            reporter = FakeAgent(["# Final report\n\nVerified by independent health probe."])
            checks = {"count": 0}

            def verifier(state, criteria):
                checks["count"] += 1
                return {
                    "verified": checks["count"] == 2,
                    "verifier_id": "independent-health-probe-v1",
                    "evidence": {"source": "independent-health-probe",
                                 "healthy": checks["count"] == 2},
                }

            loop = build_agent_goal_loop(
                planning_agent=planner, action_agent=action,
                investigation_agent=investigator, verifier=verifier,
                reporting_agent=reporter, checkpoint_root=Path(temp) / "checkpoints",
            )
            result = loop.start(
                "goal-runtime-001", "Restore the local service",
                success_criteria={"health_endpoint": "HTTP 200"},
                constraints=["Only authorized service operations"],
            )
            self.assertEqual(result["status"], "succeeded", result)
            self.assertEqual(result["iteration"], 2)
            self.assertIn("Verified by independent health probe", result["final_report"])
            self.assertEqual(len(planner.calls), 1)
            self.assertEqual(len(action.calls), 2)
            self.assertEqual(len(investigator.calls), 1)
            self.assertEqual(len(reporter.calls), 1)

    def test_requires_independent_verifier(self):
        with self.assertRaisesRegex(Exception, "verificador independiente"):
            build_agent_goal_loop(
                planning_agent=FakeAgent([]), action_agent=FakeAgent([]),
                investigation_agent=FakeAgent([]), verifier=None,
            )


if __name__ == "__main__":
    unittest.main()
