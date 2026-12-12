import unittest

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
