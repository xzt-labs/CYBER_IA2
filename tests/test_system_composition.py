import json
import tempfile
import unittest

from system_composition import build_autonomous_controller
from model_gateway import ModelResponse
from capability_contract import AgentCapabilityManifest


class FakeGateway:
    provider = "cold-test"
    model = "planner"

    def generate(self, messages, *, tools=None, options=None):
        return ModelResponse(content="{}", provider=self.provider, model=self.model)


class FakeExecutor:
    provider = "cold-test"
    model = "worker"

    def __init__(self):
        self.calls = 0

    def execute(self, task, step):
        self.calls += 1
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

    def test_composition_passes_enabled_capabilities_to_role_dispatcher(self):
        executor = FakeExecutor()
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": executor},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["fixture"]},
            capabilities_by_role={"executor": ["task.execute", "workspace.read"]},
        )
        result = controller.executor.execute(
            {"objective": "fixture"},
            {
                "id": "step",
                "agent_role": "executor",
                "required_capabilities": ["task.execute", "workspace.read"],
            },
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(executor.calls, 1)

    def test_composition_blocks_missing_capability_before_executor_call(self):
        executor = FakeExecutor()
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": executor},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["fixture"]},
            capabilities_by_role={"executor": ["workspace.read"]},
        )
        result = controller.executor.execute(
            {"objective": "fixture"},
            {"id": "step", "agent_role": "executor",
             "required_capabilities": ["task.execute"]},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "missing_agent_capabilities")
        self.assertEqual(result["missing_capabilities"], ["task.execute"])
        self.assertEqual(executor.calls, 0)

    def test_composition_fails_closed_when_role_capability_profile_is_unknown(self):
        executor = FakeExecutor()
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": executor},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["fixture"]},
        )
        result = controller.executor.execute(
            {"objective": "fixture"},
            {"id": "step", "agent_role": "executor",
             "required_capabilities": ["task.execute"]},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unknown_agent_capabilities")
        self.assertEqual(executor.calls, 0)

    def test_composition_passes_manifest_to_router_and_checks_model_identity(self):
        executor = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="executor-agent",
            provider=executor.provider,
            model=executor.model,
            functional_capabilities=("task.execute",),
        )
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"executor": executor},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["fixture"]},
            capability_manifests_by_role={"executor": manifest},
        )
        result = controller.executor.execute(
            {"objective": "fixture"},
            {"id": "step", "agent_role": "executor",
             "capability_requirements": ["agent.task.execute"]},
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(executor.calls, 1)

    def test_composition_rejects_manifest_tools_outside_runtime_allowlist(self):
        executor = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="executor-agent",
            provider=executor.provider,
            model=executor.model,
            enabled_tools=("workspace.shell",),
        )
        with self.assertRaisesRegex(ValueError, "outside its runtime allowlist"):
            build_autonomous_controller(
                planner_gateway=FakeGateway(),
                executors_by_role={"executor": executor},
                evidence_verifier=FakeVerifier(),
                investigator=lambda data: {"findings": ["fixture"]},
                available_tools=("workspace.read",),
                capability_manifests_by_role={"executor": manifest},
            )

    def test_composition_rejects_manifest_for_unknown_role(self):
        manifest = AgentCapabilityManifest(
            agent_id="executor-agent", provider="cold-test", model="worker",
        )
        with self.assertRaisesRegex(ValueError, "configured executor roles"):
            build_autonomous_controller(
                planner_gateway=FakeGateway(),
                executors_by_role={"executor": FakeExecutor()},
                evidence_verifier=FakeVerifier(),
                investigator=lambda data: {"findings": ["fixture"]},
                capability_manifests_by_role={"unknown": manifest},
            )

    def test_composition_rejects_capability_profile_for_unknown_role(self):
        with self.assertRaisesRegex(ValueError, "configured executor roles"):
            build_autonomous_controller(
                planner_gateway=FakeGateway(),
                executors_by_role={"executor": FakeExecutor()},
                evidence_verifier=FakeVerifier(),
                investigator=lambda data: {"findings": ["fixture"]},
                capabilities_by_role={"unknown": ["task.execute"]},
            )

    def test_composed_system_runs_required_capability_end_to_end(self):
        plan = {
            "schema": "cyber-ia2-plan-v1",
            "schema_version": 1,
            "plan_id": "composition-e2e-001",
            "objective": "Complete one deterministic operation",
            "assumptions": [],
            "knowledge_assessment": {"available_skills": ["IMPLEMENTATION"], "gaps": []},
            "research": {"required": False, "questions": []},
            "subtasks": [{
                "id": "execute",
                "objective": "Perform one deterministic operation",
                "description": "Return a deterministic result for the integration fixture.",
                "depends_on": [],
                "skill_ids": ["IMPLEMENTATION"],
                "agent_role": "executor",
                "required_capabilities": ["task.execute"],
                "capability_requirements": ["agent.task.execute"],
                "allowed_tools": ["workspace.read_text"],
                "expected_evidence": ["deterministic executor output"],
                "acceptance": {"checks": [
                    {"path": "status", "operator": "equals", "value": "completed"},
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {
                    "max_attempts": 1, "max_model_turns": 1,
                    "max_tool_calls": 0, "time_limit_seconds": 30,
                },
                "stop_conditions": ["Executor returns a non-completed result."],
            }],
        }

        class PlanningGateway:
            provider = "cold-test"
            model = "planner"
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(content=json.dumps(plan), provider=self.provider, model=self.model)

        executor = FakeExecutor()
        with tempfile.TemporaryDirectory() as checkpoint_root:
            controller = build_autonomous_controller(
                planner_gateway=PlanningGateway(),
                executors_by_role={"executor": executor},
                evidence_verifier=FakeVerifier(),
                investigator=lambda data: {"findings": ["not needed in successful path"]},
                available_tools={"workspace.read_text"},
                capabilities_by_role={"executor": ["task.execute"]},
                capability_manifests_by_role={
                    "executor": AgentCapabilityManifest(
                        agent_id="executor-agent",
                        provider="cold-test",
                        model="worker",
                        functional_capabilities=("task.execute",),
                    )
                },
                controller_options={
                    "max_actions": 2,
                    "checkpoint_root": checkpoint_root,
                },
            )
            result = controller.run("composition-e2e-001", plan["objective"])
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["stop_reason"], "all_steps_independently_verified")
        self.assertEqual(executor.calls, 1)
        self.assertEqual(result["executor_attempt_count"], 1)

    def test_auto_derives_global_allowlist_from_specialist_runtime_registry(self):
        from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="workspace.read_text", description="Read approved workspace text.",
            input_schema={"type": "object"}, handler=lambda args: {"text": "ok"},
            allowed_agents=frozenset({"coder"}),
        ))
        class RuntimeExecutor(FakeExecutor):
            def __init__(self):
                super().__init__()
                self.agent_id = "coder"
                self.runtime = ToolRuntime(registry)
        controller = build_autonomous_controller(
            planner_gateway=FakeGateway(),
            executors_by_role={"coder": RuntimeExecutor()},
            evidence_verifier=FakeVerifier(),
            investigator=lambda data: {"findings": ["fixture"]},
        )
        self.assertEqual(controller.planner.available_tools, ("workspace.read_text",))
        self.assertEqual(
            controller.planner.allowed_tools_by_role["coder"],
            ("workspace.read_text",),
        )

    def test_explicit_global_allowlist_is_a_hard_ceiling(self):
        from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="workspace.read_text", description="Read.",
            input_schema={"type": "object"}, handler=lambda args: {},
            allowed_agents=frozenset({"coder"}),
        ))
        class RuntimeExecutor(FakeExecutor):
            agent_id = "coder"
            runtime = ToolRuntime(registry)
        with self.assertRaisesRegex(ValueError, "outside the global"):
            build_autonomous_controller(
                planner_gateway=FakeGateway(),
                executors_by_role={"coder": RuntimeExecutor()},
                evidence_verifier=FakeVerifier(),
                investigator=lambda data: {"findings": ["fixture"]},
                available_tools=("notes.search",),
            )

    def test_resource_budget_requires_compatible_specialist_accounting(self):
        from pathlib import Path
        from execution_resource_budget import ResourceBudget
        with tempfile.TemporaryDirectory() as root:
            budget = ResourceBudget(
                "composition-budget",
                {"model_turns": 10, "tool_calls": 10, "tokens": None},
                path=Path(root) / "budget.sqlite3",
            )
            with self.assertRaisesRegex(ValueError, "does not expose resource_budget"):
                build_autonomous_controller(
                    planner_gateway=FakeGateway(),
                    executors_by_role={"executor": FakeExecutor()},
                    evidence_verifier=FakeVerifier(),
                    investigator=lambda data: {"findings": ["fixture"]},
                    resource_budget=budget,
                )


if __name__ == "__main__":
    unittest.main()
