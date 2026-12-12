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
            self.assertEqual(agent.runtime.registry.discover("other-agent"), [])

    def test_factory_rejects_mismatched_agent_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                build_ollama_workspace_agent(
                    "researcher", "model", directory, allowed_tool_agents={"writer"}
                )


if __name__ == "__main__":
    unittest.main()
