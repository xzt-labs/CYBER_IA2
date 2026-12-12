import tempfile
import unittest
from pathlib import Path

from agent_runtime import build_ollama_workspace_agent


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
