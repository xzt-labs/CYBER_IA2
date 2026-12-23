"""Integration tests for durable task orchestration using deterministic fake executors."""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

from execution_ledger import ExecutionLedger
from task_contract import TaskContractError, create_task
from task_orchestrator import (
    OrchestrationError, TaskExecutionError, reconcile_inflight_step,
    reconcile_terminal_task, resume_task, run_task,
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

    def test_cancellation_before_first_step_prevents_executor_invocation(self):
        cancel_event = threading.Event()
        cancel_event.set()
        executor = FakeExecutor([])
        result = run_task(
            self.make_task(), executor, checkpoint_root=self.root,
            ledger=self.ledger, cancel_event=cancel_event,
        )
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["completed_steps"], [])
        self.assertEqual(executor.calls, [])
        from task_contract import load_task_checkpoint
        saved = load_task_checkpoint("orchestrated-001", root=self.root)["task"]
        self.assertEqual(saved["status"], "cancelled")

    def test_cancellation_during_step_preserves_result_and_prevents_next_step(self):
        cancel_event = threading.Event()
        entered = threading.Event()
        release = threading.Event()
        class BlockingExecutor:
            provider = "blocking-provider"
            model = "blocking-model"
            def __init__(self):
                self.calls = []
            def execute(inner, task, step):
                inner.calls.append(step["id"])
                entered.set()
                if not release.wait(2):
                    raise RuntimeError("test executor release timed out")
                return {"status": "completed", "output": "finished before cancellation boundary"}

        executor = BlockingExecutor()
        outcome = {}
        worker = threading.Thread(target=lambda: outcome.setdefault(
            "task", run_task(
                self.make_task(), executor, checkpoint_root=self.root,
                ledger=self.ledger, cancel_event=cancel_event,
            )
        ))
        worker.start()
        self.assertTrue(entered.wait(1))
        cancel_event.set()
        release.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        result = outcome["task"]
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["completed_steps"], ["inspect"])
        self.assertEqual(result["pending_steps"], ["verify"])
        self.assertEqual(result["results"]["inspect"]["output"],
                         "finished before cancellation boundary")
        self.assertEqual(executor.calls, ["inspect"])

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

    def test_rejects_duplicate_plan_ids_before_checkpoint_or_execution(self):
        executor = FakeExecutor([])
        with self.assertRaises(TaskContractError):
            create_task("orchestrated-002", "Reject duplicate plan",
                        plan=[{"id": "same"}, {"id": "same"}])
        self.assertEqual(executor.calls, [])

    def test_rejects_resume_of_terminal_task(self):
        executor = FakeExecutor([{"status": "completed"}, {"status": "completed"}])
        run_task(self.make_task(), executor, checkpoint_root=self.root)
        with self.assertRaises(OrchestrationError):
            resume_task("orchestrated-001", FakeExecutor([]), checkpoint_root=self.root)


    def _create_crashed_inflight_task(self, task_id, marker, *, write_effect):
        effect_code = (
            "with open(sys.argv[2], 'a', encoding='utf-8') as handle:\n"
            "    handle.write('effect' + chr(10)); handle.flush(); os.fsync(handle.fileno())\n"
            if write_effect else ""
        )
        child = (
            "import os, sys\n"
            "from task_contract import create_task\n"
            "from task_orchestrator import run_task\n"
            "class CrashExecutor:\n"
            "    provider='crash-provider'; model='crash-model'\n"
            "    def execute(self, task, step):\n"
            + "".join("        " + line + "\n" for line in effect_code.splitlines())
            + "        os._exit(74)\n"
            + f"task=create_task({task_id!r}, 'Crash during side effect', "
              "plan=[{'id':'uncertain'}, {'id':'verify'}])\n"
            + "run_task(task, CrashExecutor(), checkpoint_root=sys.argv[1])\n"
        )
        crashed = subprocess.run(
            [sys.executable, "-c", child, str(self.root), str(marker)],
            cwd=str(Path(__file__).resolve().parents[1]),
            check=False, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(crashed.returncode, 74, crashed.stderr)

    def _proof_verifier(self, outcome, result=None, *, marker=None):
        class Verifier:
            verifier_id = "test-authoritative-marker-v1"

            def __call__(inner, task, step, checkpoint_sha256):
                if marker is not None:
                    exists = marker.exists()
                    if outcome == "confirmed_applied":
                        assert exists and marker.read_text(encoding="utf-8").splitlines() == ["effect"]
                    if outcome == "confirmed_not_applied":
                        assert not exists
                proof = {
                    "verified": True,
                    "task_id": task["task_id"],
                    "step_id": step["id"],
                    "checkpoint_sha256": checkpoint_sha256,
                    "verifier_id": inner.verifier_id,
                    "outcome": outcome,
                    "evidence": {"source": "isolated-test-marker",
                                 "marker_exists": bool(marker and marker.exists())},
                }
                if result is not None:
                    proof["result"] = result
                return proof
        return Verifier()

    def test_reconcile_confirmed_applied_after_real_process_crash_without_replay(self):
        marker = Path(self.tmp.name) / "applied-marker.txt"
        self._create_crashed_inflight_task(
            "reconcile-applied-001", marker, write_effect=True,
        )
        recovered = reconcile_inflight_step(
            "reconcile-applied-001",
            self._proof_verifier(
                "confirmed_applied",
                {"status": "completed", "output": "effect recovered from marker"},
                marker=marker,
            ),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(recovered["completed_steps"], ["uncertain"])
        self.assertEqual(recovered["pending_steps"], ["verify"])
        self.assertIsNone(recovered.get("inflight_step"))
        self.assertEqual(
            recovered["results"]["uncertain"]["output"],
            "effect recovered from marker",
        )

        next_executor = FakeExecutor([{"status": "completed", "output": "verified"}])
        final = resume_task(
            "reconcile-applied-001", next_executor,
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(next_executor.calls, [("reconcile-applied-001", "verify")])
        self.assertEqual(marker.read_text(encoding="utf-8").splitlines(), ["effect"])
        events = self.ledger.history(namespace="cyber_ia2.orchestration", limit=1000)
        reconciliations = [
            event for event in events
            if event["tool"] == "task_orchestrator.reconcile_inflight"
        ]
        self.assertEqual(len(reconciliations), 1)
        self.assertTrue(self.ledger.verify()["valid"])

    def test_reconcile_confirmed_not_applied_allows_pending_step_to_run(self):
        marker = Path(self.tmp.name) / "absent-marker.txt"
        self._create_crashed_inflight_task(
            "reconcile-absent-001", marker, write_effect=False,
        )
        recovered = reconcile_inflight_step(
            "reconcile-absent-001",
            self._proof_verifier("confirmed_not_applied", marker=marker),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(recovered["completed_steps"], [])
        self.assertEqual(recovered["pending_steps"][0], "uncertain")
        self.assertIsNone(recovered.get("inflight_step"))

        executor = FakeExecutor([
            {"status": "completed", "output": "safe retry"},
            {"status": "completed", "output": "verified"},
        ])
        final = resume_task(
            "reconcile-absent-001", executor,
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(
            executor.calls,
            [("reconcile-absent-001", "uncertain"),
             ("reconcile-absent-001", "verify")],
        )
        self.assertFalse(marker.exists())


    def test_supervisor_exception_keeps_active_attempt_inflight_for_reconciliation(self):
        from task_supervisor import SupervisedStepExecutor
        task = create_task(
            "supervisor-uncertain-001", "Reconcile uncertain supervised invocation",
            plan=[{
                "id": "build",
                "acceptance": {"checks": [
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {"max_attempts": 2},
            }],
        )
        class RaisingExecutor:
            def execute(self, task, step):
                raise RuntimeError("connection lost after request dispatch")

        with self.assertRaisesRegex(TaskExecutionError, "resultado.*incierto"):
            run_task(
                task, SupervisedStepExecutor(RaisingExecutor(), max_attempts=2),
                checkpoint_root=self.root,
            )
        saved = __import__("task_contract").load_task_checkpoint(
            "supervisor-uncertain-001", root=self.root
        )["task"]
        self.assertEqual(saved["status"], "blocked")
        self.assertEqual(saved["inflight_step"], "build")
        self.assertEqual(
            saved["results"]["build"]["supervision"]["active_attempt"]["status"],
            "in_flight",
        )
        with self.assertRaisesRegex(OrchestrationError, "resultado es incierto"):
            resume_task(
                "supervisor-uncertain-001",
                SupervisedStepExecutor(FakeExecutor([{"status": "completed", "output": "must not run"}]),
                                       max_attempts=2),
                checkpoint_root=self.root,
            )

        reconciled = reconcile_inflight_step(
            "supervisor-uncertain-001",
            self._proof_verifier("confirmed_not_applied"),
            checkpoint_root=self.root,
        )
        history = reconciled["results"]["build"]["supervision"]["attempts"]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["executor_status"], "failed")
        self.assertIsNone(reconciled["inflight_step"])
        retry_executor = FakeExecutor([{"status": "completed", "output": "recovered safely"}])
        final = resume_task(
            "supervisor-uncertain-001",
            SupervisedStepExecutor(retry_executor, max_attempts=2),
            checkpoint_root=self.root,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(len(final["results"]["build"]["supervision"]["attempts"]), 2)
        self.assertEqual(retry_executor.calls, [("supervisor-uncertain-001", "build")])

    def test_confirmed_applied_supervisor_result_must_pass_acceptance_and_verification(self):
        from task_supervisor import SupervisedStepExecutor
        task = create_task(
            "supervisor-applied-001", "Adopt a verified recovered result",
            plan=[{
                "id": "build",
                "acceptance": {"checks": [
                    {"path": "output", "operator": "non_empty"},
                ]},
                "verification": {"required": True, "min_independent_sources": 2},
                "budget": {"max_attempts": 1},
            }],
        )
        class RaisingExecutor:
            def execute(self, task, step):
                raise RuntimeError("connection lost after dispatch")
        with self.assertRaises(TaskExecutionError):
            run_task(
                task, SupervisedStepExecutor(RaisingExecutor(), max_attempts=1),
                checkpoint_root=self.root,
            )
        recovered_result = {
            "status": "completed", "output": "recovered effect",
            "verification": {
                "status": "verified", "verifier_id": "recovery-source-verifier",
                "min_independent_sources": 2,
            },
        }
        reconciled = reconcile_inflight_step(
            "supervisor-applied-001",
            self._proof_verifier("confirmed_applied", recovered_result),
            checkpoint_root=self.root,
        )
        result = reconciled["results"]["build"]
        self.assertEqual(result["supervision"]["status"], "passed")
        self.assertEqual(result["supervision"]["acceptance"]["status"], "passed")
        self.assertEqual(result["supervision"]["verification"]["status"], "verified")
        final = resume_task(
            "supervisor-applied-001",
            SupervisedStepExecutor(FakeExecutor([]), max_attempts=1),
            checkpoint_root=self.root,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["completed_steps"], ["build"])


    def test_failed_terminal_task_can_resume_only_after_confirmed_not_applied_proof(self):
        from task_supervisor import SupervisedStepExecutor
        task = create_task(
            "terminal-failed-not-applied", "Reconcile failed terminal task",
            plan=[{
                "id": "build", "budget": {"max_attempts": 2},
                "acceptance": {"checks": [
                    {"path": "output", "operator": "non_empty"},
                ]},
            }],
        )
        class RaisingExecutor:
            def execute(self, task, step):
                raise RuntimeError("executor failed before returning a result")
        with self.assertRaises(TaskExecutionError):
            run_task(task, RaisingExecutor(), checkpoint_root=self.root)
        failed = __import__("task_contract").load_task_checkpoint(
            "terminal-failed-not-applied", root=self.root
        )["task"]
        self.assertEqual(failed["status"], "failed")
        self.assertIsNone(failed.get("inflight_step"))

        reopened = reconcile_terminal_task(
            "terminal-failed-not-applied",
            self._proof_verifier("confirmed_not_applied"),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(reopened["status"], "blocked")
        self.assertEqual(reopened["decisions"][-1]["type"], "terminal_task_reconciliation")
        self.assertEqual(
            reopened["results"]["build"]["supervision"]["attempts"][0]["executor_status"],
            "failed",
        )
        retry_executor = FakeExecutor([{"status": "completed", "output": "safe retry"}])
        final = resume_task(
            "terminal-failed-not-applied",
            SupervisedStepExecutor(retry_executor, max_attempts=2),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(retry_executor.calls, [("terminal-failed-not-applied", "build")])

    def test_failed_terminal_task_adopts_applied_result_only_after_acceptance_and_verification(self):
        task = create_task(
            "terminal-failed-applied", "Adopt externally recovered completed result",
            plan=[{
                "id": "build", "budget": {"max_attempts": 1},
                "acceptance": {"checks": [
                    {"path": "output", "operator": "non_empty"},
                ]},
                "verification": {"required": True, "min_independent_sources": 2},
            }],
        )
        class RaisingExecutor:
            def execute(self, task, step):
                raise RuntimeError("executor failed after dispatch")
        with self.assertRaises(TaskExecutionError):
            run_task(task, RaisingExecutor(), checkpoint_root=self.root)
        recovered_result = {
            "status": "completed", "output": "verified external result",
            "verification": {
                "status": "verified", "verifier_id": "terminal-recovery-verifier",
                "min_independent_sources": 2,
            },
        }
        reopened = reconcile_terminal_task(
            "terminal-failed-applied",
            self._proof_verifier("confirmed_applied", recovered_result),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        result = reopened["results"]["build"]
        self.assertEqual(result["supervision"]["status"], "passed")
        self.assertEqual(result["supervision"]["acceptance"]["status"], "passed")
        self.assertEqual(result["supervision"]["verification"]["status"], "verified")
        final = resume_task(
            "terminal-failed-applied", FakeExecutor([]),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["completed_steps"], ["build"])

    def test_unknown_reconciliation_keeps_step_inflight_and_blocks_resume(self):
        marker = Path(self.tmp.name) / "unknown-marker.txt"
        self._create_crashed_inflight_task(
            "reconcile-unknown-001", marker, write_effect=True,
        )
        recovered = reconcile_inflight_step(
            "reconcile-unknown-001",
            self._proof_verifier("unknown", marker=marker),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(recovered.get("inflight_step"), "uncertain")
        with self.assertRaisesRegex(OrchestrationError, "resultado es incierto"):
            resume_task(
                "reconcile-unknown-001", FakeExecutor([{"status": "completed"}]),
                checkpoint_root=self.root, ledger=self.ledger,
            )
        self.assertEqual(marker.read_text(encoding="utf-8").splitlines(), ["effect"])

    def test_reconciliation_rejects_wrong_task_step_or_checkpoint_binding(self):
        marker = Path(self.tmp.name) / "wrong-binding-marker.txt"
        self._create_crashed_inflight_task(
            "reconcile-binding-001", marker, write_effect=True,
        )
        verifier = self._proof_verifier("unknown", marker=marker)

        class WrongBinding:
            verifier_id = verifier.verifier_id
            def __call__(self, task, step, checkpoint_sha256):
                proof = verifier(task, step, checkpoint_sha256)
                proof["checkpoint_sha256"] = "0" * 64
                return proof

        with self.assertRaisesRegex(OrchestrationError, "no está vinculada"):
            reconcile_inflight_step(
                "reconcile-binding-001", WrongBinding(),
                checkpoint_root=self.root, ledger=self.ledger,
            )

    def test_reconciliation_ledger_event_is_idempotent_if_checkpoint_write_fails(self):
        marker = Path(self.tmp.name) / "idempotent-marker.txt"
        self._create_crashed_inflight_task(
            "reconcile-idempotent-001", marker, write_effect=True,
        )
        verifier = self._proof_verifier(
            "confirmed_applied",
            {"status": "completed", "output": "recovered"},
            marker=marker,
        )
        with patch("task_orchestrator._persist", side_effect=OrchestrationError("simulated checkpoint failure")):
            with self.assertRaisesRegex(OrchestrationError, "simulated checkpoint failure"):
                reconcile_inflight_step(
                    "reconcile-idempotent-001", verifier,
                    checkpoint_root=self.root, ledger=self.ledger,
                )

        recovered = reconcile_inflight_step(
            "reconcile-idempotent-001", verifier,
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(recovered["completed_steps"], ["uncertain"])
        events = self.ledger.history(namespace="cyber_ia2.orchestration", limit=1000)
        reconciliations = [
            event for event in events
            if event["tool"] == "task_orchestrator.reconcile_inflight"
        ]
        self.assertEqual(len(reconciliations), 1)
        self.assertTrue(self.ledger.verify()["valid"])


    def test_real_file_effect_is_recovered_by_independent_sha256_verifier_after_crash(self):
        import hashlib
        import stat

        marker = Path(self.tmp.name) / "durable-effect.txt"
        expected = b"CYBER-IA2-EFFECT-001" + bytes([10])
        child = r"""
import os
import sys
from pathlib import Path
from task_contract import create_task
from task_orchestrator import run_task

class CrashAfterDurableWrite:
    provider = "file-effect-test"
    model = "deterministic"
    def execute(self, task, step):
        path = Path(sys.argv[2])
        with path.open("xb") as handle:
            handle.write(b"CYBER-IA2-EFFECT-001" + bytes([10]))
            handle.flush()
            os.fsync(handle.fileno())
        directory_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        os._exit(75)

task = create_task(
    "real-file-reconcile-001", "Recover a durable file effect after process crash",
    plan=[{"id": "write_effect"}, {"id": "verify_followup"}],
)
run_task(task, CrashAfterDurableWrite(), checkpoint_root=sys.argv[1])
"""
        crashed = subprocess.run(
            [sys.executable, "-c", child, str(self.root), str(marker)],
            cwd=str(Path(__file__).resolve().parents[1]),
            check=False, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(crashed.returncode, 75, crashed.stderr)
        self.assertTrue(marker.is_file())
        self.assertEqual(marker.read_bytes(), expected)
        self.assertEqual(hashlib.sha256(marker.read_bytes()).hexdigest(),
                         hashlib.sha256(expected).hexdigest())

        class FileHashVerifier:
            verifier_id = "local-test-file-sha256-v1"

            def __call__(inner, task, step, checkpoint_sha256):
                file_stat = marker.lstat()
                if not stat.S_ISREG(file_stat.st_mode) or marker.is_symlink():
                    raise AssertionError("Effect evidence is not a regular file.")
                data = marker.read_bytes()
                digest = hashlib.sha256(data).hexdigest()
                expected_digest = hashlib.sha256(expected).hexdigest()
                if data != expected or digest != expected_digest:
                    raise AssertionError("Durable effect content/hash mismatch.")
                return {
                    "verified": True,
                    "task_id": task["task_id"],
                    "step_id": step["id"],
                    "checkpoint_sha256": checkpoint_sha256,
                    "verifier_id": inner.verifier_id,
                    "outcome": "confirmed_applied",
                    "evidence": {
                        "source": "independent-local-file-verifier",
                        "path": marker.name,
                        "sha256": digest,
                        "size_bytes": len(data),
                        "expected_sha256": expected_digest,
                        "content_match": True,
                    },
                    "result": {
                        "status": "completed",
                        "output": "Recovered durable file effect by independent SHA-256 verification.",
                        "artifacts": [{
                            "path": marker.name, "sha256": digest,
                            "size_bytes": len(data),
                        }],
                    },
                }

        recovered = reconcile_inflight_step(
            "real-file-reconcile-001", FileHashVerifier(),
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(recovered["completed_steps"], ["write_effect"])
        self.assertEqual(recovered["pending_steps"], ["verify_followup"])
        self.assertIsNone(recovered.get("inflight_step"))
        self.assertEqual(
            recovered["results"]["write_effect"]["artifacts"][0]["sha256"],
            hashlib.sha256(expected).hexdigest(),
        )

        followup = FakeExecutor([{"status": "completed", "output": "follow-up verified"}])
        final = resume_task(
            "real-file-reconcile-001", followup,
            checkpoint_root=self.root, ledger=self.ledger,
        )
        self.assertEqual(final["status"], "completed")
        self.assertEqual(followup.calls, [("real-file-reconcile-001", "verify_followup")])
        self.assertEqual(marker.read_bytes(), expected)
        self.assertEqual(len(marker.read_bytes().splitlines()), 1)
        self.assertTrue(self.ledger.verify()["valid"])
        events = self.ledger.history(namespace="cyber_ia2.orchestration", limit=1000)
        proof_events = [
            event for event in events
            if event["tool"] == "task_orchestrator.reconcile_inflight"
        ]
        self.assertEqual(len(proof_events), 1)
        self.assertEqual(
            proof_events[0]["metadata"]["verifier_id"],
            "local-test-file-sha256-v1",
        )
        self.assertEqual(
            proof_events[0]["metadata"]["reconciliation_id"],
            recovered["decisions"][-1]["reconciliation_id"],
        )


    def test_resume_continues_after_persisted_attempt_boundary_without_replay(self):
        from task_supervisor import SupervisedStepExecutor
        class SimulatedCrash(BaseException):
            pass
        class CrashBetweenAttempts:
            def execute(self, task, step):
                raise AssertionError("attempt callback path must be used")
            def execute_with_attempt_callbacks(self, task, step, *, on_attempt_started, on_attempt_finished):
                on_attempt_started(1, [])
                result = {"status": "completed", "exit_code": 1}
                record = {
                    "attempt": 1, "executor_status": "completed",
                    "comparison": {"status": "failed", "checks": [
                        {"path": "exit_code", "passed": False}
                    ]},
                    "result": result, "terminal_success": False,
                }
                on_attempt_finished(record, [record], {"reason": "acceptance_checks_failed"}, "in_progress")
                raise SimulatedCrash()

        task = create_task(
            "supervisor-restart-001", "Continue at the next durable attempt",
            plan=[{"id": "build", "budget": {"max_attempts": 2},
                   "acceptance": {"checks": [
                       {"path": "exit_code", "operator": "equals", "value": 0}
                   ]}}],
        )
        with self.assertRaises(SimulatedCrash):
            run_task(task, CrashBetweenAttempts(), checkpoint_root=self.root)
        resumed_executor = FakeExecutor([{"status": "completed", "exit_code": 0}])
        result = resume_task(
            "supervisor-restart-001",
            SupervisedStepExecutor(resumed_executor, max_attempts=2),
            checkpoint_root=self.root,
        )
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["results"]["build"]["supervision"]["attempts"]), 2)
        self.assertEqual(resumed_executor.calls, [("supervisor-restart-001", "build")])


if __name__ == "__main__":
    unittest.main()
