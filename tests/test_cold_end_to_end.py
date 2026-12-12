"""Cold end-to-end integration: task -> agent -> governed tool -> checkpoint."""
import tempfile
import unittest
from pathlib import Path

from agent_executor import ToolEnabledAgentExecutor
from model_gateway import ModelResponse, ToolCall
from task_contract import create_task, load_task_checkpoint
from task_orchestrator import run_task
from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


class DeterministicToolCallingGateway:
    provider = "cold-test"
    model = "deterministic-fake"

    def __init__(self):
        self.turn = 0
        self.received_tools = []

    def generate(self, messages, *, tools=None, options=None):
        self.turn += 1
        self.received_tools = tools or []
        if self.turn == 1:
            return ModelResponse(
                content="I need to inspect the requested file.",
                tool_calls=(ToolCall(
                    id="cold-call-1",
                    name="workspace.read_text",
                    arguments={"path": "input.txt"},
                ),),
                provider=self.provider,
                model=self.model,
            )
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        self.assert_tool_result = bool(tool_messages and "cold integration payload" in tool_messages[-1]["content"])
        return ModelResponse(
            content="Read the file successfully; its contents match the requested evidence.",
            provider=self.provider,
            model=self.model,
        )


class ColdEndToEndIntegrationTests(unittest.TestCase):
    def test_task_agent_tool_evidence_and_checkpoint_round_trip(self):
        with tempfile.TemporaryDirectory() as workspace, tempfile.TemporaryDirectory() as checkpoints:
            root = Path(workspace)
            (root / "input.txt").write_text("cold integration payload", encoding="utf-8")

            registry = ToolRegistry()
            register_workspace_tools(registry, root, {"research-agent"})
            gateway = DeterministicToolCallingGateway()
            executor = ToolEnabledAgentExecutor(
                "research-agent", gateway, ToolRuntime(registry),
                max_model_turns=3, max_tool_calls=2,
            )
            task = create_task(
                "cold-e2e-001",
                "Inspect the input file and report what was found.",
                scope={"workspace": "temporary-test-workspace"},
                constraints=["Use registered tools only."],
                plan=[{"id": "inspect-input", "description": "Read input.txt and summarize its contents."}],
            )

            result = run_task(task, executor, checkpoint_root=checkpoints)

            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["completed_steps"], ["inspect-input"])
            self.assertEqual(result["pending_steps"], [])
            self.assertEqual(gateway.turn, 2)
            self.assertTrue(gateway.assert_tool_result)
            self.assertEqual(result["execution"]["provider"], "cold-test")
            self.assertEqual(result["execution"]["model"], "deterministic-fake")
            self.assertTrue(any(
                item.get("type") == "tool_invocation"
                and item.get("tool") == "workspace.read_text"
                and item.get("success") is True
                for item in result["evidence_refs"]
            ))

            restored = load_task_checkpoint("cold-e2e-001", root=checkpoints)
            self.assertEqual(restored["task"]["status"], "completed")
            self.assertEqual(restored["task"]["results"]["inspect-input"]["status"], "completed")
            self.assertTrue(restored["sha256"])


if __name__ == "__main__":
    unittest.main()
