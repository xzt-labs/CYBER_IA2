import unittest
import hashlib
from datetime import datetime, timedelta, timezone

from tool_runtime import (
    ToolApprovalGrant, ToolApprovalRequired, ToolInputError, ToolPermissionError, ToolRegistry,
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
        arguments = {}
        grant = ToolApprovalGrant(
            grant_id="grant-001", issuer_id="operator-service",
            agent_id="researcher", tool_name="system.deploy",
            arguments_sha256=hashlib.sha256(b"{}").hexdigest(),
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            signature="fixture-signature",
        )
        approved_runtime = ToolRuntime(
            self.registry, approval_verifier=lambda item: item.signature == "fixture-signature"
        )
        self.assertEqual(
            approved_runtime.invoke("researcher", "system.deploy", arguments,
                                    approval_grant=grant),
            {"ok": True},
        )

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


    def test_approval_requires_bound_non_replayed_grant(self):
        self.registry.register(ToolSpec(
            name="system.deploy", description="Deploy.",
            input_schema={"type": "object"}, handler=lambda _: {"ok": True},
            approval_required=True,
        ))
        for invalid in ("yes", 1, [], object(), True):
            with self.subTest(invalid_type=type(invalid).__name__):
                with self.assertRaises(ToolApprovalRequired):
                    self.runtime.invoke("researcher", "system.deploy", {}, approval_grant=invalid)
        arguments = {}
        grant = ToolApprovalGrant(
            grant_id="grant-once", issuer_id="operator-service",
            agent_id="researcher", tool_name="system.deploy",
            arguments_sha256=hashlib.sha256(b"{}").hexdigest(),
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            signature="signed",
        )
        used = set()
        def verify_once(item):
            if item.grant_id in used:
                return False
            used.add(item.grant_id)
            return item.signature == "signed"
        approved_runtime = ToolRuntime(self.registry, approval_verifier=verify_once)
        self.assertEqual(approved_runtime.invoke(
            "researcher", "system.deploy", arguments, approval_grant=grant
        ), {"ok": True})
        with self.assertRaises(ToolPermissionError):
            approved_runtime.invoke(
                "researcher", "system.deploy", arguments, approval_grant=grant
            )

    def test_approval_grant_is_bound_to_exact_arguments_and_identity(self):
        self.registry.register(ToolSpec(
            name="system.deploy", description="Deploy.",
            input_schema={"type": "object"}, handler=lambda _: {"ok": True},
            approval_required=True,
        ))
        grant = ToolApprovalGrant(
            grant_id="grant-bound", issuer_id="operator-service",
            agent_id="researcher", tool_name="system.deploy",
            arguments_sha256=hashlib.sha256(b'{"target":"prod"}').hexdigest(),
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
            signature="signed",
        )
        verifier_calls = []
        runtime = ToolRuntime(
            self.registry, approval_verifier=lambda item: verifier_calls.append(item) or True
        )
        with self.assertRaises(ToolPermissionError):
            runtime.invoke("researcher", "system.deploy", {"target": "staging"},
                           approval_grant=grant)
        with self.assertRaises(ToolPermissionError):
            runtime.invoke("other-agent", "system.deploy", {"target": "prod"},
                           approval_grant=grant)
        self.assertEqual(verifier_calls, [])


    def test_tool_spec_rejects_truthy_non_boolean_policy_flags(self):
        for field in ("enabled", "approval_required"):
            for invalid in ("false", 1, [], None):
                kwargs = {
                    "name": "policy.invalid", "description": "Invalid policy.",
                    "input_schema": {"type": "object"}, "handler": lambda _: {},
                    field: invalid,
                }
                with self.subTest(field=field, invalid=repr(invalid)):
                    with self.assertRaises(ValueError):
                        ToolSpec(**kwargs)

    def test_registry_detaches_policy_from_original_spec_and_get_results(self):
        schema = {"type": "object", "properties": {"query": {"type": "string"}}}
        agents = {"researcher"}
        spec = ToolSpec(
            name="notes.mutable", description="Detached policy.",
            input_schema=schema, handler=lambda _: {"ok": True},
            allowed_agents=agents,
        )
        registry = ToolRegistry()
        registry.register(spec)
        schema["properties"]["query"]["type"] = "integer"
        agents.add("attacker")
        fetched = registry.get("notes.mutable")
        fetched.input_schema["properties"]["query"]["type"] = "integer"
        self.assertEqual(registry.get("notes.mutable").input_schema["properties"]["query"]["type"], "string")
        self.assertEqual(registry.discover("attacker"), [])
        self.assertEqual(registry.discover("researcher")[0]["name"], "notes.mutable")


if __name__ == "__main__":
    unittest.main()
