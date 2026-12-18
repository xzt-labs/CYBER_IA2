import unittest

from agent_router import AgentRoutingError, RoleBasedStepExecutor


class FakeExecutor:
    provider = "test-provider"
    model = "test-model"

    def __init__(self, status="completed"):
        self.status = status
        self.calls = []

    def execute(self, task, step):
        self.calls.append(step["id"])
        return {"status": self.status, "output": step["id"], "evidence_refs": []}


class RoleBasedStepExecutorTests(unittest.TestCase):
    def test_dispatches_only_to_matching_role(self):
        planner = FakeExecutor()
        coder = FakeExecutor()
        router = RoleBasedStepExecutor({"planner": planner, "coder": coder})
        result = router.execute({}, {"id": "s1", "agent_role": "coder"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["agent_role"], "coder")
        self.assertEqual(coder.calls, ["s1"])
        self.assertEqual(planner.calls, [])

    def test_unknown_role_fails_closed_without_fallback(self):
        default = FakeExecutor()
        router = RoleBasedStepExecutor({"default": default})
        result = router.execute({}, {"id": "s1", "agent_role": "unknown"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unconfigured_agent_role")
        self.assertEqual(default.calls, [])

    def test_missing_role_requires_explicit_default(self):
        router = RoleBasedStepExecutor({"worker": FakeExecutor()})
        result = router.execute({}, {"id": "s1"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unconfigured_agent_role")

    def test_explicit_default_role_supports_legacy_steps(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor({"worker": worker}, default_role="worker")
        result = router.execute({}, {"id": "s1"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(worker.calls, ["s1"])

    def test_rejects_invalid_executor_mapping(self):
        with self.assertRaises(AgentRoutingError):
            RoleBasedStepExecutor({})
        with self.assertRaises(AgentRoutingError):
            RoleBasedStepExecutor({"worker": object()})


if __name__ == "__main__":
    unittest.main()
