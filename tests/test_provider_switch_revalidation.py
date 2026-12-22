"""Regression tests for capability revalidation when resuming on a new provider."""
import tempfile
import unittest
from pathlib import Path

from task_contract import create_task, load_task_checkpoint
from task_orchestrator import OrchestrationError, resume_task, run_task
from agent_router import AgentRoutingError, RoleBasedStepExecutor
from capability_contract import AgentCapabilityManifest
from execution_attempt_budget import ExecutionAttemptBudget
from task_supervisor import SupervisedStepExecutor


class FakeExecutor:
    def __init__(self, provider, model, responses):
        self.provider = provider
        self.model = model
        self.responses = list(responses)
        self.calls = []
        self.resume_validation_calls = []

    def validate_resume(self, task, previous_identity, current_identity):
        self.resume_validation_calls.append(
            (task["task_id"], dict(previous_identity), dict(current_identity))
        )
        return {"status": "compatible", "checked_pending_steps": list(task["pending_steps"])}

    def execute(self, task, step):
        self.calls.append(step["id"])
        return self.responses.pop(0)


class ProviderSwitchRevalidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "checkpoints"

    def make_task(self):
        return create_task(
            "provider-switch-001",
            "Preserve task state while changing provider",
            plan=[
                {"id": "inspect", "capability_requirements": ["model.text_generation"]},
                {"id": "verify", "capability_requirements": ["model.structured_output"]},
            ],
        )

    def test_provider_switch_requires_explicit_capability_revalidation(self):
        first = FakeExecutor("provider-a", "model-a", [
            {"status": "completed", "output": "inspection retained"},
        ])
        partial = run_task(
            self.make_task(), first, checkpoint_root=self.root, max_steps=1,
        )
        self.assertEqual(partial["completed_steps"], ["inspect"])
        self.assertEqual(partial["pending_steps"], ["verify"])

        second = FakeExecutor("provider-b", "model-b", [
            {"status": "completed", "output": "verified by replacement"},
        ])
        final = resume_task(
            "provider-switch-001", second, checkpoint_root=self.root,
        )

        self.assertEqual(len(second.resume_validation_calls), 1)
        task_id, previous, current = second.resume_validation_calls[0]
        self.assertEqual(task_id, "provider-switch-001")
        self.assertEqual(previous, {"provider": "provider-a", "model": "model-a"})
        self.assertEqual(current, {"provider": "provider-b", "model": "model-b"})
        self.assertEqual(final["completed_steps"], ["inspect", "verify"])
        self.assertEqual(final["results"]["inspect"]["output"], "inspection retained")
        self.assertEqual(second.calls, ["verify"])

    def test_router_revalidates_every_pending_step_against_replacement_manifest(self):
        class Specialist:
            provider = "provider-b"
            model = "model-b"

            def execute(self, task, step):
                raise AssertionError("validation must not dispatch a task")

        manifest = AgentCapabilityManifest(
            agent_id="worker-b", provider="provider-b", model="model-b",
            model_capabilities=("text_generation", "structured_output"),
        )
        router = RoleBasedStepExecutor(
            {"worker": Specialist()}, default_role="worker",
            capability_manifests_by_role={"worker": manifest},
        )
        task = {
            "pending_steps": ["verify"],
            "plan": [{
                "id": "verify",
                "capability_requirements": [
                    "model.text_generation", "model.structured_output",
                ],
            }],
        }
        result = router.validate_resume(
            task,
            {"provider": "provider-a", "model": "model-a"},
            {"provider": "provider-b", "model": "model-b"},
        )
        self.assertEqual(result, {
            "status": "compatible", "checked_pending_steps": ["verify"],
        })

    def test_router_blocks_replacement_without_fresh_required_capabilities(self):
        class Specialist:
            provider = "provider-b"
            model = "model-b"

            def execute(self, task, step):
                raise AssertionError("validation must not dispatch a task")

        manifest = AgentCapabilityManifest(
            agent_id="worker-b", provider="provider-b", model="model-b",
            model_capabilities=("text_generation",),
        )
        router = RoleBasedStepExecutor(
            {"worker": Specialist()}, default_role="worker",
            capability_manifests_by_role={"worker": manifest},
        )
        task = {
            "pending_steps": ["verify"],
            "plan": [{
                "id": "verify",
                "capability_requirements": ["model.structured_output"],
            }],
        }
        with self.assertRaises(AgentRoutingError):
            router.validate_resume(
                task,
                {"provider": "provider-a", "model": "model-a"},
                {"provider": "provider-b", "model": "model-b"},
            )

    def test_router_blocks_provider_switch_when_pending_step_has_no_manifest_requirements(self):
        class Specialist:
            provider = "provider-b"
            model = "model-b"

            def execute(self, task, step):
                raise AssertionError("validation must not dispatch a task")

        manifest = AgentCapabilityManifest(
            agent_id="worker-b", provider="provider-b", model="model-b",
            model_capabilities=("text_generation",),
        )
        router = RoleBasedStepExecutor(
            {"worker": Specialist()}, default_role="worker",
            capability_manifests_by_role={"worker": manifest},
        )
        task = {
            "pending_steps": ["verify"],
            "plan": [{"id": "verify", "required_capabilities": ["task.execute"]}],
        }
        with self.assertRaises(AgentRoutingError):
            router.validate_resume(
                task,
                {"provider": "provider-a", "model": "model-a"},
                {"provider": "provider-b", "model": "model-b"},
            )

    def test_provider_switch_without_revalidation_adapter_fails_closed(self):
        class UnvalidatedExecutor:
            provider = "provider-b"
            model = "model-b"

            def __init__(self):
                self.calls = []

            def execute(self, task, step):
                self.calls.append(step["id"])
                return {"status": "completed"}

        first = FakeExecutor("provider-a", "model-a", [
            {"status": "completed", "output": "inspection retained"},
        ])
        run_task(self.make_task(), first, checkpoint_root=self.root, max_steps=1)

        replacement = UnvalidatedExecutor()
        with self.assertRaisesRegex(OrchestrationError, "capability revalidation"):
            resume_task("provider-switch-001", replacement, checkpoint_root=self.root)

        self.assertEqual(replacement.calls, [])
        restored = load_task_checkpoint("provider-switch-001", root=self.root)["task"]
        self.assertEqual(restored["execution"], {"provider": "provider-a", "model": "model-a"})
        self.assertEqual(restored["completed_steps"], ["inspect"])
        self.assertEqual(restored["pending_steps"], ["verify"])


    def _wrapped_router(self, specialists, manifests, default_role=None):
        router = RoleBasedStepExecutor(
            specialists, default_role=default_role,
            capability_manifests_by_role=manifests,
        )
        supervised = SupervisedStepExecutor(
            router, max_attempts=1, require_acceptance=False,
        )
        return ExecutionAttemptBudget(supervised, max_attempts=8)

    def test_wrapped_router_integrates_role_identity_switch_and_compatible_replacement(self):
        class Specialist:
            def __init__(self, provider, model, output):
                self.provider, self.model, self.output = provider, model, output
                self.calls = []

            def execute(self, task, step):
                self.calls.append(step["id"])
                return {"status": "completed", "output": self.output}

        def manifest(provider, model):
            return AgentCapabilityManifest(
                agent_id="worker", provider=provider, model=model,
                model_capabilities=("text_generation",),
            )

        first_specialist = Specialist("provider-a", "model-a", "first step")
        first = self._wrapped_router(
            {"worker": first_specialist}, {"worker": manifest("provider-a", "model-a")},
            default_role="worker",
        )
        task = create_task(
            "role-switch-compatible", "Test wrapped role identity replacement",
            plan=[
                {"id": "inspect", "agent_role": "worker",
                 "capability_requirements": ["model.text_generation"]},
                {"id": "verify", "agent_role": "worker",
                 "capability_requirements": ["model.text_generation"]},
            ],
        )
        partial = run_task(task, first, checkpoint_root=self.root, max_steps=1)
        self.assertEqual(partial["completed_steps"], ["inspect"])
        self.assertEqual(
            partial["execution"]["role_identities"]["worker"],
            {"provider": "provider-a", "model": "model-a"},
        )

        replacement_specialist = Specialist("provider-b", "model-b", "replacement verified")
        replacement = self._wrapped_router(
            {"worker": replacement_specialist},
            {"worker": manifest("provider-b", "model-b")},
            default_role="worker",
        )
        final = resume_task(
            "role-switch-compatible", replacement, checkpoint_root=self.root,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(replacement_specialist.calls, ["verify"])
        self.assertEqual(
            final["execution"]["role_identities"]["worker"],
            {"provider": "provider-b", "model": "model-b"},
        )
        self.assertEqual(final["results"]["inspect"]["output"], "first step")

    def test_wrapped_router_validates_all_changed_pending_roles_before_any_dispatch(self):
        class Specialist:
            def __init__(self, provider, model):
                self.provider, self.model = provider, model
                self.calls = []

            def execute(self, task, step):
                self.calls.append(step["id"])
                return {"status": "completed", "output": step["id"]}

        def manifest(role, provider, model, capabilities):
            return AgentCapabilityManifest(
                agent_id=role, provider=provider, model=model,
                model_capabilities=tuple(capabilities),
            )

        initial = {
            role: Specialist("provider-a", "model-a")
            for role in ("alpha", "beta", "gamma")
        }
        initial_manifests = {
            role: manifest(role, "provider-a", "model-a", ("text_generation",))
            for role in initial
        }
        first = self._wrapped_router(initial, initial_manifests, default_role="alpha")
        task = create_task(
            "role-switch-multi-role", "Validate every pending role before dispatch",
            plan=[
                {"id": "done", "agent_role": "alpha",
                 "capability_requirements": ["model.text_generation"]},
                {"id": "pending-beta", "agent_role": "beta",
                 "capability_requirements": ["model.text_generation"]},
                {"id": "pending-gamma", "agent_role": "gamma",
                 "capability_requirements": ["model.text_generation"]},
            ],
        )
        run_task(task, first, checkpoint_root=self.root, max_steps=1)
        before = load_task_checkpoint("role-switch-multi-role", root=self.root)["task"]

        replacements = {
            role: Specialist("provider-b", "model-b")
            for role in ("alpha", "beta", "gamma")
        }
        replacement_manifests = {
            "alpha": manifest("alpha", "provider-b", "model-b", ("text_generation",)),
            "beta": manifest("beta", "provider-b", "model-b", ("text_generation",)),
            "gamma": manifest("gamma", "provider-b", "model-b", ("tool_calling",)),
        }
        replacement = self._wrapped_router(
            replacements, replacement_manifests, default_role="alpha",
        )
        with self.assertRaises(OrchestrationError):
            resume_task("role-switch-multi-role", replacement, checkpoint_root=self.root)

        self.assertEqual(replacements["beta"].calls, [])
        self.assertEqual(replacements["gamma"].calls, [])
        after = load_task_checkpoint("role-switch-multi-role", root=self.root)["task"]
        self.assertEqual(after["execution"], before["execution"])
        self.assertEqual(after["completed_steps"], ["done"])
        self.assertEqual(after["pending_steps"], ["pending-beta", "pending-gamma"])

    def test_legacy_multirole_checkpoint_with_completed_work_fails_closed(self):
        class Specialist:
            provider = "provider-b"
            model = "model-b"
            def __init__(self):
                self.calls = []
            def execute(self, task, step):
                self.calls.append(step["id"])
                return {"status": "completed"}

        specialist = Specialist()
        router = self._wrapped_router(
            {"worker": specialist},
            {"worker": AgentCapabilityManifest(
                agent_id="worker", provider="provider-b", model="model-b",
                model_capabilities=("text_generation",),
            )},
            default_role="worker",
        )
        task = create_task(
            "legacy-role-checkpoint", "Reject unknown role provenance",
            plan=[
                {"id": "done", "agent_role": "worker",
                 "capability_requirements": ["model.text_generation"]},
                {"id": "pending", "agent_role": "worker",
                 "capability_requirements": ["model.text_generation"]},
            ],
        )
        partial = run_task(task, router, checkpoint_root=self.root, max_steps=1)
        legacy = dict(partial)
        legacy["execution"] = {"provider": None, "model": None}
        from task_contract import update_task
        legacy = update_task(partial, execution=legacy["execution"])
        from task_contract import save_task_checkpoint
        save_task_checkpoint(legacy, root=self.root)

        with self.assertRaisesRegex(OrchestrationError, "Legacy multi-role checkpoint"):
            resume_task("legacy-role-checkpoint", router, checkpoint_root=self.root)
        self.assertEqual(specialist.calls, ["done"])


if __name__ == "__main__":
    unittest.main()
