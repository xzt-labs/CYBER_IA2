import unittest

from wifi_goal_loop import (
    WIFI_READ_ONLY_TOOLS,
    build_wifi_diagnostic_goal_loop,
    start_wifi_diagnostic,
)


class FakeAgent:
    def __init__(self, agent_id):
        self.agent_id = agent_id

    def execute(self, task, step):
        raise AssertionError("No model execution expected in construction test")


class WifiGoalLoopCompositionTests(unittest.TestCase):
    def test_builds_with_distinct_roles_and_independent_verifier(self):
        loop = build_wifi_diagnostic_goal_loop(
            planning_agent=FakeAgent("wifi-planner"),
            action_agent=FakeAgent("wifi-reader"),
            investigation_agent=FakeAgent("wifi-investigator"),
            verifier=lambda state, criteria: {
                "verified": False,
                "verifier_id": "live-host-wifi-probe",
                "evidence": {"source": "host-probe"},
            },
        )
        self.assertEqual(loop.max_iterations, 4)
        self.assertEqual(loop.max_actions, 18)

    def test_rejects_shared_role_identity(self):
        shared = FakeAgent("wifi-agent")
        with self.assertRaisesRegex(ValueError, "agent_id distintos"):
            build_wifi_diagnostic_goal_loop(
                planning_agent=shared,
                action_agent=shared,
                investigation_agent=FakeAgent("wifi-investigator"),
                verifier=lambda *_: {},
            )

    def test_requires_verifier(self):
        with self.assertRaisesRegex(ValueError, "independiente"):
            build_wifi_diagnostic_goal_loop(
                planning_agent=FakeAgent("planner"),
                action_agent=FakeAgent("reader"),
                investigation_agent=FakeAgent("investigator"),
                verifier=None,
            )

    def test_start_declares_read_only_scope_and_explicit_criteria(self):
        class CaptureLoop:
            def start(self, task_id, objective, **kwargs):
                self.args = (task_id, objective, kwargs)
                return {"status": "captured"}

        loop = CaptureLoop()
        result = start_wifi_diagnostic(loop, "wifi-check-001", interface="wlan0")
        self.assertEqual(result, {"status": "captured"})
        _, _, kwargs = loop.args
        self.assertEqual(kwargs["scope"]["mode"], "read_only")
        self.assertEqual(kwargs["scope"]["interface"], "wlan0")
        self.assertEqual(kwargs["scope"]["allowed_tools"], list(WIFI_READ_ONLY_TOOLS))
        self.assertIn("required_observations", kwargs["success_criteria"])
        self.assertTrue(any("no cambiar configuración" in item for item in kwargs["constraints"]))


if __name__ == "__main__":
    unittest.main()
