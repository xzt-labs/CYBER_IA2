"""Provider-neutral ModelGateway interoperability contract tests.

These tests exercise the existing structural contract. They intentionally do
not introduce or imply a capability-negotiation API that ModelGateway does
not currently define.
"""
import tempfile
import unittest
from pathlib import Path

from agent_executor import ToolEnabledAgentExecutor
from execution_ledger import ExecutionLedger
from model_gateway import ModelResponse, ToolCall
from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec


class ContractFixtureGateway:
    """Deterministic adapter fixture implementing the current ModelGateway contract."""

    def __init__(self, provider, model, *, tool_name=None):
        self.provider = provider
        self.model = model
        self.tool_name = tool_name
        self.calls = []

    def generate(self, messages, *, tools=None, options=None):
        self.calls.append({"messages": messages, "tools": tools, "options": options})
        if self.tool_name and len(self.calls) == 1:
            return ModelResponse(
                tool_calls=(ToolCall("fixture-call-1", self.tool_name, {"key": "value"}),),
                provider=self.provider,
                model=self.model,
            )
        return ModelResponse(
            content=f"completed by {self.provider}",
            provider=self.provider,
            model=self.model,
            raw_metadata={"fixture": True},
        )


class ModelGatewayInteroperabilityTests(unittest.TestCase):
    def test_distinct_provider_adapters_share_the_normalized_response_contract(self):
        messages = [{"role": "user", "content": "Return a result."}]
        tools = [{"type": "function", "function": {"name": "notes.lookup"}}]

        for provider, model in (("provider-a", "model-a"), ("provider-b", "model-b")):
            with self.subTest(provider=provider):
                gateway = ContractFixtureGateway(provider, model)
                self.assertIsInstance(gateway.provider, str)
                self.assertTrue(gateway.provider)
                self.assertIsInstance(gateway.model, str)
                self.assertTrue(gateway.model)

                response = gateway.generate(messages, tools=tools, options={"temperature": 0})

                self.assertIsInstance(response, ModelResponse)
                self.assertEqual(response.provider, provider)
                self.assertEqual(response.model, model)
                self.assertEqual(response.content, f"completed by {provider}")
                self.assertEqual(response.tool_calls, ())
                self.assertEqual(response.raw_metadata, {"fixture": True})
                self.assertEqual(gateway.calls[0]["messages"], messages)
                self.assertEqual(gateway.calls[0]["tools"], tools)
                self.assertEqual(gateway.calls[0]["options"], {"temperature": 0})

    def test_tool_calls_from_each_provider_are_dispatched_only_by_authorized_runtime(self):
        for provider, model in (("provider-a", "model-a"), ("provider-b", "model-b")):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as tmp:
                invocations = []
                registry = ToolRegistry()
                registry.register(ToolSpec(
                    name="notes.lookup",
                    description="Look up a fixture note.",
                    input_schema={
                        "type": "object",
                        "properties": {"key": {"type": "string"}},
                        "required": ["key"],
                        "additionalProperties": False,
                    },
                    handler=lambda args: invocations.append(args) or {"value": "observed"},
                    allowed_agents=frozenset({"VERITAS"}),
                ))
                ledger = ExecutionLedger(Path(tmp) / "ledger.sqlite3")
                gateway = ContractFixtureGateway(provider, model, tool_name="notes.lookup")
                executor = ToolEnabledAgentExecutor(
                    "VERITAS", gateway, ToolRuntime(registry), ledger=ledger,
                    max_model_turns=2, max_tool_calls=1,
                )

                result = executor.execute(
                    {
                        "task_id": "provider-interoperability-task",
                        "objective": "Use the authorized lookup and report its result.",
                        "scope": {},
                        "constraints": ["Do not invent observations."],
                    },
                    {
                        "id": "provider-tool-step",
                        "description": "Look up the fixture note.",
                        "allowed_tools": ["notes.lookup"],
                        "budget": {"max_model_turns": 2, "max_tool_calls": 1},
                    },
                )

                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["provider"], provider)
                self.assertEqual(result["model"], model)
                self.assertEqual(invocations, [{"key": "value"}])
                self.assertEqual(len(gateway.calls), 2)
                self.assertTrue(ledger.verify()["valid"])

                events = ledger.history(
                    namespace="cyber_ia2.agent_tools", limit=20
                )
                inference_events = [
                    event for event in events
                    if event["tool"] == "model.inference"
                ]
                self.assertEqual(len(inference_events), 1)
                self.assertEqual(inference_events[0]["metadata"]["model_turn"], 2)
                self.assertEqual(inference_events[0]["status"], "completed")
                self.assertEqual(
                    inference_events[0]["metadata"]["provider"], provider,
                )
                self.assertEqual(inference_events[0]["model"], model)

                requested_tool_events = [
                    event for event in events
                    if event["tool"] == "notes.lookup"
                    and event["metadata"].get("phase") == "model_requested_tool"
                ]
                executed_tool_events = [
                    event for event in events
                    if event["tool"] == "notes.lookup"
                    and event["metadata"].get("phase") == "tool_execution_result"
                ]
                recovery_events = [
                    event for event in events
                    if event["tool"] == "notes.lookup"
                    and event["metadata"].get("phase") == "tool_result_returned_to_model"
                ]
                self.assertEqual(len(requested_tool_events), 1)
                self.assertEqual(requested_tool_events[0]["status"], "started")
                self.assertEqual(len(executed_tool_events), 1)
                self.assertEqual(executed_tool_events[0]["status"], "completed")
                self.assertEqual(len(recovery_events), 1)
                self.assertEqual(recovery_events[0]["status"], "completed")
                self.assertEqual(
                    recovery_events[0]["metadata"]["call_id"], "fixture-call-1",
                )

    def test_provider_replacement_between_steps_preserves_external_task_identity(self):
        task = {
            "task_id": "provider-switch-task",
            "objective": "Evaluate the same task across provider assignments.",
            "scope": {"subject": "fixture"},
            "constraints": ["Preserve task identity."],
            "progress": {"completed_steps": ["prepare"]},
        }
        original_task = {
            "task_id": task["task_id"],
            "objective": task["objective"],
            "scope": dict(task["scope"]),
            "constraints": list(task["constraints"]),
            "progress": dict(task["progress"]),
        }

        with tempfile.TemporaryDirectory() as tmp:
            ledger = ExecutionLedger(Path(tmp) / "ledger.sqlite3")
            first = ToolEnabledAgentExecutor(
                "VERITAS",
                ContractFixtureGateway("provider-a", "model-a"),
                ToolRuntime(ToolRegistry()),
                ledger=ledger,
                max_model_turns=1,
                max_tool_calls=0,
            )
            second = ToolEnabledAgentExecutor(
                "VERITAS",
                ContractFixtureGateway("provider-b", "model-b"),
                ToolRuntime(ToolRegistry()),
                ledger=ledger,
                max_model_turns=1,
                max_tool_calls=0,
            )

            first_result = first.execute(
                task,
                {"id": "step-provider-a", "description": "Evaluate first segment.",
                 "allowed_tools": [], "budget": {"max_model_turns": 1, "max_tool_calls": 0}},
            )
            second_result = second.execute(
                task,
                {"id": "step-provider-b", "description": "Evaluate second segment.",
                 "allowed_tools": [], "budget": {"max_model_turns": 1, "max_tool_calls": 0}},
            )

            self.assertEqual(first_result["status"], "completed")
            self.assertEqual(second_result["status"], "completed")
            self.assertEqual(first_result["provider"], "provider-a")
            self.assertEqual(second_result["provider"], "provider-b")
            self.assertEqual(task, original_task)

            events = [
                event for event in ledger.history(
                    namespace="cyber_ia2.agent_tools", limit=20
                )
                if event["tool"] == "model.inference"
            ]
            self.assertEqual(len(events), 2)
            self.assertEqual(
                [(event["metadata"]["provider"], event["metadata"]["step_id"])
                 for event in sorted(events, key=lambda item: item["sequence"])],
                [("provider-a", "step-provider-a"),
                 ("provider-b", "step-provider-b")],
            )
            self.assertEqual(
                {event["metadata"]["task_id"] for event in events},
                {"provider-switch-task"},
            )
            self.assertTrue(ledger.verify()["valid"])


if __name__ == "__main__":
    unittest.main()
