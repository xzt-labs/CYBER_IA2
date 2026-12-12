"""Integration tests for durable task orchestration using deterministic fake executors."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from execution_ledger import ExecutionLedger
from task_contract import create_task
from task_orchestrator import (
    OrchestrationError, TaskExecutionError, resume_task, run_task,
)


class FakeExecutor:
    provider = "fake-provider"
    model = "fake-model"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def execute(self, task, step):
        self.calls.append((task["task_id"], step["id"]))
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class TaskOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "checkpoints"
        self.ledger = ExecutionLedger(Path(self.tmp.name) / "ledger.sqlite3")

    def make_task(self):
        return create_task(
            "orchestrated-001", "Execute a two-step verification workflow",
            plan=[{"id": "inspect", "title": "Inspect"}, {"id": "verify", "title": "Verify"}],
            context={"design": "provider neutral"},
        )

    def test_runs_steps_checkpoints_each_and_completes(self):
        executor = FakeExecutor([
            {"status": "completed", "output": "inspected", "evidence_refs": [{"id": "ev-1"}]},
            {"status": "completed", "output": "verified", "decisions": [{"decision": "pass"}]},
        ])
        result = run_task(self.make_task(), executor, checkpoint_root=self.root, ledger=self.ledger)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["completed_steps"], ["inspect", "verify"])
        self.assertEqual(result["pending_steps"], [])
        self.assertEqual(len(executor.calls), 2)
        self.assertTrue(self.ledger.verify()["valid"])
        self.assertGreaterEqual(len(self.ledger.history(namespace="cyber_ia2.orchestration")), 4)

    def test_max_steps_saves_running_state_then_resumes_on_other_provider(self):
        first = FakeExecutor([{"status": "completed", "output": "done one"}])
        partial = run_task(self.make_task(), first, checkpoint_root=self.root, ledger=self.ledger, max_steps=1)
        self.assertEqual(partial["status"], "running")
        self.assertEqual(partial["completed_steps"], ["inspect"])
        self.assertEqual(partial["pending_steps"], ["verify"])

        second = FakeExecutor([{"status": "completed", "output": "done two"}])
        second.provider, second.model = "provider-b", "model-b"
        final = resume_task("orchestrated-001", second, checkpoint_root=self.root, ledger=self.ledger)
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["execution"], {"provider": "provider-b", "model": "model-b"})
        self.assertEqual(final["completed_steps"], ["inspect", "verify"])
        self.assertEqual(second.calls, [("orchestrated-001", "verify")])

    def test_resume_after_real_process_restart_continues_only_pending_step(self):
        first = FakeExecutor([{"status": "completed", "output": "inspect persisted"}])
        partial = run_task(
            self.make_task(), first, checkpoint_root=self.root,
            ledger=self.ledger, max_steps=1,
        )
        self.assertEqual(partial["completed_steps"], ["inspect"])
        self.assertEqual(partial["pending_steps"], ["verify"])

        child = r"""
import json
import sys
from task_orchestrator import resume_task

class RestartedExecutor:
    provider = "restarted-provider"
    model = "restarted-model"
    def execute(self, task, step):
        return {"status": "completed", "output": "verified after restart"}

result = resume_task(
    "orchestrated-001", RestartedExecutor(),
    checkpoint_root=sys.argv[1],
)
print(json.dumps({
    "status": result["status"],
    "completed_steps": result["completed_steps"],
    "pending_steps": result["pending_steps"],
    "output": result["results"]["verify"]["output"],
}))
"""
        restarted = subprocess.run(
            [sys.executable, "-c", child, str(self.root)],
            cwd=str(Path(__file__).resolve().parents[1]),
            check=True, capture_output=True, text=True, timeout=15,
        )
        import json
        recovered = json.loads(restarted.stdout.strip().splitlines()[-1])
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(recovered["completed_steps"], ["inspect", "verify"])
        self.assertEqual(recovered["pending_steps"], [])
        self.assertEqual(recovered["output"], "verified after restart")

    def test_crashed_inflight_step_is_not_replayed_after_restart(self):
        marker = Path(self.tmp.name) / "side-effect.txt"
        child = r"""
import os
import sys
from task_contract import create_task
from task_orchestrator import run_task

class CrashExecutor:
    provider = "crash-provider"
    model = "crash-model"
    def execute(self, task, step):
        with open(sys.argv[2], "a", encoding="utf-8") as handle:
            handle.write("side-effect" + chr(10))
            handle.flush()
            os.fsync(handle.fileno())
        os._exit(74)

task = create_task(
    "orchestrated-crash-001", "Crash during a side effect",
    plan=[{"id": "uncertain", "title": "Uncertain operation"}],
)
run_task(task, CrashExecutor(), checkpoint_root=sys.argv[1])
"""
        crashed = subprocess.run(
            [sys.executable, "-c", child, str(self.root), str(marker)],
            cwd=str(Path(__file__).resolve().parents[1]),
            check=False, timeout=15,
        )
        self.assertEqual(crashed.returncode, 74)
        self.assertEqual(marker.read_text(encoding="utf-8").splitlines(), ["side-effect"])

        from task_orchestrator import OrchestrationError
        with self.assertRaisesRegex(OrchestrationError, "resultado es incierto"):
            resume_task(
                "orchestrated-crash-001", FakeExecutor([{"status": "completed"}]),
                checkpoint_root=self.root,
            )
        self.assertEqual(marker.read_text(encoding="utf-8").splitlines(), ["side-effect"])

    def test_executor_can_block_then_resume(self):
        blocked_executor = FakeExecutor([{"status": "blocked", "reason": "approval_required"}])
        blocked = run_task(self.make_task(), blocked_executor, checkpoint_root=self.root, ledger=self.ledger)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["pending_steps"], ["inspect", "verify"])

        resumed_executor = FakeExecutor([
            {"status": "completed"}, {"status": "completed"}
        ])
        completed = resume_task("orchestrated-001", resumed_executor,
                                 checkpoint_root=self.root, ledger=self.ledger)
        self.assertEqual(completed["status"], "completed")

    def test_executor_exception_persists_failed_state(self):
        executor = FakeExecutor([RuntimeError("controlled test failure")])
        with self.assertRaises(TaskExecutionError):
            run_task(self.make_task(), executor, checkpoint_root=self.root, ledger=self.ledger)
        from task_contract import load_task_checkpoint
        failed = load_task_checkpoint("orchestrated-001", root=self.root)["task"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["pending_steps"], ["inspect", "verify"])
        self.assertTrue(self.ledger.verify()["valid"])

    def test_rejects_malformed_executor_result(self):
        executor = FakeExecutor([{"status": "success"}])
        with self.assertRaises(OrchestrationError):
            run_task(self.make_task(), executor, checkpoint_root=self.root)

    def test_rejects_duplicate_plan_ids_before_execution(self):
        task = create_task("orchestrated-002", "Reject duplicate plan",
                           plan=[{"id": "same"}, {"id": "same"}])
        executor = FakeExecutor([])
        with self.assertRaises(OrchestrationError):
            run_task(task, executor, checkpoint_root=self.root)
        self.assertEqual(executor.calls, [])

    def test_rejects_resume_of_terminal_task(self):
        executor = FakeExecutor([{"status": "completed"}, {"status": "completed"}])
        run_task(self.make_task(), executor, checkpoint_root=self.root)
        with self.assertRaises(OrchestrationError):
            resume_task("orchestrated-001", FakeExecutor([]), checkpoint_root=self.root)


if __name__ == "__main__":
    unittest.main()
