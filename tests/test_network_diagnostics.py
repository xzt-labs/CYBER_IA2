"""Tests for fixed-command, bounded network diagnostic tools."""
import subprocess
import unittest

from network_diagnostics import (
    MAX_OUTPUT_CHARS,
    SNAPSHOT_COMMANDS,
    register_network_diagnostic_tools,
)
from tool_runtime import ToolApprovalRequired, ToolPermissionError, ToolRegistry, ToolRuntime


class FakeCompleted:
    def __init__(self, argv, returncode=0, stdout="", stderr=""):
        self.args = argv
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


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
        runtime = ToolRuntime(registry)
        with self.assertRaises(ToolApprovalRequired):
            runtime.invoke("network-auditor", "network.connectivity", {})
        self.assertEqual(calls, [])

        result = runtime.invoke(
            "network-auditor", "network.connectivity", {}, approval_granted=True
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
        result = ToolRuntime(registry).invoke(
            "network-auditor", "network.connectivity", {}, approval_granted=True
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


if __name__ == "__main__":
    unittest.main()
