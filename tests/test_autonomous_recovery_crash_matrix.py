"""Cold crash-boundary tests for autonomous-controller recovery.

These tests distinguish safe refusal from successful recovery. A completed,
independently verified child checkpoint may be adopted by the outer controller
without replay; incomplete or mismatched child state remains fail-closed.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import autonomous_controller as controller_module
from autonomous_controller import AutonomousControllerError, AutonomousTaskController
from autonomous_controller_checkpoint import (
    AutonomousControllerCheckpointError, load_controller_checkpoint,
    save_controller_checkpoint,
)
from task_contract import load_task_checkpoint, save_task_checkpoint
from task_orchestrator import reconcile_terminal_task
from execution_ledger import ExecutionLedger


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

    def make_controller(self, executor, *, ledger=None):
        return AutonomousTaskController(
            planner=Planner(), executor=executor, evidence_verifier=Verifier(),
            investigator=lambda data: {"findings": ["fixture finding"]},
            checkpoint_root=self.root, ledger=ledger, max_iterations=2,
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

    def test_adopts_committed_verified_child_after_outer_commit_crash_without_replay(self):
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
        adopted = self.make_controller(replacement_executor).resume("crash-after-inner-commit")
        self.assertEqual(adopted["status"], "succeeded")
        self.assertEqual(adopted["phase"], "terminal")
        self.assertEqual(adopted["stop_reason"], "all_steps_independently_verified")
        self.assertEqual(adopted["action_count"], 1)
        self.assertEqual(adopted["executor_attempt_count"], 1)
        self.assertEqual(adopted["active_task_id"], None)
        self.assertEqual(len(adopted["iterations"]), 1)
        self.assertEqual(adopted["iterations"][0]["completed_steps"], ["one"])
        self.assertEqual(replacement_executor.calls, [])
        self.assertEqual(executor.calls, [("crash-after-inner-commit.i1", "one")])

        # The adopted terminal checkpoint is idempotent with respect to effects:
        # a second resume is rejected as terminal and never calls the executor.
        with self.assertRaisesRegex(AutonomousControllerError, "not resumable"):
            self.make_controller(replacement_executor).resume("crash-after-inner-commit")
        self.assertEqual(replacement_executor.calls, [])

    def test_experience_adoption_is_idempotent_if_outer_checkpoint_write_fails(self):
        ledger = ExecutionLedger(self.root / "experience-ledger.sqlite3")
        executor = Executor()
        controller = self.make_controller(executor, ledger=ledger)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("crash before experience recording")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("adoption-experience-idempotent", "Preserve experience history")

        replacement_executor = Executor()
        replacement = self.make_controller(replacement_executor, ledger=ledger)
        real_save = controller_module.save_controller_checkpoint

        def fail_terminal_save(task_id, state, *, root=None):
            if state.get("phase") == "terminal":
                raise AutonomousControllerCheckpointError("simulated outer checkpoint write failure")
            return real_save(task_id, state, root=root)

        with patch.object(controller_module, "save_controller_checkpoint", side_effect=fail_terminal_save):
            with self.assertRaisesRegex(AutonomousControllerError, "Could not persist adopted"):
                replacement.resume("adoption-experience-idempotent")

        def experience_events():
            return [
                event for event in ledger.history(
                    namespace="cyber_ia2.experience.autonomous", limit=1000,
                )
                if event.get("metadata", {}).get("experience", {}).get("task_id")
                == "adoption-experience-idempotent.i1.experience.one"
            ]

        self.assertEqual(len(experience_events()), 1)
        adopted = replacement.resume("adoption-experience-idempotent")
        self.assertEqual(adopted["status"], "succeeded")
        self.assertEqual(len(experience_events()), 1)
        self.assertEqual(replacement_executor.calls, [])
        self.assertEqual(executor.calls, [("adoption-experience-idempotent.i1", "one")])
        self.assertTrue(ledger.verify()["valid"])

    def test_adoption_rejects_child_checkpoint_bound_to_another_parent(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("crash before outer commit")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("adoption-wrong-parent", "Reject mismatched child binding")

        from task_contract import load_task_checkpoint, save_task_checkpoint
        child = load_task_checkpoint("adoption-wrong-parent.i1", root=self.root)["task"]
        child["context"]["autonomous_parent_task_id"] = "different-parent"
        save_task_checkpoint(child, root=self.root)

        replacement_executor = Executor()
        with self.assertRaisesRegex(AutonomousControllerError, "not a completed checkpoint bound"):
            self.make_controller(replacement_executor).resume("adoption-wrong-parent")
        self.assertEqual(replacement_executor.calls, [])

    def test_adoption_rejects_child_plan_fingerprint_mismatch(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("crash before outer commit")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("adoption-wrong-plan", "Reject changed child plan")

        from task_contract import load_task_checkpoint, save_task_checkpoint
        child = load_task_checkpoint("adoption-wrong-plan.i1", root=self.root)["task"]
        child["plan"][0]["objective"] = "tampered after completion"
        save_task_checkpoint(child, root=self.root)

        replacement_executor = Executor()
        with self.assertRaisesRegex(AutonomousControllerError, "fingerprint"):
            self.make_controller(replacement_executor).resume("adoption-wrong-plan")
        self.assertEqual(replacement_executor.calls, [])

    def test_adoption_rejects_semantically_inconsistent_outer_state(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("crash before outer commit")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("adoption-malformed-outer", "Reject malformed parent state")

        state = load_controller_checkpoint("adoption-malformed-outer", root=self.root)
        state["iterations"] = None
        save_controller_checkpoint("adoption-malformed-outer", state, root=self.root)

        replacement_executor = Executor()
        with self.assertRaisesRegex(AutonomousControllerError, "field iterations is malformed"):
            self.make_controller(replacement_executor).resume("adoption-malformed-outer")
        self.assertEqual(replacement_executor.calls, [])
        self.assertEqual(executor.calls, [("adoption-malformed-outer.i1", "one")])

    def test_adoption_recomputes_acceptance_instead_of_trusting_saved_pass_flag(self):
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task

        def crash_after_task_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("crash before outer commit")

        with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("adoption-forged-acceptance", "Reject inconsistent acceptance evidence")

        child = load_task_checkpoint("adoption-forged-acceptance.i1", root=self.root)["task"]
        child["results"]["one"]["supervision"]["acceptance"]["status"] = "failed"
        save_task_checkpoint(child, root=self.root)

        replacement_executor = Executor()
        with self.assertRaisesRegex(AutonomousControllerError, "final attempt lacks"):
            self.make_controller(replacement_executor).resume("adoption-forged-acceptance")
        self.assertEqual(replacement_executor.calls, [])
        self.assertEqual(executor.calls, [("adoption-forged-acceptance.i1", "one")])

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


    def test_interrupted_investigation_is_recorded_and_never_replayed_automatically(self):
        class FailingExecutor(Executor):
            def execute(self, task, step):
                self.calls.append((task["task_id"], step["id"]))
                return {"status": "failed", "error": "controlled executor failure"}

        executor = FailingExecutor()
        investigation_calls = []

        def interrupted_investigator(data):
            investigation_calls.append(data)
            raise SimulatedProcessCrash("crash during investigator callback")

        controller = AutonomousTaskController(
            planner=Planner(), executor=executor, evidence_verifier=Verifier(),
            investigator=interrupted_investigator, checkpoint_root=self.root,
            max_iterations=2, max_attempts=1,
        )
        with self.assertRaises(SimulatedProcessCrash):
            controller.run("crash-during-investigation", "Do not replay uncertain research")

        saved = load_controller_checkpoint("crash-during-investigation", root=self.root)
        self.assertEqual(saved["phase"], "investigating")
        self.assertEqual(saved["investigation_call_count"], 1)
        intent = saved.get("investigation_intent")
        self.assertIsInstance(intent, dict)
        self.assertEqual(intent["status"], "started")
        self.assertEqual(intent["child_task_id"], "crash-during-investigation.i1")
        self.assertEqual(len(investigation_calls), 1)

        replayed_calls = []
        replacement = AutonomousTaskController(
            planner=Planner(), executor=Executor(), evidence_verifier=Verifier(),
            investigator=lambda data: replayed_calls.append(data) or {"findings": ["must not run"]},
            checkpoint_root=self.root, max_iterations=2, max_attempts=1,
        )
        with self.assertRaisesRegex(AutonomousControllerError, "outcome is uncertain"):
            replacement.resume("crash-during-investigation")
        self.assertEqual(replayed_calls, [])
        self.assertEqual(len(investigation_calls), 1)


    def _interrupt_investigation(self, task_id, investigator):
        class FailingExecutor(Executor):
            def execute(self, task, step):
                self.calls.append((task["task_id"], step["id"]))
                return {"status": "failed", "error": "controlled failure"}
        executor = FailingExecutor()
        controller = AutonomousTaskController(
            planner=Planner(), executor=executor, evidence_verifier=Verifier(),
            investigator=investigator, checkpoint_root=self.root,
            max_iterations=2, max_attempts=1,
        )
        with self.assertRaises(SimulatedProcessCrash):
            controller.run(task_id, "Reconcile an interrupted research operation")
        return executor

    def test_reconciles_completed_investigation_without_replaying_callback(self):
        calls = []
        def interrupted(data):
            calls.append(data)
            raise SimulatedProcessCrash("crash during investigator callback")
        original_executor = self._interrupt_investigation("investigation-resolve-completed", interrupted)
        intent_state = load_controller_checkpoint("investigation-resolve-completed", root=self.root)
        intent = intent_state["investigation_intent"]

        class SecondPlanner(Planner):
            def create_plan(self, objective, *, context=None):
                plan = super().create_plan(objective, context=context)
                plan["steps"][0]["id"] = "second-step"
                return plan

        replacement_calls = []
        replacement = AutonomousTaskController(
            planner=SecondPlanner(), executor=Executor(), evidence_verifier=Verifier(),
            investigator=lambda data: replacement_calls.append(data) or {"findings": ["must not replay"]},
            checkpoint_root=self.root, max_iterations=2, max_attempts=1,
        )
        class Resolver:
            resolver_id = "fixture-investigation-resolver-v1"
            def __call__(self, task_id, saved_intent):
                return {
                    "verified": True, "intent_id": saved_intent["id"],
                    "input_sha256": saved_intent["input_sha256"],
                    "resolver_id": self.resolver_id,
                    "outcome": "confirmed_completed",
                    "findings": ["recovered research result"],
                    "evidence": {"provider_lookup": "confirmed result by intent ID"},
                }
        result = replacement.reconcile_investigation(
            "investigation-resolve-completed", Resolver()
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(calls), 1)
        self.assertEqual(replacement_calls, [])
        self.assertEqual(result["investigations"][0]["findings"], ["recovered research result"])
        self.assertEqual(result["investigations"][0]["intent_id"], intent["id"])
        self.assertEqual(original_executor.calls, [("investigation-resolve-completed.i1", "one")])

    def test_confirmed_not_started_investigation_may_be_invoked_once_after_reconciliation(self):
        calls = []
        def interrupted(data):
            calls.append(data)
            raise SimulatedProcessCrash("crash before investigation result")
        self._interrupt_investigation("investigation-resolve-not-started", interrupted)

        class SecondPlanner(Planner):
            def create_plan(self, objective, *, context=None):
                plan = super().create_plan(objective, context=context)
                plan["steps"][0]["id"] = "second-step"
                return plan

        replacement_calls = []
        replacement = AutonomousTaskController(
            planner=SecondPlanner(), executor=Executor(), evidence_verifier=Verifier(),
            investigator=lambda data: replacement_calls.append(data) or {
                "findings": ["research executed after verified not-started proof"]
            },
            checkpoint_root=self.root, max_iterations=2, max_attempts=1,
        )
        class Resolver:
            resolver_id = "fixture-not-started-resolver-v1"
            def __call__(self, task_id, saved_intent):
                return {
                    "verified": True, "intent_id": saved_intent["id"],
                    "input_sha256": saved_intent["input_sha256"],
                    "resolver_id": self.resolver_id,
                    "outcome": "confirmed_not_started",
                    "evidence": {"provider_lookup": "no operation exists for intent ID"},
                }
        result = replacement.reconcile_investigation(
            "investigation-resolve-not-started", Resolver()
        )
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(replacement_calls), 1)
        self.assertEqual(result["investigations"][0]["findings"],
                         ["research executed after verified not-started proof"])


    def test_recovers_retry_exhausted_child_after_outer_checkpoint_crash(self):
        class FailingExecutor(Executor):
            def execute(self, task, step):
                self.calls.append((task["task_id"], step["id"]))
                return {"status": "failed", "error": "bounded failure"}
        first_executor = FailingExecutor()
        controller = self.make_controller(first_executor)
        real_run_task = controller_module.run_task
        def crash_after_child_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            self.assertEqual(result["status"], "blocked")
            raise SimulatedProcessCrash("outer controller crashed before processing retry exhaustion")
        with patch.object(controller_module, "run_task", side_effect=crash_after_child_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run("retry-exhaustion-recovery", "Recover a committed retry-exhaustion result")

        child = load_task_checkpoint("retry-exhaustion-recovery.i1", root=self.root)["task"]
        self.assertEqual(child["status"], "blocked")
        self.assertEqual(child["results"]["one"]["reason"], "supervisor_attempt_budget_exhausted")

        class SecondPlanner(Planner):
            def create_plan(self, objective, *, context=None):
                plan = super().create_plan(objective, context=context)
                plan["steps"][0]["id"] = "two"
                return plan
        investigation_calls = []
        second_executor = Executor()
        replacement = AutonomousTaskController(
            planner=SecondPlanner(), executor=second_executor, evidence_verifier=Verifier(),
            investigator=lambda data: investigation_calls.append(data) or {
                "findings": ["retry exhaustion root cause"]
            },
            checkpoint_root=self.root, max_iterations=2, max_attempts=2,
        )
        result = replacement.resume("retry-exhaustion-recovery")
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["action_count"], 2)
        self.assertEqual(len(investigation_calls), 1)
        self.assertEqual(first_executor.calls, [("retry-exhaustion-recovery.i1", "one")])
        self.assertEqual(second_executor.calls, [("retry-exhaustion-recovery.i2", "two")])


    def test_controller_adopts_failed_child_only_after_terminal_reconciliation(self):
        task_id = "controller-terminal-reconcile"
        executor = Executor()
        controller = self.make_controller(executor)
        real_run_task = controller_module.run_task
        def crash_after_child_commit(*args, **kwargs):
            result = real_run_task(*args, **kwargs)
            raise SimulatedProcessCrash("outer controller lost the child result")
        with patch.object(controller_module, "run_task", side_effect=crash_after_child_commit):
            with self.assertRaises(SimulatedProcessCrash):
                controller.run(task_id, "Adopt only a reconciled failed child")
        child_id = task_id + ".i1"
        child = load_task_checkpoint(child_id, root=self.root)["task"]
        child["status"] = "failed"
        child["completed_steps"] = []
        child["pending_steps"] = ["one"]
        child["results"] = {}
        child["failures"] = [{"step_id": "one", "error_type": "Interrupted", "message": "lost"}]
        save_task_checkpoint(child, root=self.root)

        class TerminalResolver:
            verifier_id = "terminal-recovery-fixture-v1"
            def __call__(self, task, step, checkpoint_sha256):
                return {
                    "verified": True, "task_id": task["task_id"],
                    "step_id": step["id"], "checkpoint_sha256": checkpoint_sha256,
                    "verifier_id": self.verifier_id, "outcome": "confirmed_applied",
                    "result": {
                        "status": "completed", "output": "recovered terminal effect",
                        "verification": {
                            "status": "verified", "verifier_id": "independent-fixture-v1",
                            "min_independent_sources": 2,
                        },
                    },
                    "evidence": {"source": "authoritative-terminal-fixture"},
                }
        reconciled = reconcile_terminal_task(
            child_id, TerminalResolver(), checkpoint_root=self.root,
        )
        self.assertEqual(reconciled["status"], "blocked")
        replacement_executor = Executor()
        result = self.make_controller(replacement_executor).resume(task_id)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["action_count"], 1)
        self.assertEqual(replacement_executor.calls, [])

    def test_failed_or_blocked_child_checkpoint_is_never_retried_automatically(self):
        for child_status in ("failed", "blocked"):
            with self.subTest(child_status=child_status):
                task_id = f"terminal-child-{child_status}"
                executor = Executor()
                controller = self.make_controller(executor)
                real_run_task = controller_module.run_task

                def crash_after_task_commit(*args, **kwargs):
                    result = real_run_task(*args, **kwargs)
                    raise SimulatedProcessCrash("crash before outer commit")

                with patch.object(controller_module, "run_task", side_effect=crash_after_task_commit):
                    with self.assertRaises(SimulatedProcessCrash):
                        controller.run(task_id, "Preserve terminal child state")

                child = load_task_checkpoint(f"{task_id}.i1", root=self.root)["task"]
                child["status"] = child_status
                save_task_checkpoint(child, root=self.root)

                replacement_executor = Executor()
                with self.assertRaisesRegex(AutonomousControllerError, "Child task is terminal"):
                    self.make_controller(replacement_executor).resume(task_id)
                self.assertEqual(replacement_executor.calls, [])
                self.assertEqual(len(executor.calls), 1)

if __name__ == "__main__":
    unittest.main()
