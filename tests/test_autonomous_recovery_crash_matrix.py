"""Cold crash-boundary tests for autonomous-controller recovery.

These tests distinguish safe refusal from successful recovery. In particular,
a crash after the task orchestrator has committed a completed task but before
the outer controller checkpoint is updated is currently fail-closed, but is not
yet automatically adoptable by the controller.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autonomous_controller as controller_module
from autonomous_controller import AutonomousControllerError, AutonomousTaskController
from autonomous_controller_checkpoint import AutonomousControllerCheckpointError
from task_contract import load_task_checkpoint


class Planner:
    def create_plan(self, objective, *, context=None):
        return {"plan_id": "crash-matrix", "steps": [{
            "id": "one",
            "objective": objective,
            "acceptance": {"checks": [
                {"path": "status", "operator": "equals", "value": "completed"},
                {"path": "output", "operator": "non_empty"},
            ]},
            "verification": {"required": True, "min_independent_sources": 2},
            "budget": {"max_attempts": 1},
            "allowed_tools": [],
        }]}

    def to_task_steps(self, plan):
        return plan["steps"]


class Executor:
    provider = "crash-matrix"
    model = "deterministic"

    def __init__(self):
        self.calls = []

    def execute(self, task, step):
        self.calls.append((task["task_id"], step["id"]))
        return {"status": "completed", "output": "durably completed"}


class Verifier:
    min_independent_sources = 2

    def verify(self, result):
        return {"status": "verified", "verifier_id": "crash-matrix-verifier"}


class SimulatedProcessCrash(BaseException):
    """Bypass application exception handlers like an abrupt process stop."""


class AutonomousRecoveryCrashMatrixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def make_controller(self, executor):
        return AutonomousTaskController(
            planner=Planner(), executor=executor, evidence_verifier=Verifier(),
            investigator=lambda data: {"findings": ["fixture finding"]},
            checkpoint_root=self.root, max_iterations=2,
        )

    def test_failure_to_commit_executing_checkpoint_prevents_executor_invocation(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_save = controller_module.save_controller_checkpoint

        def fail_before_execution(task_id, state, *, root=None):
            if state.get("phase") == "executing":
                raise AutonomousControllerCheckpointError("simulated durable write failure")
            return real_save(task_id, state, root=root)

        with patch.object(controller_module, "save_controller_checkpoint",
                          side_effect=fail_before_execution):
            with self.assertRaisesRegex(AutonomousControllerCheckpointError,
                                        "simulated durable write failure"):
                controller.run("crash-before-executor", "Do not execute without a durable intent")

        self.assertEqual(executor.calls, [])
        saved = controller_module.load_controller_checkpoint(
            "crash-before-executor", root=self.root,
        )
        self.assertEqual(saved["phase"], "planning")

    def test_crash_after_task_commit_before_outer_commit_fails_closed_without_replay(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            self.assertEqual(result["status"], "completed")
            raise SimulatedProcessCrash("crash between inner and outer checkpoint commits")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("crash-after-inner-commit", "Preserve a committed task result")

        task = load_task_checkpoint(
            "crash-after-inner-commit.i1", root=self.root,
        )["task"]
        self.assertEqual(task["status"], "completed")
        self.assertEqual(task["completed_steps"], ["one"])
        self.assertIsNone(task.get("inflight_step"))
        self.assertEqual(executor.calls, [("crash-after-inner-commit.i1", "one")])

        replacement_executor = Executor()
        with self.assertRaisesRegex(AutonomousControllerError, "reconcile"):
            self.make_controller(replacement_executor).resume("crash-after-inner-commit")

        # Repeated recovery attempts remain blocked; neither the completed task
        # nor its external effect is invoked again.
        with self.assertRaisesRegex(AutonomousControllerError, "reconcile"):
            self.make_controller(replacement_executor).resume("crash-after-inner-commit")
        self.assertEqual(replacement_executor.calls, [])
        self.assertEqual(executor.calls, [("crash-after-inner-commit.i1", "one")])

    def test_corrupt_outer_checkpoint_is_rejected_without_execution(self):
        executor = Executor()
        controller = self.make_controller(executor)
        with self.assertRaisesRegex(RuntimeError, "simulated planning interruption"):
            class InterruptPlanner(Planner):
                def create_plan(self, objective, *, context=None):
                    raise RuntimeError("simulated planning interruption")
            interrupted = AutonomousTaskController(
                planner=InterruptPlanner(), executor=executor,
                evidence_verifier=Verifier(),
                investigator=lambda data: {"findings": ["fixture finding"]},
                checkpoint_root=self.root, max_iterations=2,
            )
            interrupted.run("corrupt-outer-checkpoint", "Reject damaged state")

        checkpoint = self.root / "autonomous_controller" / "corrupt-outer-checkpoint.json"
        checkpoint.write_text("{corrupt", encoding="utf-8")
        with self.assertRaisesRegex(AutonomousControllerError, "missing or invalid"):
            controller.resume("corrupt-outer-checkpoint")
        self.assertEqual(executor.calls, [])


if __name__ == "__main__":
    unittest.main()
