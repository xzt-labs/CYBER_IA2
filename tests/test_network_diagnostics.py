"""Tests for fixed-command, bounded network diagnostic tools."""
import subprocess
import sys
import unittest
import threading
import time
import tempfile
from pathlib import Path
import hashlib
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from agent_executor import ToolEnabledAgentExecutor
from model_gateway import ModelResponse, ToolCall

from network_diagnostics import (
    MAX_OUTPUT_CHARS,
    _bounded_process,
    SNAPSHOT_COMMANDS,
    register_network_diagnostic_tools,
)
from tool_runtime import (ToolApprovalGrant, ToolApprovalRequired, ToolExecutionCancelled,
                          ToolExecutionContext, ToolPermissionError, ToolRegistry, ToolRuntime)


class FakeCompleted:
    def __init__(self, argv, returncode=0, stdout="", stderr=""):
        self.args = argv
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _connectivity_grant():
    return ToolApprovalGrant(
        grant_id="network-connectivity-fixture", issuer_id="test-operator",
        agent_id="network-auditor", tool_name="network.connectivity",
        arguments_sha256=hashlib.sha256(b"{}").hexdigest(),
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
        signature="fixture-signed-approval",
    )


class NetworkDiagnosticTests(unittest.TestCase):
    def test_snapshot_runs_only_fixed_commands_without_shell(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append((argv, kwargs))
            return FakeCompleted(argv, stdout="fixture output")

        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"}, runner=runner)
        result = ToolRuntime(registry).invoke("network-auditor", "network.snapshot", {})

        self.assertEqual(result["scope"], "local_read_only")
        self.assertEqual(set(result["checks"]), set(SNAPSHOT_COMMANDS))
        self.assertEqual([call[0] for call in calls], list(SNAPSHOT_COMMANDS.values()))
        for _argv, kwargs in calls:
            self.assertIs(kwargs["shell"], False)
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(kwargs["timeout"], 8)

    def test_snapshot_reports_missing_commands_and_timeouts_explicitly(self):
        outcomes = iter([FileNotFoundError(), subprocess.TimeoutExpired("ip", 8)])

        def runner(_argv, **_kwargs):
            try:
                error = next(outcomes)
            except StopIteration:
                return FakeCompleted([], stdout="available")
            raise error

        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"}, runner=runner)
        result = ToolRuntime(registry).invoke("network-auditor", "network.snapshot", {})
        statuses = [item["status"] for item in result["checks"].values()]
        self.assertEqual(statuses[:2], ["unavailable", "timeout"])
        self.assertTrue(all(status == "ok" for status in statuses[2:]))

    def test_snapshot_bounds_command_output(self):
        def runner(argv, **_kwargs):
            return FakeCompleted(argv, stdout="x" * (MAX_OUTPUT_CHARS + 20))

        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"}, runner=runner)
        result = ToolRuntime(registry).invoke("network-auditor", "network.snapshot", {})
        first = next(iter(result["checks"].values()))
        self.assertEqual(len(first["stdout"]), MAX_OUTPUT_CHARS)
        self.assertTrue(first["truncated"])

    def test_external_probes_are_not_registered_by_default(self):
        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"})
        self.assertEqual(
            [item["name"] for item in registry.discover("network-auditor")],
            ["network.snapshot"],
        )

    def test_external_probes_require_approval_and_use_fixed_targets(self):
        calls = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            if argv == ["ip", "route", "show", "default"]:
                return FakeCompleted(argv, stdout="default via 192.0.2.1 dev wlan0\n")
            return FakeCompleted(argv, stdout="ok")

        registry = ToolRegistry()
        register_network_diagnostic_tools(
            registry, {"network-auditor"}, include_external_probes=True, runner=runner
        )
        runtime = ToolRuntime(registry, approval_verifier=lambda grant: grant.signature == "fixture-signed-approval")
        with self.assertRaises(ToolApprovalRequired):
            runtime.invoke("network-auditor", "network.connectivity", {})
        self.assertEqual(calls, [])

        result = runtime.invoke(
            "network-auditor", "network.connectivity", {}, approval_grant=_connectivity_grant()
        )
        self.assertEqual(result["scope"], "fixed_external_targets_only")
        self.assertIn(["ping", "-c", "3", "-W", "2", "192.0.2.1"], calls)
        self.assertIn(["ping", "-c", "3", "-W", "2", "1.1.1.1"], calls)
        self.assertIn(["dig", "+time=3", "+tries=1", "example.com"], calls)
        self.assertIn("https://example.com", calls[-1][-1])
        self.assertTrue(all(isinstance(argv, list) for argv in calls))

    def test_invalid_gateway_is_never_passed_to_ping(self):
        calls = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            if argv == ["ip", "route", "show", "default"]:
                return FakeCompleted(argv, stdout="default via --bad-option dev wlan0\n")
            return FakeCompleted(argv, stdout="ok")

        registry = ToolRegistry()
        register_network_diagnostic_tools(
            registry, {"network-auditor"}, include_external_probes=True, runner=runner
        )
        runtime = ToolRuntime(registry, approval_verifier=lambda grant: grant.signature == "fixture-signed-approval")
        result = runtime.invoke(
            "network-auditor", "network.connectivity", {}, approval_grant=_connectivity_grant()
        )
        self.assertEqual(result["checks"]["gateway_ping"]["status"], "skipped")
        self.assertNotIn(["ping", "-c", "3", "-W", "2", "--bad-option"], calls)

    def test_tools_are_restricted_to_designated_agents(self):
        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"})
        with self.assertRaises(ToolPermissionError):
            ToolRuntime(registry).invoke("other-agent", "network.snapshot", {})

    def test_invalid_agent_allowlist_is_rejected(self):
        with self.assertRaises(ValueError):
            register_network_diagnostic_tools(ToolRegistry(), set())


    def test_production_capture_is_bounded_while_draining_large_output(self):
        command = [
            "python", "-c",
            "import sys; sys.stdout.write('x' * 1000000); sys.stderr.write('y' * 1000000)",
        ]
        with patch("network_diagnostics._resolve_executable", return_value=sys.executable):
            result = _bounded_process(command, timeout=5)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["stdout"]), MAX_OUTPUT_CHARS)
        self.assertEqual(len(result["stderr"]), MAX_OUTPUT_CHARS)
        self.assertTrue(result["truncated"])


    def test_network_snapshot_checks_cancellation_between_commands(self):
        calls = []
        cancelled = threading.Event()

        def runner(argv, **_kwargs):
            calls.append(argv)
            cancelled.set()
            return FakeCompleted(argv, stdout="fixture")

        registry = ToolRegistry()
        register_network_diagnostic_tools(registry, {"network-auditor"}, runner=runner)
        spec = registry.get("network.snapshot")
        self.assertTrue(spec.supports_cancellation)
        with self.assertRaises(ToolExecutionCancelled):
            ToolRuntime(registry).invoke(
                "network-auditor", "network.snapshot", {},
                cancellation_event=cancelled,
            )
        self.assertEqual(len(calls), 1)

    def test_production_child_is_terminated_when_cancelled(self):
        cancelled = threading.Event()
        context = ToolExecutionContext(cancellation_event=cancelled)
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "child-finished"
            command = [
                "python", "-c",
                "import time; time.sleep(0.6); open(%r, 'w').write('alive')" % str(marker),
            ]

            def cancel_soon():
                time.sleep(0.1)
                cancelled.set()

            worker = threading.Thread(target=cancel_soon)
            worker.start()
            started = time.monotonic()
            with patch("network_diagnostics._resolve_executable", return_value=sys.executable):
                with self.assertRaises(ToolExecutionCancelled):
                    _bounded_process(command, timeout=5, context=context)
            worker.join(timeout=1)
            self.assertFalse(worker.is_alive())
            self.assertLess(time.monotonic() - started, 1.5)
            time.sleep(0.7)
            self.assertFalse(marker.exists(), "cancelled child continued running after invoke returned")

    def test_real_executor_discovers_invokes_and_returns_snapshot_to_model(self):
        calls = []

        def runner(argv, **_kwargs):
            calls.append(argv)
            if argv == SNAPSHOT_COMMANDS["interfaces"]:
                return FakeCompleted(argv, stdout="lo UNKNOWN loopback")
            return FakeCompleted(argv, stdout="fixture-" + argv[0])

        class SnapshotGateway:
            provider = "fixture"
            model = "snapshot-integration"

            def __init__(self):
                self.turn = 0
                self.first_turn_tools = None
                self.received_snapshot = False

            def generate(self, messages, *, tools=None, options=None):
                self.turn += 1
                if self.turn == 1:
                    self.first_turn_tools = tools
                    return ModelResponse(
                        tool_calls=(ToolCall("snapshot-call-1", "network.snapshot", {}),),
                        provider=self.provider, model=self.model,
                    )
                tool_messages = [item for item in messages if item.get("role") == "tool"]
                self.received_snapshot = bool(
                    tool_messages
                    and '"scope": "local_read_only"' in tool_messages[-1]["content"]
                    and "lo UNKNOWN loopback" in tool_messages[-1]["content"]
                )
                return ModelResponse(
                    content="Snapshot received: loopback interface observed.",
                    provider=self.provider, model=self.model,
                )

        registry = ToolRegistry()
        register_network_diagnostic_tools(
            registry, {"network-auditor"}, runner=runner,
        )
        gateway = SnapshotGateway()
        executor = ToolEnabledAgentExecutor(
            "network-auditor", gateway, ToolRuntime(registry),
            max_model_turns=3, max_tool_calls=2,
        )
        result = executor.execute(
            {"objective": "Inspect local network state", "scope": {},
             "constraints": ["Read-only local diagnostics; no external probes"]},
            {"id": "snapshot", "description": "Collect a local network snapshot"},
        )

        self.assertEqual(result["status"], "completed")
        self.assertIn("loopback interface observed", result["output"])
        self.assertEqual(
            [item["function"]["name"] for item in gateway.first_turn_tools],
            ["network.snapshot"],
        )
        self.assertEqual(calls, list(SNAPSHOT_COMMANDS.values()))
        self.assertTrue(gateway.received_snapshot)


if __name__ == "__main__":
    unittest.main()
