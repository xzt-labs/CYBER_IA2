import unittest

from agent_router import AgentRoutingError, RoleBasedStepExecutor
from capability_contract import AgentCapabilityManifest, CapabilityEvidence


class FakeExecutor:
    provider = "test-provider"
    model = "test-model"

    def __init__(self, status="completed"):
        self.status = status
        self.calls = []

    def execute(self, task, step):
        self.calls.append(step["id"])
        return {"status": self.status, "output": step["id"], "evidence_refs": []}


class RoleBasedStepExecutorTests(unittest.TestCase):
    def test_dispatches_only_to_matching_role(self):
        planner = FakeExecutor()
        coder = FakeExecutor()
        router = RoleBasedStepExecutor({"planner": planner, "coder": coder})
        result = router.execute({}, {"id": "s1", "agent_role": "coder"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["agent_role"], "coder")
        self.assertEqual(coder.calls, ["s1"])
        self.assertEqual(planner.calls, [])

    def test_unknown_role_fails_closed_without_fallback(self):
        default = FakeExecutor()
        router = RoleBasedStepExecutor({"default": default})
        result = router.execute({}, {"id": "s1", "agent_role": "unknown"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unconfigured_agent_role")
        self.assertEqual(default.calls, [])

    def test_missing_role_requires_explicit_default(self):
        router = RoleBasedStepExecutor({"worker": FakeExecutor()})
        result = router.execute({}, {"id": "s1"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unconfigured_agent_role")

    def test_explicit_default_role_supports_legacy_steps(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor({"worker": worker}, default_role="worker")
        result = router.execute({}, {"id": "s1"})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(worker.calls, ["s1"])

    def test_rejects_invalid_executor_mapping(self):
        with self.assertRaises(AgentRoutingError):
            RoleBasedStepExecutor({})
        with self.assertRaises(AgentRoutingError):
            RoleBasedStepExecutor({"worker": object()})

    def test_all_required_capabilities_enabled_dispatches(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor(
            {"worker": worker},
            capabilities_by_role={"worker": ["workspace.read_files", "evidence.structured_claims"]},
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "required_capabilities": ["workspace.read_files", "evidence.structured_claims"],
        })
        self.assertEqual(result["status"], "completed")
        self.assertEqual(worker.calls, ["s1"])

    def test_missing_capability_blocks_before_executor_call(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor(
            {"worker": worker}, capabilities_by_role={"worker": ["workspace.read_files"]}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "required_capabilities": ["workspace.read_files", "network.diagnostics"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "missing_agent_capabilities")
        self.assertEqual(result["missing_capabilities"], ["network.diagnostics"])
        self.assertEqual(worker.calls, [])

    def test_missing_capability_profile_blocks_but_empty_requirements_remain_compatible(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor({"worker": worker})
        unknown = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "required_capabilities": ["workspace.read_files"],
        })
        self.assertEqual(unknown["status"], "blocked")
        self.assertEqual(unknown["reason"], "unknown_agent_capabilities")
        self.assertEqual(worker.calls, [])

        legacy = router.execute({}, {
            "id": "s2", "agent_role": "worker", "required_capabilities": [],
        })
        self.assertEqual(legacy["status"], "completed")
        self.assertEqual(worker.calls, ["s2"])

    def test_unknown_required_capability_is_not_assumed_available(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor(
            {"worker": worker}, capabilities_by_role={"worker": ["workspace.read_files"]}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "required_capabilities": ["future.unregistered_capability"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "missing_agent_capabilities")
        self.assertEqual(worker.calls, [])

    def test_manifest_satisfied_requirements_dispatch(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent",
            provider=worker.provider,
            model=worker.model,
            functional_capabilities=("task.execute",),
            model_capabilities=("json_mode",),
            enabled_tools=("workspace.read",),
        )
        router = RoleBasedStepExecutor(
            {"worker": worker},
            capability_manifests_by_role={"worker": manifest},
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": [
                "agent.task.execute", "model.json_mode", "tool.workspace.read",
            ],
        })
        self.assertEqual(result["status"], "completed")
        self.assertEqual(worker.calls, ["s1"])

    def test_manifest_missing_capability_blocks_before_executor_call(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent", provider=worker.provider, model=worker.model,
            functional_capabilities=("task.execute",),
        )
        router = RoleBasedStepExecutor(
            {"worker": worker}, capability_manifests_by_role={"worker": manifest}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": ["agent.network.probe"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "capability_requirements_incompatible")
        self.assertEqual(result["capability_compatibility"]["missing"], ["agent.network.probe"])
        self.assertEqual(worker.calls, [])

    def test_manifest_indeterminate_competence_blocks_before_executor_call(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent", provider=worker.provider, model=worker.model,
        )
        router = RoleBasedStepExecutor(
            {"worker": worker}, capability_manifests_by_role={"worker": manifest}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": ["competence.python.debugging"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "capability_requirements_indeterminate")
        self.assertEqual(worker.calls, [])

    def test_manifest_identity_must_match_executor_provider_and_model(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent", provider="other-provider", model=worker.model,
        )
        with self.assertRaisesRegex(AgentRoutingError, "identity does not match"):
            RoleBasedStepExecutor(
                {"worker": worker}, capability_manifests_by_role={"worker": manifest}
            )

    def test_namespaced_requirements_without_manifest_fail_closed(self):
        worker = FakeExecutor()
        router = RoleBasedStepExecutor(
            {"worker": worker}, capabilities_by_role={"worker": ["agent.task.execute"]}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": ["agent.task.execute"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unknown_agent_capability_manifest")
        self.assertEqual(worker.calls, [])

    def test_dispatch_rechecks_manifest_identity_after_executor_model_switch(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent", provider=worker.provider, model=worker.model,
            functional_capabilities=("task.execute",),
        )
        router = RoleBasedStepExecutor(
            {"worker": worker}, capability_manifests_by_role={"worker": manifest}
        )
        worker.model = "replacement-model"
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": ["agent.task.execute"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "capability_manifest_identity_mismatch")
        self.assertEqual(worker.calls, [])

    def test_malformed_manifest_requirements_fail_closed(self):
        worker = FakeExecutor()
        manifest = AgentCapabilityManifest(
            agent_id="worker-agent", provider=worker.provider, model=worker.model,
        )
        router = RoleBasedStepExecutor(
            {"worker": worker}, capability_manifests_by_role={"worker": manifest}
        )
        result = router.execute({}, {
            "id": "s1", "agent_role": "worker",
            "capability_requirements": ["agent. bad"],
        })
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "invalid_capability_requirements")
        self.assertEqual(worker.calls, [])

    def test_rejects_malformed_capability_profile(self):
        worker = FakeExecutor()
        for profile in (
            {"worker": "workspace.read_files"},
            {"worker": ["workspace.read_files", "workspace.read_files"]},
            {"worker": [" "]},
            {"unknown-role": ["workspace.read_files"]},
        ):
            with self.subTest(profile=profile):
                with self.assertRaises(AgentRoutingError):
                    RoleBasedStepExecutor({"worker": worker}, capabilities_by_role=profile)


if __name__ == "__main__":
    unittest.main()
