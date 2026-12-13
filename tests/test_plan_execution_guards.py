import unittest

from model_gateway import ModelResponse, ToolCall
from task_contract import create_task
from task_orchestrator import OrchestrationError, run_task
from agent_executor import ToolEnabledAgentExecutor
from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec


class FakeGateway:
    provider = "fake"
    model = "guard-test"

    def __init__(self, calls):
        self.calls = list(calls)

    def generate(self, messages, *, tools=None, options=None):
        return self.calls.pop(0)


class PlanExecutionGuardTests(unittest.TestCase):
    def test_agent_executor_blocks_tool_not_in_subtask_allowlist(self):
        executed = []
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="tool.allowed",
            description="Allowed test tool",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda args: executed.append("allowed") or {"ok": True},
            allowed_agents=frozenset({"worker"}),
        ))
        registry.register(ToolSpec(
            name="tool.outside_scope",
            description="Agent-level tool outside this subtask scope",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda args: executed.append("outside") or {"ok": True},
            allowed_agents=frozenset({"worker"}),
        ))
        gateway = FakeGateway([ModelResponse(
            tool_calls=(ToolCall(id="call-1", name="tool.outside_scope", arguments={}),)
        )])
        executor = ToolEnabledAgentExecutor("worker", gateway, ToolRuntime(registry))
        result = executor.execute(
            {"task_id": "t1", "objective": "Guard tool scope", "scope": {}, "constraints": []},
            {"id": "step-1", "allowed_tools": ["tool.allowed"]},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "step_tool_not_allowed")
        self.assertEqual(executed, [])

    def test_agent_executor_rejects_step_allowlist_with_unavailable_tool(self):
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="tool.allowed",
            description="Allowed test tool",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda args: {"ok": True},
            allowed_agents=frozenset({"worker"}),
        ))
        executor = ToolEnabledAgentExecutor(
            "worker", FakeGateway([]), ToolRuntime(registry)
        )
        result = executor.execute(
            {"task_id": "t2", "objective": "Reject unavailable tool", "scope": {}, "constraints": []},
            {"id": "step-1", "allowed_tools": ["tool.missing"]},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "step_requests_unavailable_tool")

    def test_agent_executor_honors_zero_tool_call_budget(self):
        executed = []
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="tool.allowed",
            description="Allowed test tool",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda args: executed.append(True) or {"ok": True},
            allowed_agents=frozenset({"worker"}),
        ))
        gateway = FakeGateway([ModelResponse(
            tool_calls=(ToolCall(id="call-1", name="tool.allowed", arguments={}),)
        )])
        executor = ToolEnabledAgentExecutor("worker", gateway, ToolRuntime(registry))
        result = executor.execute(
            {"task_id": "t3", "objective": "Respect tool budget", "scope": {}, "constraints": []},
            {"id": "step-1", "allowed_tools": ["tool.allowed"],
             "budget": {"max_tool_calls": 0, "max_model_turns": 2}},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "tool_call_limit_reached")
        self.assertEqual(executed, [])

    def test_orchestrator_rejects_unordered_dependencies_before_execution(self):
        task = create_task(
            "dependency-order-001",
            "Reject a plan whose dependency is scheduled later",
            plan=[
                {"id": "first", "depends_on": ["second"]},
                {"id": "second", "depends_on": []},
            ],
        )

        class NeverRun:
            def execute(self, task, step):
                raise AssertionError("Executor must not run for invalid dependency order.")

        with self.assertRaisesRegex(OrchestrationError, "topológicamente ordenado"):
            run_task(task, NeverRun())


if __name__ == "__main__":
    unittest.main()
