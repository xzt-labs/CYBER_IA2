import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from execution_ledger import ExecutionLedger
from ollama_gateway import OllamaGateway
from tool_runtime import ToolPermissionError
from wifi_goal_loop import _ollama_role_agent, build_ollama_wifi_goal_loop


class StubGateway:
    provider = "stub"
    model = "stub-model"

    def generate(self, messages, *, tools=None, options=None):
        raise AssertionError("No model request expected in composition test")


class WifiGoalLoopRuntimeTests(unittest.TestCase):
    def test_role_tool_permissions_are_separated(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "wifi_goal_loop.OllamaGateway", return_value=StubGateway()
        ):
            ledger = ExecutionLedger(Path(tmp) / "ledger.sqlite3")
            planner = _ollama_role_agent(
                "wifi-planner", "stub-model", base_url="http://127.0.0.1:11434",
                timeout=1, ledger=ledger, with_wifi_tools=False,
            )
            reader = _ollama_role_agent(
                "wifi-reader", "stub-model", base_url="http://127.0.0.1:11434",
                timeout=1, ledger=ledger, with_wifi_tools=True,
            )
            investigator = _ollama_role_agent(
                "wifi-investigator", "stub-model", base_url="http://127.0.0.1:11434",
                timeout=1, ledger=ledger, with_wifi_tools=True,
            )
            reporter = _ollama_role_agent(
                "wifi-reporter", "stub-model", base_url="http://127.0.0.1:11434",
                timeout=1, ledger=ledger, with_wifi_tools=False, reporting=True,
            )
        self.assertEqual(planner.runtime.registry.discover("wifi-planner"), [])
        self.assertEqual(reporter.runtime.registry.discover("wifi-reporter"), [])
        self.assertEqual(
            {item["name"] for item in reader.runtime.registry.discover("wifi-reader")},
            {"wifi.scan", "wifi.interfaces", "wifi.current_link",
             "network.addresses", "network.routes", "network.dns"},
        )
        self.assertEqual(
            {item["name"] for item in investigator.runtime.registry.discover("wifi-investigator")},
            {"wifi.scan", "wifi.interfaces", "wifi.current_link",
             "network.addresses", "network.routes", "network.dns"},
        )
        with self.assertRaises(ToolPermissionError):
            reader.runtime.invoke("wifi-planner", "wifi.interfaces", {})

    def test_builder_creates_bounded_goal_loop_without_loading_four_models(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "wifi_goal_loop.OllamaGateway", return_value=StubGateway()
        ):
            loop = build_ollama_wifi_goal_loop(
                "stub-model", ledger_path=Path(tmp) / "ledger.sqlite3",
                checkpoint_root=Path(tmp) / "checkpoints",
                max_iterations=2, max_actions=6, max_wall_seconds=30,
            )
        self.assertEqual(loop.max_iterations, 2)
        self.assertEqual(loop.max_actions, 6)
        self.assertEqual(loop.max_wall_seconds, 30)
        self.assertTrue(callable(loop.verifier))


if __name__ == "__main__":
    unittest.main()
