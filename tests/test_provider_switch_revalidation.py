"""Regression tests for capability revalidation when resuming on a new provider."""
import tempfile
import unittest
from pathlib import Path

from task_contract import create_task, load_task_checkpoint
from task_orchestrator import OrchestrationError, resume_task, run_task
from agent_router import AgentRoutingError, RoleBasedStepExecutor
from capability_contract import AgentCapabilityManifest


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


if __name__ == "__main__":
    unittest.main()
