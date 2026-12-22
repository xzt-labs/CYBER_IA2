import tempfile
import unittest
from pathlib import Path

from agent_runtime import build_ollama_workspace_agent, build_workspace_agent
from model_gateway import ModelResponse, ToolCall


class FakeExternalGateway:
    provider = "test-provider"
    model = "test-model"

    def __init__(self):
        self.calls = []

    def generate(self, messages, *, tools=None, options=None):
        self.calls.append({"messages": messages, "tools": tools, "options": options})
        if len(self.calls) == 1:
            return ModelResponse(
                tool_calls=(ToolCall(
                    id="read-1",
                    name="workspace.read_text",
                    arguments={"path": "example.txt"},
                ),),
                provider=self.provider,
                model=self.model,
            )
        return ModelResponse(
            content="Read completed.",
            provider=self.provider,
            model=self.model,
        )


class AgentRuntimeTests(unittest.TestCase):
    def test_factory_connects_ollama_and_workspace_tools_to_designated_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "example.txt").write_text("agent workspace", encoding="utf-8")
            agent = build_ollama_workspace_agent(
                "researcher", "qwen3.5:9b", directory,
                base_url="http://127.0.0.1:11434",
            )
            self.assertEqual(agent.agent_id, "researcher")
            self.assertEqual(agent.provider, "ollama")
            self.assertEqual(agent.model, "qwen3.5:9b")
            names = [item["name"] for item in agent.runtime.registry.discover("researcher")]
            self.assertIn("workspace.read_text", names)
            self.assertIn("git.status", names)
            self.assertNotIn("network.snapshot", names)
            self.assertEqual(agent.runtime.registry.discover("other-agent"), [])

    def test_generic_factory_injects_provider_neutral_gateway_and_keeps_tool_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "example.txt").write_text("agent workspace", encoding="utf-8")
            gateway = FakeExternalGateway()
            agent = build_workspace_agent(
                "researcher", gateway, directory,
                ledger_path=Path(directory, "ledger.sqlite3"),
            )

            self.assertIs(agent.gateway, gateway)
            self.assertEqual(agent.provider, "test-provider")
            self.assertEqual(agent.model, "test-model")
            result = agent.execute(
                {"objective": "Read the example file"},
                {"id": "read-file", "description": "Read example.txt",
                 "allowed_tools": ["workspace.read_text"]},
            )

            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["output"], "Read completed.")
            self.assertEqual(result["provider"], "test-provider")
            self.assertEqual(result["model"], "test-model")
            self.assertEqual(len(gateway.calls), 2)
            self.assertEqual(
                [item["function"]["name"] for item in gateway.calls[0]["tools"]],
                ["workspace.read_text"],
            )
            self.assertTrue(any(
                item.get("type") == "tool_invocation"
                and item.get("tool") == "workspace.read_text"
                and item.get("success") is True
                for item in result["evidence_refs"]
            ))
            self.assertTrue(any(
                message.get("role") == "tool"
                and "agent workspace" in message.get("content", "")
                for message in gateway.calls[1]["messages"]
            ))

    def test_factory_can_opt_in_to_local_network_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = build_ollama_workspace_agent(
                "network-auditor", "model", directory,
                include_network_diagnostics=True,
            )
            names = [item["name"] for item in agent.runtime.registry.discover("network-auditor")]
            self.assertIn("network.snapshot", names)
            self.assertNotIn("network.connectivity", names)

    def test_external_network_probes_are_opt_in_and_approval_gated(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = build_ollama_workspace_agent(
                "network-auditor", "model", directory,
                include_external_network_probes=True,
            )
            spec = agent.runtime.registry.get("network.connectivity")
            self.assertTrue(spec.approval_required)
            self.assertEqual(spec.risk, "medium")

    def test_factory_rejects_mismatched_agent_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                build_ollama_workspace_agent(
                    "researcher", "model", directory, allowed_tool_agents={"writer"}
                )


if __name__ == "__main__":
    unittest.main()
