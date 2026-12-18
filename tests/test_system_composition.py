import unittest

from system_composition import build_autonomous_controller
from model_gateway import ModelResponse


class FakeGateway:
    provider = "cold-test"
    model = "planner"

    def generate(self, messages, *, tools=None, options=None):
        return ModelResponse(content="{}", provider=self.provider, model=self.model)


class FakeExecutor:
    provider = "cold-test"
    model = "worker"

    def execute(self, task, step):
        return {"status": "completed", "output": "ok"}


class FakeVerifier:
    min_independent_sources = 2

    def verify(self, result):
        return {"status": "verified"}


class SystemCompositionTests(unittest.TestCase):
    def test_composes_planner_role_dispatch_and_verifier(self):
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": FakeExecutor()},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["cold fixture"]},
            available_tools=(),
            controller_options={"max_actions": 2},
        )
        self.assertTrue(callable(controller.planner.create_plan))
        self.assertTrue(callable(controller.executor.execute))
        self.assertIs(controller.evidence_verifier.__class__, FakeVerifier)

    def test_composition_does_not_fallback_for_unconfigured_role(self):
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": FakeExecutor()},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["cold fixture"]},
            available_tools=(),
        )
        result = controller.executor.execute(
            {"objective": "fixture"}, {"id": "step", "agent_role": "missing-role"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unconfigured_agent_role")


if __name__ == "__main__":
    unittest.main()
