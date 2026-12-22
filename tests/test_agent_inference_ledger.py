import hashlib
import tempfile
import unittest
from pathlib import Path

from agent_executor import ToolEnabledAgentExecutor
from execution_ledger import ExecutionLedger
from model_gateway import ModelResponse
from tool_runtime import ToolRegistry, ToolRuntime


class SuccessfulInferenceGateway:
    provider = "test-provider"
    model = "test-model"

    def __init__(self, output):
        self.output = output

    def generate(self, messages, *, tools=None, options=None):
        return ModelResponse(
            content=self.output,
            provider=self.provider,
            model=self.model,
        )


class AgentInferenceLedgerTests(unittest.TestCase):
    def test_successful_tool_free_inference_is_persistently_traceable(self):
        output = "Evidence supports the stated Python version."
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ExecutionLedger(Path(tmp) / "ledger.sqlite3")
            executor = ToolEnabledAgentExecutor(
                "VERITAS",
                SuccessfulInferenceGateway(output),
                ToolRuntime(ToolRegistry()),
                ledger=ledger,
                max_model_turns=1,
                max_tool_calls=0,
            )

            result = executor.execute(
                {
                    "task_id": "veritas-ledger-001",
                    "objective": "Evaluate the supplied Python version evidence.",
                    "scope": {},
                    "constraints": ["Do not invent evidence."],
                },
                {
                    "id": "single-inference",
                    "description": "Evaluate the evidence.",
                    "allowed_tools": [],
                    "budget": {"max_model_turns": 1, "max_tool_calls": 0},
                },
            )

            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["output"], output)
            self.assertEqual(len(result["evidence_refs"]), 1)
            self.assertEqual(result["evidence_refs"][0]["type"], "model_inference")
            self.assertTrue(ledger.verify()["valid"])
            self.assertEqual(ledger.verify()["checked"], 1)

            events = ledger.history(namespace="cyber_ia2.agent_tools", limit=10)
            self.assertEqual(len(events), 1)
            event = events[0]
            self.assertEqual(event["status"], "completed")
            self.assertEqual(event["tool"], "model.inference")
            self.assertEqual(event["model"], "test-model")
            self.assertEqual(event["metadata"]["agent_id"], "VERITAS")
            self.assertEqual(event["metadata"]["provider"], "test-provider")
            self.assertEqual(event["metadata"]["step_id"], "single-inference")
            self.assertEqual(event["metadata"]["task_id"], "veritas-ledger-001")
            self.assertEqual(event["metadata"]["phase"], "model_inference_result")
            self.assertEqual(
                event["metadata"]["model_turn"],
                1,
            )
            self.assertEqual(
                event["metadata"].get("content_sha256"),
                None,
            )
            # The response body is not stored; its digest is included in the
            # hashed evidence payload and can be checked through the event ref.
            self.assertEqual(
                result["evidence_refs"][0]["evidence_sha256"],
                event["evidence_sha256"],
            )


if __name__ == "__main__":
    unittest.main()
