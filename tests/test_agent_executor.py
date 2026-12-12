import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger

from agent_executor import ToolEnabledAgentExecutor
from model_gateway import ModelResponse, ToolCall
from report_contracts import validate_wifi_diagnostic_report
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


    def test_tool_inventory_only_report_is_rejected_then_repaired(self):
        class WeakThenStrongGateway:
            provider = "fake"
            model = "report-contract"
            def __init__(self):
                self.calls = []
            def generate(self, messages, *, tools=None, options=None):
                self.calls.append({"messages": messages, "tools": tools})
                if len(self.calls) == 1:
                    return ModelResponse(
                        content="# Informe\n\n## Herramientas utilizadas\n- wifi.scan\n- network.dns",
                        provider=self.provider, model=self.model,
                    )
                return ModelResponse(
                    content=(
                        "# Diagnóstico\n\n## Hechos\nLa interfaz tiene enlace activo.\n\n"
                        "## Hallazgos\nNo hay evidencia de fallo de direccionamiento en los datos recibidos.\n\n"
                        "## Incertidumbres\nNo se midió pérdida de paquetes ni latencia.\n\n"
                        "## Recomendaciones\nMedir latencia y pérdida antes de atribuir degradación."
                    ),
                    provider=self.provider, model=self.model,
                )

        def report_contract(content, task, step, evidence):
            required = ("## Hechos", "## Hallazgos", "## Incertidumbres", "## Recomendaciones")
            if all(section in content for section in required) and len(content) >= 180:
                return True, "substantive_report"
            return False, "missing_analysis_sections"

        gateway = WeakThenStrongGateway()
        executor = ToolEnabledAgentExecutor(
            "wifi-auditor", gateway, ToolRuntime(ToolRegistry()),
            max_model_turns=2, final_response_validator=report_contract,
        )
        result = executor.execute(
            {"objective": "Diagnosticar la red", "scope": {}, "constraints": []},
            {"id": "diagnose", "description": "Analizar evidencias"},
        )
        self.assertEqual(result["status"], "completed")
        self.assertIn("## Hallazgos", result["output"])
        self.assertIsNone(gateway.calls[1]["tools"])
        self.assertIn("missing_analysis_sections", gateway.calls[1]["messages"][-1]["content"])

    def test_report_contract_blocks_repeated_tool_inventory(self):
        class RepeatedWeakGateway:
            provider = "fake"
            model = "repeated-weak-report"
            def __init__(self):
                self.calls = 0
            def generate(self, messages, *, tools=None, options=None):
                self.calls += 1
                return ModelResponse(
                    content="# Informe\n\n## Herramientas utilizadas\n- wifi.scan\n- network.dns",
                    provider=self.provider, model=self.model,
                )

        gateway = RepeatedWeakGateway()
        executor = ToolEnabledAgentExecutor(
            "wifi-auditor", gateway, ToolRuntime(ToolRegistry()),
            max_model_turns=2,
            final_response_validator=lambda content, task, step, evidence: (
                False, "missing_diagnostic_analysis"
            ),
        )
        result = executor.execute(
            {"objective": "Diagnosticar la red", "scope": {}, "constraints": []},
            {"id": "diagnose", "description": "Analizar evidencias"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "invalid_final_response")
        self.assertEqual(result["validation_reason"], "missing_diagnostic_analysis")
        self.assertEqual(gateway.calls, 2)

    def test_report_validator_exception_fails_closed(self):
        class FinalTextGateway:
            provider = "fake"
            model = "validator-exception"
            def generate(self, messages, *, tools=None, options=None):
                return ModelResponse(content="A substantive report.", provider=self.provider, model=self.model)

        executor = ToolEnabledAgentExecutor(
            "researcher", FinalTextGateway(), ToolRuntime(ToolRegistry()),
            max_model_turns=1,
            final_response_validator=lambda content, task, step, evidence: 1 / 0,
        )
        result = executor.execute(
            {"objective": "Report findings", "scope": {}, "constraints": []},
            {"id": "report", "description": "Write report"},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "invalid_final_response")
        self.assertEqual(result["validation_reason"], "validator_error")


    def test_wifi_report_contract_accepts_evidence_based_diagnostic(self):
        report = """# Diagnóstico de red Wi-Fi

## Hechos
La interfaz inalámbrica mantiene un enlace activo y la señal observada debe interpretarse según su RSSI en dBm. La información de conectividad procede de las herramientas locales ejecutadas.

## Hallazgos
La dirección IP local y las rutas disponibles permiten revisar el direccionamiento y el camino de salida. La configuración DNS informa qué resolvedores se han configurado, pero no demuestra por sí sola que la resolución funcione.

## Incertidumbres
No se ejecutaron pruebas de latencia, pérdida de paquetes ni resolución DNS activa. Por tanto, no se puede atribuir una degradación de Internet únicamente a estos datos.

## Recomendaciones
Realizar pruebas controladas de conectividad, comprobar el gateway y verificar la resolución de nombres. Comparar la señal y el enlace en distintos puntos antes de cambiar la configuración.
"""
        accepted, reason = validate_wifi_diagnostic_report(report, {}, {}, [])
        self.assertTrue(accepted)
        self.assertEqual(reason, "wifi_diagnostic_report_accepted")

    def test_wifi_report_contract_rejects_tool_inventory(self):
        report = """# Informe
## Herramientas utilizadas
- wifi.scan
- wifi.interfaces
- wifi.current_link
- network.addresses
- network.routes
- network.dns
"""
        accepted, reason = validate_wifi_diagnostic_report(report, {}, {}, [])
        self.assertFalse(accepted)
        self.assertEqual(reason, "report_too_short")


if __name__ == "__main__":
    unittest.main()
