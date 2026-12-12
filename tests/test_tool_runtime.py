import unittest

from tool_runtime import (
    ToolApprovalRequired, ToolInputError, ToolPermissionError, ToolRegistry,
    ToolRuntime, ToolSpec,
)


class ToolRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.calls = []
        self.registry.register(ToolSpec(
            name="notes.search", description="Search approved notes.",
            input_schema={"type": "object", "properties": {"query": {"type": "string", "minLength": 1}},
                          "required": ["query"], "additionalProperties": False},
            output_schema={"type": "object", "required": ["items"]},
            handler=lambda args: self.calls.append(args) or {"items": ["one"]},
            allowed_agents=frozenset({"researcher"}),
        ))
        self.runtime = ToolRuntime(self.registry)

    def test_discovery_is_agent_scoped(self):
        self.assertEqual([x["name"] for x in self.registry.discover("researcher")], ["notes.search"])
        self.assertEqual(self.registry.discover("writer"), [])

    def test_authorized_call(self):
        self.assertEqual(self.runtime.invoke("researcher", "notes.search", {"query": "x"}), {"items": ["one"]})
        self.assertEqual(len(self.calls), 1)

    def test_denies_wrong_agent(self):
        with self.assertRaises(ToolPermissionError):
            self.runtime.invoke("writer", "notes.search", {"query": "x"})
        self.assertEqual(self.calls, [])

    def test_validates_arguments_before_handler(self):
        with self.assertRaises(ToolInputError):
            self.runtime.invoke("researcher", "notes.search", {"query": ""})
        self.assertEqual(self.calls, [])
        with self.assertRaises(ToolInputError):
            self.runtime.invoke("researcher", "notes.search", {"query": "x", "extra": True})

    def test_approval_gate(self):
        self.registry.register(ToolSpec(
            name="system.deploy", description="Deploy a release.",
            input_schema={"type": "object"}, handler=lambda _: {"ok": True},
            approval_required=True, approval_reason="Human release approval",
            risk="critical",
        ))
        with self.assertRaises(ToolApprovalRequired):
            self.runtime.invoke("researcher", "system.deploy", {})
        self.assertEqual(self.runtime.invoke("researcher", "system.deploy", {}, approval_granted=True), {"ok": True})

    def test_disabled_tool_is_not_discovered_or_invokable(self):
        self.registry.register(ToolSpec(
            name="notes.hidden", description="Disabled.", input_schema={"type": "object"},
            handler=lambda _: {}, enabled=False,
        ))
        self.assertNotIn("notes.hidden", [x["name"] for x in self.registry.discover("researcher")])
        with self.assertRaises(ToolPermissionError):
            self.runtime.invoke("researcher", "notes.hidden", {})

    def test_handler_exception_is_normalized(self):
        self.registry.register(ToolSpec(
            name="broken.call", description="Broken.", input_schema={"type": "object"},
            handler=lambda _: 1 / 0,
        ))
        from tool_runtime import ToolExecutionError
        with self.assertRaises(ToolExecutionError):
            self.runtime.invoke("researcher", "broken.call", {})


if __name__ == "__main__":
    unittest.main()
