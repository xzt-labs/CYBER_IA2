"""Tests for provider-neutral task contracts and checkpoint continuity."""
import json
import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger
from recovery_checkpoint import RecoveryCheckpointError
from task_contract import (
    SCHEMA, TaskContractError, create_task, from_checkpoint_payload,
    load_task_checkpoint, save_task_checkpoint, to_checkpoint_payload,
    transition_task, update_task, validate_task,
)


class TaskContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "checkpoints"

    def task(self):
        task = create_task(
            "task-portable-01", "Build and verify a portable task runtime",
            scope={"repository": "CYBER_IA2"},
            constraints=["No provider lock-in", "Preserve evidence"],
            context={"notes": "initial context"},
            plan=[{"id": "inspect", "title": "Inspect"}, {"id": "test", "title": "Test"}],
            provider="provider-a", model="model-a",
        )
        task["pending_steps"] = ["inspect", "test"]
        task["messages"] = [{"role": "user", "content": "Continue this task"}]
        task["decisions"] = [{"decision": "Use provider-neutral contract"}]
        task["evidence_refs"] = [{"kind": "test", "id": "ci-run-1"}]
        task["artifacts"] = [{"path": "docs/design.md", "sha256": "a" * 64}]
        task["results"] = {"inspect": {"status": "in_progress", "output": "inspection pending"}}
        return task

    def test_create_and_validate_versioned_contract(self):
        task = self.task()
        self.assertEqual(task["schema"], SCHEMA)
        self.assertEqual(validate_task(task), task)

    def test_rejects_missing_fields_invalid_status_and_invalid_revision(self):
        task = self.task()
        del task["objective"]
        with self.assertRaises(TaskContractError):
            validate_task(task)
        task = self.task()
        task["status"] = "success"
        with self.assertRaises(TaskContractError):
            validate_task(task)
        task = self.task()
        task["revision"] = True
        with self.assertRaises(TaskContractError):
            validate_task(task)


    def test_rejects_malformed_nested_checkpoint_state(self):
        task = self.task()
        task["results"]["inspect"] = "not-an-object"
        with self.assertRaises(TaskContractError):
            validate_task(task)
        task = self.task()
        task["pending_steps"] = ["unknown-step"]
        with self.assertRaises(TaskContractError):
            validate_task(task)
        task = self.task()
        task["messages"] = ["not-a-message-object"]
        with self.assertRaises(TaskContractError):
            validate_task(task)
        task = self.task()
        task["created_at"] = "not-a-timestamp"
        with self.assertRaises(TaskContractError):
            validate_task(task)

    def test_task_id_traversal_rejected(self):
        with self.assertRaises(TaskContractError):
            create_task("../escape", "objective")

    def test_state_machine_rejects_illegal_and_terminal_transitions(self):
        task = self.task()
        running = transition_task(task, "running", reason="start")
        blocked = transition_task(running, "blocked", reason="awaiting input")
        resumed = transition_task(blocked, "running")
        resumed = update_task(
            resumed, pending_steps=[], completed_steps=["inspect", "test"]
        )
        completed = transition_task(resumed, "completed")
        self.assertEqual(completed["status"], "completed")
        with self.assertRaises(TaskContractError):
            transition_task(completed, "running")
        with self.assertRaises(TaskContractError):
            transition_task(task, "completed")

    def test_update_is_revisioned_and_protects_identity(self):
        task = self.task()
        updated = update_task(task, pending_steps=["test"], completed_steps=["inspect"])
        self.assertEqual(updated["revision"], task["revision"] + 1)
        self.assertEqual(updated["pending_steps"], ["test"])
        with self.assertRaises(TaskContractError):
            update_task(task, task_id="other")

    def test_checkpoint_round_trip_preserves_objective_progress_decisions_and_evidence(self):
        task = self.task()
        saved = save_task_checkpoint(task, root=self.root)
        loaded = load_task_checkpoint(task["task_id"], root=self.root)
        self.assertTrue(saved["verified"])
        self.assertEqual(loaded["task"], task)
        self.assertEqual(loaded["sha256"], saved["sha256"])

    def test_contract_metadata_is_provider_neutral_and_provider_can_change(self):
        task = self.task()
        saved = save_task_checkpoint(task, root=self.root)
        loaded = load_task_checkpoint(task["task_id"], root=self.root)["task"]
        switched = update_task(loaded, execution={"provider": "provider-b", "model": "model-b"})
        self.assertEqual(switched["objective"], task["objective"])
        self.assertEqual(switched["pending_steps"], task["pending_steps"])
        self.assertEqual(switched["execution"]["provider"], "provider-b")
        self.assertNotEqual(saved["sha256"], save_task_checkpoint(switched, root=self.root)["sha256"])

    def test_checkpoint_rejects_tampering_and_missing_checkpoint(self):
        save_task_checkpoint(self.task(), root=self.root)
        path = self.root / "task-portable-01.json"
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["payload"]["objective"] = "tampered"
        path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaises(RecoveryCheckpointError):
            load_task_checkpoint("task-portable-01", root=self.root)
        with self.assertRaises(RecoveryCheckpointError):
            load_task_checkpoint("missing-task", root=self.root)

    def test_checkpoint_payload_rejects_contract_identity_mismatch(self):
        payload = to_checkpoint_payload(self.task())
        payload["objective"] = "different"
        with self.assertRaises(TaskContractError):
            from_checkpoint_payload(payload)

    def test_sensitive_fields_are_redacted_before_checkpoint(self):
        task = self.task()
        task["context"]["api_key"] = "secret-material"
        task["messages"].append({"role": "assistant", "content": "token=secret-token-value"})
        save_task_checkpoint(task, root=self.root)
        raw = (self.root / "task-portable-01.json").read_text(encoding="utf-8")
        self.assertNotIn("secret-material", raw)
        self.assertNotIn("secret-token-value", raw)

    def test_checkpoint_write_appends_tamper_evident_ledger_event(self):
        ledger = ExecutionLedger(Path(self.tmp.name) / "ledger.sqlite3")
        task = self.task()
        save_task_checkpoint(task, root=self.root, ledger=ledger)
        result = ledger.verify()
        self.assertTrue(result["valid"], result)
        history = ledger.history(namespace="cyber_ia2.tasks")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["metadata"]["task_id"], task["task_id"])

    def test_schema_version_is_explicit_and_unknown_version_rejected(self):
        task = self.task()
        task["schema_version"] = 2
        with self.assertRaises(TaskContractError):
            validate_task(task)


if __name__ == "__main__":
    unittest.main()
