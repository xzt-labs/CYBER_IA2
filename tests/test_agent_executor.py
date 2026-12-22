import os
import subprocess
import sys
import tempfile
import threading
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

    def test_step_deadline_is_passed_to_timeout_aware_gateway(self):
        class TimedGateway:
            provider = "fake"
            model = "timed"
            def __init__(self):
                self.timeouts = []
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(content="completed", provider=self.provider, model=self.model)
            def generate_with_timeout(self, messages, *, tools=None, options=None, timeout_seconds):
                self.timeouts.append(timeout_seconds)
                return self.generate(messages, tools=tools, options=options)
        gateway = TimedGateway()
        executor = ToolEnabledAgentExecutor(
            "researcher", gateway, ToolRuntime(ToolRegistry()),
        )
        result = executor.execute(
            {"objective": "Deadline test", "scope": {}, "constraints": []},
            {"id": "timed-step", "description": "Return a final answer",
             "budget": {"time_limit_seconds": 5}},
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(gateway.timeouts), 1)
        self.assertGreater(gateway.timeouts[0], 0)
        self.assertLessEqual(gateway.timeouts[0], 5)

    def test_cooperative_cancellation_blocks_without_retry_and_keeps_budget_reserved(self):
        from execution_resource_budget import ResourceBudget
        with tempfile.TemporaryDirectory() as tmp:
            invoked = []
            registry = ToolRegistry()
            def handler(args, *, context):
                invoked.append(True)
                context.check_cancelled()
                return {"ok": True}
            registry.register(ToolSpec(
                name="notes.search", description="Search notes.",
                input_schema={"type": "object", "properties": {"query": {"type": "string"}},
                              "required": ["query"], "additionalProperties": False},
                handler=handler, allowed_agents=frozenset({"researcher"}),
                supports_cancellation=True,
            ))
            budget = ResourceBudget(
                "cancelled-agent", {"model_turns": 2, "tool_calls": 2, "tokens": None},
                path=Path(tmp) / "budget.sqlite3",
            )
            cancelled = threading.Event()
            cancelled.set()
            gateway = FakeGateway()
            executor = ToolEnabledAgentExecutor(
                "researcher", gateway, ToolRuntime(registry),
                resource_budget=budget, cancellation_event=cancelled,
            )
            result = executor.execute(
                {"task_id": "cancel-task", "objective": "Search", "scope": {}, "constraints": []},
                {"id": "cancel-step", "description": "Search once"},
            )
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["reason"], "execution_cancelled")
            self.assertEqual(gateway.turn, 0)
            self.assertEqual(invoked, [])
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 0)
            self.assertEqual(snapshot["used"]["tool_calls"], 0)
            self.assertEqual(len(snapshot["inflight"]), 0)

    def test_cancellation_during_model_call_discards_response_and_tool_calls(self):
        from execution_resource_budget import ResourceBudget

        cancelled = threading.Event()
        invoked = []
        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="notes.search", description="Search notes.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda _args: invoked.append(True) or {"ok": True},
            allowed_agents=frozenset({"researcher"}),
        ))

        class CancellingGateway:
            provider = "fake"
            model = "cancelling"

            def generate(self, messages, *, tools=None, options=None):
                cancelled.set()
                return ModelResponse(
                    tool_calls=(ToolCall("cancelled-call", "notes.search", {}),),
                    provider=self.provider, model=self.model,
                )

        with tempfile.TemporaryDirectory() as tmp:
            budget = ResourceBudget(
                "cancel-during-inference",
                {"model_turns": 2, "tool_calls": 2, "tokens": None},
                path=Path(tmp) / "budget.sqlite3",
            )
            executor = ToolEnabledAgentExecutor(
                "researcher", CancellingGateway(), ToolRuntime(registry),
                resource_budget=budget, cancellation_event=cancelled,
            )
            result = executor.execute(
                {"task_id": "cancel-task", "objective": "Search", "scope": {}, "constraints": []},
                {"id": "cancel-step", "description": "Search once"},
            )

            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["reason"], "execution_cancelled")
            self.assertEqual(invoked, [])
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tool_calls"], 0)
            self.assertEqual(len(snapshot["inflight"]), 0)
    def test_concurrent_cancellation_while_model_call_is_blocked_discards_response(self):
        from execution_resource_budget import ResourceBudget

        entered = threading.Event()
        release = threading.Event()
        cancelled = threading.Event()
        invoked = []

        class BlockingGateway:
            provider = "fake"
            model = "blocking-cancellation"

            def generate(self, messages, *, tools=None, options=None):
                entered.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("test gateway release timed out")
                return ModelResponse(
                    tool_calls=(ToolCall("late-call", "notes.search", {}),),
                    provider=self.provider, model=self.model,
                )

        registry = ToolRegistry()
        registry.register(ToolSpec(
            name="notes.search", description="Search notes.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=lambda _args: invoked.append(True) or {"ok": True},
            allowed_agents=frozenset({"researcher"}),
        ))
        with tempfile.TemporaryDirectory() as tmp:
            budget = ResourceBudget(
                "concurrent-cancel-during-inference",
                {"model_turns": 2, "tool_calls": 2, "tokens": None},
                path=Path(tmp) / "budget.sqlite3",
            )
            executor = ToolEnabledAgentExecutor(
                "researcher", BlockingGateway(), ToolRuntime(registry),
                resource_budget=budget, cancellation_event=cancelled,
            )
            results = []
            failures = []

            def run_executor():
                try:
                    results.append(executor.execute(
                        {"task_id": "concurrent-cancel-task", "objective": "Search",
                         "scope": {}, "constraints": []},
                        {"id": "concurrent-cancel-step", "description": "Search once"},
                    ))
                except Exception as error:
                    failures.append(error)

            worker = threading.Thread(target=run_executor)
            worker.start()
            self.assertTrue(entered.wait(timeout=2), "model call did not start")
            cancelled.set()
            release.set()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive(), "executor did not return after model response")
            self.assertEqual(failures, [])
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["status"], "blocked")
            self.assertEqual(results[0]["reason"], "execution_cancelled")
            self.assertNotIn("output", results[0])
            self.assertEqual(invoked, [])
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tool_calls"], 0)
            self.assertEqual(snapshot["inflight"], [])

    def test_cancellation_at_final_response_acceptance_discards_output(self):
        cancelled = threading.Event()

        class CancellingContent(str):
            def strip(self, *args, **kwargs):
                # Trigger after the post-inference cancellation check, during
                # final-response processing, to reproduce the acceptance race.
                cancelled.set()
                return super().strip(*args, **kwargs)

        class FinalGateway:
            provider = "fake"
            model = "final-cancel-race"

            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(
                    content=CancellingContent("Final answer must be discarded."),
                    provider=self.provider, model=self.model,
                )

        executor = ToolEnabledAgentExecutor(
            "researcher", FinalGateway(), ToolRuntime(ToolRegistry()),
            cancellation_event=cancelled,
        )
        result = executor.execute(
            {"objective": "Return a final answer", "scope": {}, "constraints": []},
            {"id": "final-cancel-race", "description": "Generate the answer"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "execution_cancelled")
        self.assertNotIn("output", result)
        self.assertTrue(cancelled.is_set())

    def test_cancellation_during_finalization_ledger_write_discards_output(self):
        cancelled = threading.Event()

        class EmptyThenFinalGateway:
            provider = "fake"
            model = "finalization-cancel-race"

            def __init__(self):
                self.calls = 0

            def generate(self, messages, *, tools=None, options=None):
                self.calls += 1
                content = "" if self.calls == 1 else "Late final answer."
                return ModelResponse(content=content, provider=self.provider, model=self.model)

        class CancellingFinalizationExecutor(ToolEnabledAgentExecutor):
            def _append_ledger_event(self, **kwargs):
                if kwargs.get("evidence", {}).get("phase") == "final_response_retry_result":
                    cancelled.set()
                return None

        executor = CancellingFinalizationExecutor(
            "researcher", EmptyThenFinalGateway(), ToolRuntime(ToolRegistry()),
            max_model_turns=2, cancellation_event=cancelled,
        )
        result = executor.execute(
            {"objective": "Recover a final answer", "scope": {}, "constraints": []},
            {"id": "finalization-cancel-race", "description": "Finalize"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "execution_cancelled")
        self.assertNotIn("output", result)
        self.assertTrue(cancelled.is_set())

    def test_cancellation_before_dispatch_blocks_legacy_runtime_adapter(self):
        from execution_resource_budget import ResourceBudget

        cancelled = threading.Event()
        invoked = []

        class LegacyRuntimeAdapter:
            def __init__(self):
                self.registry = ToolRegistry()

            def invoke(self, agent_id, name, arguments):
                invoked.append((agent_id, name, arguments))
                return {"ok": True}

        class CancellingLedgerExecutor(ToolEnabledAgentExecutor):
            def _append_ledger_event(self, **kwargs):
                if kwargs.get("evidence", {}).get("phase") == "model_requested_tool":
                    cancelled.set()
                return None

        class ToolRequestGateway:
            provider = "fake"
            model = "legacy-runtime-cancel"
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(
                    tool_calls=(ToolCall("legacy-call", "notes.search", {}),),
                    provider=self.provider, model=self.model,
                )

        with tempfile.TemporaryDirectory() as tmp:
            budget = ResourceBudget(
                "legacy-runtime-cancel",
                {"model_turns": 2, "tool_calls": 2, "tokens": None},
                path=Path(tmp) / "budget.sqlite3",
            )
            executor = CancellingLedgerExecutor(
                "researcher", ToolRequestGateway(), LegacyRuntimeAdapter(),
                resource_budget=budget, cancellation_event=cancelled,
            )
            result = executor.execute(
                {"task_id": "legacy-cancel-task", "objective": "Search",
                 "scope": {}, "constraints": []},
                {"id": "legacy-cancel-step", "description": "Search once"},
            )

            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["reason"], "execution_cancelled")
            self.assertEqual(invoked, [])
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tool_calls"], 0)
            self.assertEqual(snapshot["inflight"], [])

    def test_cancellation_during_provider_exception_settles_budget_and_blocks(self):
        from execution_resource_budget import ResourceBudget

        for timed in (False, True):
            with self.subTest(timed=timed), tempfile.TemporaryDirectory() as tmp:
                cancelled = threading.Event()

                class FailingGateway:
                    provider = "fake"
                    model = "cancelled-provider-failure"

                    def generate(self, messages, *, tools=None, options=None):
                        if not timed:
                            cancelled.set()
                            raise RuntimeError("provider failed after cancellation")
                        raise AssertionError("timed method should be selected")

                    def generate_with_timeout(self, messages, *, tools=None, options=None,
                                              timeout_seconds):
                        if timed:
                            cancelled.set()
                            raise RuntimeError("timed provider failed after cancellation")
                        raise AssertionError("untimed method should be selected")

                budget = ResourceBudget(
                    f"cancel-provider-error-{timed}",
                    {"model_turns": 2, "tool_calls": 0, "tokens": 256},
                    path=Path(tmp) / "budget.sqlite3",
                    max_tokens_per_call=128,
                )
                executor = ToolEnabledAgentExecutor(
                    "researcher", FailingGateway(), ToolRuntime(ToolRegistry()),
                    resource_budget=budget, cancellation_event=cancelled,
                )
                step = {"id": "cancel-provider-step", "description": "Generate",
                        "budget": {"time_limit_seconds": 5}} if timed else {
                            "id": "cancel-provider-step", "description": "Generate"
                        }
                result = executor.execute(
                    {"task_id": "cancel-provider-task", "objective": "Generate",
                     "scope": {}, "constraints": []},
                    step,
                )
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["reason"], "execution_cancelled")
                snapshot = budget.snapshot()
                self.assertEqual(snapshot["used"]["model_turns"], 1)
                self.assertEqual(snapshot["used"]["tokens"], 128)
                self.assertEqual(snapshot["inflight"], [])
                self.assertEqual(
                    budget.operation_status(
                        "agent:cancel-provider-task:cancel-provider-step:attempt1:turn1"
                    )["status"],
                    "settled",
                )

    def test_gateway_exception_settles_model_turn_reservation(self):
        from execution_resource_budget import ResourceBudget

        class FailingGateway:
            provider = "fake"
            model = "gateway-failure"

            def generate(self, messages, *, tools=None, options=None):
                raise RuntimeError("simulated provider failure")

        with tempfile.TemporaryDirectory() as tmp:
            budget = ResourceBudget(
                "gateway-exception-settlement",
                {"model_turns": 2, "tool_calls": 0, "tokens": 256},
                path=Path(tmp) / "budget.sqlite3",
                max_tokens_per_call=128,
            )
            executor = ToolEnabledAgentExecutor(
                "researcher", FailingGateway(), ToolRuntime(ToolRegistry()),
                resource_budget=budget,
            )
            with self.assertRaisesRegex(RuntimeError, "simulated provider failure"):
                executor.execute(
                    {"task_id": "gateway-error-task", "objective": "Return a report",
                     "scope": {}, "constraints": []},
                    {"id": "gateway-error-step", "description": "Generate a report"},
                )
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["remaining"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tokens"], 128)
            self.assertEqual(snapshot["remaining"]["tokens"], 128)
            self.assertEqual(snapshot["inflight"], [])
            operation = budget.operation_status(
                "agent:gateway-error-task:gateway-error-step:attempt1:turn1"
            )
            self.assertEqual(operation["status"], "settled")
            self.assertEqual(operation["charged"]["model_turns"], 1)
            self.assertEqual(snapshot["unmetered_token_operations"], 1)

    def test_timeout_gateway_exception_settles_model_turn_reservation(self):
        from execution_resource_budget import ResourceBudget

        class FailingTimedGateway:
            provider = "fake"
            model = "timed-gateway-failure"

            def generate(self, messages, *, tools=None, options=None):
                raise AssertionError("generate() must not be used when timeout support is available")

            def generate_with_timeout(self, messages, *, tools=None, options=None, timeout_seconds):
                raise RuntimeError("simulated timeout-aware provider failure")

        with tempfile.TemporaryDirectory() as tmp:
            budget = ResourceBudget(
                "timed-gateway-exception-settlement",
                {"model_turns": 2, "tool_calls": 0, "tokens": 256},
                path=Path(tmp) / "budget.sqlite3",
                max_tokens_per_call=128,
            )
            executor = ToolEnabledAgentExecutor(
                "researcher", FailingTimedGateway(), ToolRuntime(ToolRegistry()),
                resource_budget=budget,
            )
            with self.assertRaisesRegex(RuntimeError, "timeout-aware provider failure"):
                executor.execute(
                    {"task_id": "timed-gateway-error-task", "objective": "Return a report",
                     "scope": {}, "constraints": []},
                    {"id": "timed-gateway-error-step", "description": "Generate a report",
                     "budget": {"time_limit_seconds": 5}},
                )
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tokens"], 128)
            self.assertEqual(snapshot["inflight"], [])
            self.assertEqual(
                budget.operation_status(
                    "agent:timed-gateway-error-task:timed-gateway-error-step:attempt1:turn1"
                )["status"],
                "settled",
            )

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
            completed_tool_events = [
                event for event in events
                if event["status"] == "completed"
                and event["tool"] != "model.inference"
            ]
            inference_events = [
                event for event in events
                if event["tool"] == "model.inference"
            ]
            self.assertEqual(statuses.count("started"), 2)
            self.assertEqual(statuses.count("failed"), 1)
            self.assertEqual(len(completed_tool_events), 3)
            self.assertEqual(len(inference_events), 1)
            self.assertEqual(inference_events[0]["status"], "completed")
            self.assertEqual(
                inference_events[0]["metadata"]["phase"],
                "model_inference_result",
            )
            self.assertIn("tool_result_returned_to_model", phases)
            calls = [event["metadata"].get("call_id") for event in events]
            self.assertIn("retry-1", calls)
            self.assertIn("retry-2", calls)

    def test_real_executor_process_crash_is_reconciled_without_reexecuting_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger_path = Path(tmp) / "crash-ledger.sqlite3"
            marker_path = Path(tmp) / "tool-invocations.txt"
            child = r"""
import os
import sys
from agent_executor import ToolEnabledAgentExecutor
from execution_ledger import ExecutionLedger
from model_gateway import ModelResponse, ToolCall
from tool_runtime import ToolRegistry, ToolRuntime, ToolSpec

class CrashGateway:
    provider = "test"
    model = "crash-fixture"
    def generate(self, messages, *, tools=None, options=None):
        return ModelResponse(
            tool_calls=(ToolCall("crash-call-001", "fixture.crash", {}),),
            provider=self.provider, model=self.model,
        )

def crash_after_side_effect(_args):
    with open(sys.argv[2], "a", encoding="utf-8") as marker:
        marker.write("invoked" + chr(10))
        marker.flush()
        os.fsync(marker.fileno())
    os._exit(73)

ledger = ExecutionLedger(sys.argv[1])
registry = ToolRegistry()
registry.register(ToolSpec(
    name="fixture.crash",
    description="Deterministic crash fixture.",
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=crash_after_side_effect,
    allowed_agents=frozenset({"crash-agent"}),
))
executor = ToolEnabledAgentExecutor(
    "crash-agent", CrashGateway(), ToolRuntime(registry), ledger=ledger,
)
executor.execute(
    {"task_id": "crash-task-001", "objective": "Crash during tool execution",
     "scope": {}, "constraints": []},
    {"id": "crash-step-001", "description": "Invoke the crash fixture"},
)
"""
            completed = subprocess.run(
                [sys.executable, "-c", child, str(ledger_path), str(marker_path)],
                cwd=str(Path(__file__).resolve().parents[1]),
                check=False,
                timeout=15,
            )
            self.assertEqual(completed.returncode, 73)
            self.assertEqual(marker_path.read_text(encoding="utf-8").splitlines(), ["invoked"])

            # A fresh process/ledger instance observes the committed start with no terminal event.
            recovered = ExecutionLedger(ledger_path)
            before = recovered.history(namespace="cyber_ia2.agent_tools", limit=10)
            self.assertEqual([event["status"] for event in before], ["started"])
            self.assertTrue(recovered.verify()["valid"])

            result = recovered.reconcile_interrupted(
                namespace="cyber_ia2.agent_tools", stale_after_seconds=0,
            )
            self.assertEqual(result["reconciled"], 1)
            history = sorted(
                recovered.history(namespace="cyber_ia2.agent_tools", limit=10),
                key=lambda event: event["sequence"],
            )
            self.assertEqual(
                [event["status"] for event in history], ["started", "interrupted"],
            )
            self.assertEqual(
                history[1]["metadata"]["start_event_id"], history[0]["event_id"],
            )
            self.assertEqual(
                history[1]["metadata"]["recovered_by"],
                "execution_ledger.reconcile_interrupted",
            )
            self.assertEqual(recovered.reconcile_interrupted(
                namespace="cyber_ia2.agent_tools", stale_after_seconds=0,
            )["reconciled"], 0)
            self.assertEqual(marker_path.read_text(encoding="utf-8").splitlines(), ["invoked"])
            self.assertTrue(recovered.verify()["valid"])


    def test_structured_claims_are_exposed_for_independent_verification(self):
        class ClaimsGateway:
            provider = "fake"
            model = "claims-test"
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(
                    content='{"claims":[{"id":"c1","statement":"Python version observed","evidence":[]}]}',
                    provider=self.provider, model=self.model,
                )

        result = ToolEnabledAgentExecutor(
            "researcher", ClaimsGateway(), ToolRuntime(ToolRegistry()),
        ).execute(
            {"objective": "Verify a fact", "scope": {}, "constraints": []},
            {
                "id": "claims-step", "description": "Collect verifiable evidence",
                "verification": {"required": True, "min_independent_sources": 2},
                "expected_evidence": ["independent source records"],
            },
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["claims"][0]["id"], "c1")
        self.assertEqual(result["claims"][0]["evidence"], [])

    def test_unstructured_output_does_not_fabricate_claims(self):
        class PlainGateway:
            provider = "fake"
            model = "plain-test"
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(content="I completed the task.", provider=self.provider, model=self.model)

        result = ToolEnabledAgentExecutor(
            "researcher", PlainGateway(), ToolRuntime(ToolRegistry()),
        ).execute(
            {"objective": "Verify a fact", "scope": {}, "constraints": []},
            {"id": "plain-step", "description": "Report", "verification": {"required": True}},
        )
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("claims", result)

    def test_task_prompt_uses_real_line_breaks(self):
        class CapturingGateway:
            provider = "fake"
            model = "prompt-test"
            def __init__(self):
                self.messages = None
            def generate(self, messages, *, tools=None, options=None):
                self.messages = messages
                return ModelResponse(content="Prompt received.", provider=self.provider, model=self.model)

        gateway = CapturingGateway()
        result = ToolEnabledAgentExecutor(
            "researcher", gateway, ToolRuntime(ToolRegistry()),
        ).execute(
            {"objective": "Inspect repository", "scope": {"path": "src"},
             "constraints": ["Read only"]},
            {"id": "inspect", "description": "Inspect files"},
        )
        self.assertEqual(result["status"], "completed")
        prompt = gateway.messages[-1]["content"]
        self.assertIn("Inspect repository\nStep: Inspect files", prompt)
        self.assertIn('Scope: {"path": "src"}\nConstraints:', prompt)
        self.assertNotIn("\\n", prompt)

    def test_empty_response_gets_one_tool_free_finalization_retry(self):
        class EmptyThenFinalGateway:
            provider = "fake"
            model = "empty-then-final"
            def __init__(self):
                self.calls = []
            def generate(self, messages, *, tools=None, options=None):
                self.calls.append({"tools": tools, "messages": messages})
                if len(self.calls) == 1:
                    return ModelResponse(content="   ", provider=self.provider, model=self.model)
                return ModelResponse(content="Recovered final report.", provider=self.provider, model=self.model)

        gateway = EmptyThenFinalGateway()
        executor = ToolEnabledAgentExecutor(
            "researcher", gateway, ToolRuntime(ToolRegistry()), max_model_turns=2,
        )
        result = executor.execute(
            {"objective": "Report findings", "scope": {}, "constraints": []},
            {"id": "finalize", "description": "Report"},
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["output"], "Recovered final report.")
        self.assertIsNone(gateway.calls[1]["tools"])
        self.assertIn("Do not call tools", gateway.calls[1]["messages"][-1]["content"])

    def test_repeated_empty_response_is_blocked_not_completed(self):
        class AlwaysEmptyGateway:
            provider = "fake"
            model = "always-empty"
            def __init__(self):
                self.calls = 0
            def generate(self, messages, *, tools=None, options=None):
                self.calls += 1
                return ModelResponse(content="", provider=self.provider, model=self.model)

        gateway = AlwaysEmptyGateway()
        executor = ToolEnabledAgentExecutor(
            "researcher", gateway, ToolRuntime(ToolRegistry()), max_model_turns=3,
        )
        result = executor.execute(
            {"objective": "Report findings", "scope": {}, "constraints": []},
            {"id": "finalize", "description": "Report"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "empty_model_response")
        self.assertEqual(result["output"], "")
        self.assertEqual(gateway.calls, 2)

    def test_finalization_retry_does_not_execute_returned_tool_calls(self):
        class ToolCallOnRetryGateway:
            provider = "fake"
            model = "tool-on-retry"
            def __init__(self):
                self.calls = 0
            def generate(self, messages, *, tools=None, options=None):
                self.calls += 1
                if self.calls == 1:
                    return ModelResponse(content="", provider=self.provider, model=self.model)
                return ModelResponse(
                    tool_calls=(ToolCall("unexpected", "notes.search", {"query": "x"}),),
                    provider=self.provider, model=self.model,
                )

        registry = ToolRegistry()
        invocations = []
        registry.register(ToolSpec(
            name="notes.search", description="Search notes.",
            input_schema={"type": "object", "properties": {"query": {"type": "string"}},
                          "required": ["query"], "additionalProperties": False},
            handler=lambda args: invocations.append(args) or {"items": []},
            allowed_agents=frozenset({"researcher"}),
        ))
        gateway = ToolCallOnRetryGateway()
        result = ToolEnabledAgentExecutor(
            "researcher", gateway, ToolRuntime(registry), max_model_turns=2,
        ).execute(
            {"objective": "Report findings", "scope": {}, "constraints": []},
            {"id": "finalize", "description": "Report"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unexpected_tool_call_during_finalization")
        self.assertEqual(invocations, [])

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


    def test_global_resource_budget_blocks_extra_model_turn_and_persists_usage(self):
        import tempfile
        from pathlib import Path
        from execution_resource_budget import ResourceBudget
        registry = ToolRegistry()
        invoked = []
        registry.register(ToolSpec(
            name="notes.search", description="Search notes.",
            input_schema={"type": "object", "properties": {"query": {"type": "string"}},
                          "required": ["query"], "additionalProperties": False},
            handler=lambda args: invoked.append(args) or {"items": []},
            allowed_agents=frozenset({"researcher"}),
        ))
        with tempfile.TemporaryDirectory() as root:
            budget = ResourceBudget(
                "agent-budget", {"model_turns": 1, "tool_calls": 1, "tokens": None},
                path=Path(root) / "budget.sqlite3",
            )
            executor = ToolEnabledAgentExecutor(
                "researcher", FakeGateway(), ToolRuntime(registry),
                max_model_turns=3, resource_budget=budget,
            )
            result = executor.execute(
                {"task_id": "budget-task", "objective": "Search", "scope": {}, "constraints": []},
                {"id": "budget-step", "description": "Search once"},
            )
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["reason"], "global_resource_budget_exhausted")
            self.assertEqual(len(invoked), 1)
            snapshot = budget.snapshot()
            self.assertEqual(snapshot["used"]["model_turns"], 1)
            self.assertEqual(snapshot["used"]["tool_calls"], 1)
            self.assertEqual(snapshot["remaining"]["model_turns"], 0)

if __name__ == "__main__":
    unittest.main()
