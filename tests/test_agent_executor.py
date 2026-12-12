import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger

from agent_executor import ToolEnabledAgentExecutor
from model_gateway import ModelResponse, ToolCall
from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec


class FakeGateway:
    provider = "fake"
    model = "deterministic"
    def __init__(self):
        self.turn = 0
    def generate(self, messages, *, tools=None, options=None):
        self.turn += 1
        if self.turn == 1:
            return ModelResponse(tool_calls=(ToolCall("c1", "notes.search", {"query": "x"}),),
                                 provider=self.provider, model=self.model)
        return ModelResponse(content="Step completed.", provider=self.provider, model=self.model)


class RetryGateway:
    provider = "fake"
    model = "retry-test"
    def __init__(self):
        self.turn = 0
        self.saw_error = False
        self.saw_success = False
    def generate(self, messages, *, tools=None, options=None):
        self.turn += 1
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        if self.turn == 1:
            return ModelResponse(tool_calls=(ToolCall("retry-1", "notes.search", {}),),
                                 provider=self.provider, model=self.model)
        if self.turn == 2:
            self.saw_error = bool(tool_messages and "error" in tool_messages[-1]["content"].lower())
            return ModelResponse(tool_calls=(ToolCall("retry-2", "notes.search", {"query": "x"}),),
                                 provider=self.provider, model=self.model)
        self.saw_success = bool(tool_messages and '"x"' in tool_messages[-1]["content"])
        return ModelResponse(content="Recovered result: x", provider=self.provider, model=self.model)


class ApprovalGateway:
    provider = "fake"
    model = "approval-test"
    def generate(self, messages, *, tools=None, options=None):
        return ModelResponse(tool_calls=(ToolCall("c2", "system.deploy", {}),),
                             provider=self.provider, model=self.model)


class AgentExecutorTests(unittest.TestCase):
    def test_model_can_use_only_registered_authorized_tool(self):
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="notes.search", description="Search notes.",
            input_schema={"type": "object", "properties": {"query": {"type": "string"}},
                          "required": ["query"], "additionalProperties": False},
            handler=lambda args: {"items": [args["query"]]},
            allowed_agents=frozenset({"researcher"}),
        ))
        executor = ToolEnabledAgentExecutor("researcher", FakeGateway(), ToolRuntime(registry))
        result = executor.execute({"objective": "Find facts", "scope": {}, "constraints": []},
                                  {"id": "s1", "description": "Search"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["output"], "Step completed.")
        self.assertEqual(len(result["evidence_refs"]), 1)

    def test_tool_fail_retry_result_recovery_is_persistently_traceable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ExecutionLedger(Path(tmp) / "ledger.sqlite3")
            registry = ToolRegistry()
            registry.register(ToolSpec(
                name="notes.search", description="Search notes.",
                input_schema={"type": "object", "properties": {"query": {"type": "string"}},
                              "required": ["query"], "additionalProperties": False},
                handler=lambda args: {"items": [args["query"]]},
                allowed_agents=frozenset({"researcher"}),
            ))
            gateway = RetryGateway()
            executor = ToolEnabledAgentExecutor(
                "researcher", gateway, ToolRuntime(registry), ledger=ledger,
                max_model_turns=4, max_tool_calls=3,
            )
            result = executor.execute(
                {"task_id": "trace-001", "objective": "Find x", "scope": {}, "constraints": []},
                {"id": "step-1", "description": "Search and recover"},
            )
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["output"], "Recovered result: x")
            self.assertTrue(gateway.saw_error)
            self.assertTrue(gateway.saw_success)
            self.assertTrue(ledger.verify()["valid"])
            events = ledger.history(namespace="cyber_ia2.agent_tools", limit=20)
            statuses = [event["status"] for event in events]
            phases = [event["metadata"].get("phase") for event in events]
            self.assertEqual(statuses.count("started"), 2)
            self.assertEqual(statuses.count("failed"), 1)
            self.assertEqual(statuses.count("completed"), 3)
            self.assertIn("tool_result_returned_to_model", phases)
            calls = [event["metadata"].get("call_id") for event in events]
            self.assertIn("retry-1", calls)
            self.assertIn("retry-2", calls)

    def test_approval_required_blocks_agent(self):
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="system.deploy", description="Deploy.",
            input_schema={"type": "object"}, handler=lambda _: {"ok": True},
            approval_required=True, approval_reason="Release gate",
        ))
        executor = ToolEnabledAgentExecutor("deployer", ApprovalGateway(), ToolRuntime(registry))
        result = executor.execute({"objective": "Deploy", "scope": {}, "constraints": []},
                                  {"id": "s1"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "approval_required")
        self.assertEqual(result["pending_approval"]["tool"], "system.deploy")


if __name__ == "__main__":
    unittest.main()
