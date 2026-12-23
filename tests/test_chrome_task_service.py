import copy
import json
import tempfile
import threading
import unittest
from pathlib import Path

from model_gateway import ModelResponse
from task_planner import TaskPlanningError
from chrome_task_service import (
    ChromeTaskService,
    ChromeTaskServiceError,
    StepApprovalRegistry,
)


def sample_plan(objective):
    return {
        "schema": "cyber-ia2-plan-v1",
        "schema_version": 1,
        "plan_id": "chrome-task-plan-001",
        "objective": objective,
        "assumptions": [],
        "knowledge_assessment": {"available_skills": [], "gaps": []},
        "research": {"required": False, "questions": []},
        "subtasks": [{
            "id": "inspect_git",
            "objective": "Inspect the repository status",
            "description": "Use only the authorized git.status capability and report its observed result.",
            "depends_on": [],
            "skill_ids": [],
            "agent_role": "git_inspector",
            "required_capabilities": [],
            "allowed_tools": ["git.status"],
            "expected_evidence": ["The result returned by git.status."],
            "acceptance": {"checks": [
                {"path": "status", "operator": "equals", "value": "completed"},
                {"path": "output", "operator": "non_empty"},
            ]},
            "budget": {
                "max_attempts": 1,
                "max_model_turns": 1,
                "max_tool_calls": 1,
                "time_limit_seconds": 30,
            },
            "stop_conditions": ["The configured workspace is not a Git repository."],
        }],
    }


class FakePlannerGateway:
    provider = "chatgpt-web"
    model = "chatgpt-web-session"

    def __init__(self, plan):
        self.plan = copy.deepcopy(plan)
        self.calls = []

    def generate(self, messages, *, tools=None, options=None):
        self.calls.append({"messages": copy.deepcopy(messages), "tools": tools})
        return ModelResponse(content=json.dumps(self.plan), provider=self.provider, model=self.model)


class FakeExecutor:
    provider = "test-executor"
    model = "deterministic-git-status"

    def __init__(self):
        self.calls = 0

    def execute(self, task, step):
        self.calls += 1
        self.asserted_task_id = task["task_id"]
        return {
            "status": "completed",
            "output": "## codex/test\n",
            "claims": [{
                "id": "git-status-observed",
                "statement": "The authorized git.status capability returned the recorded status.",
                "evidence": [],
            }],
            "evidence_refs": [{"type": "tool_invocation", "tool": "git.status", "success": True}],
        }


class FakeEvidenceVerifier:
    verifier_id = "test-independent-verifier"
    min_independent_sources = 2

    def __init__(self):
        self.calls = 0

    def verify(self, result):
        self.calls += 1
        return {
            "status": "verified",
            "verifier_id": self.verifier_id,
            "min_independent_sources": self.min_independent_sources,
            "claims": [{"claim_id": "git-status-observed", "status": "verified"}],
        }


class WeakEvidenceVerifier(FakeEvidenceVerifier):
    min_independent_sources = 1


class ChromeTaskServiceTests(unittest.TestCase):
    def make_service(self, root, *, mode="supervised", plan=None, max_total_tool_calls=12,
                     verifier="default", executor=None):
        objective = "Inspect the configured repository and report its Git status."
        gateway = FakePlannerGateway(plan or sample_plan(objective))
        executor = executor or FakeExecutor()
        evidence_verifier = FakeEvidenceVerifier() if verifier == "default" else verifier
        service = ChromeTaskService(
            session_task_id="chrome-session-001",
            mode=mode,
            planner_gateway=gateway,
            executors_by_role={"git_inspector": executor},
            evidence_verifier=evidence_verifier,
            available_tools={"git.status"},
            allowed_tools_by_role={"git_inspector": {"git.status"}},
            checkpoint_root=root,
            max_total_tool_calls=max_total_tool_calls,
        )
        return service, executor, evidence_verifier, gateway, objective

    def test_supervised_task_waits_for_exact_step_approval_then_runs_core_orchestrator(self):
        with tempfile.TemporaryDirectory() as directory:
            service, executor, verifier, gateway, objective = self.make_service(directory)
            submitted = service.submit(
                "chrome-session-001.input-001", objective,
                context={"session_task_id": "chrome-session-001", "input_id": "input-001"},
                scope={"access": "read-only"},
                constraints=["Use only git.status."],
            )

            self.assertEqual(submitted["task"]["status"], "blocked")
            self.assertEqual(submitted["task"]["results"]["inspect_git"]["reason"], "human_approval_required")
            self.assertEqual(executor.calls, 0)
            self.assertEqual(verifier.calls, 0)
            pending = submitted["pending_approval"]
            self.assertEqual(pending["task_id"], "chrome-session-001.input-001")
            self.assertEqual(pending["step_id"], "inspect_git")
            self.assertEqual(pending["allowed_tools"], ["git.status"])
            self.assertEqual(len(gateway.calls), 1)

            completed = service.approve_and_resume(
                "chrome-session-001.input-001", pending["approval_id"],
            )
            self.assertEqual(completed["task"]["status"], "completed")
            self.assertEqual(completed["task"]["completed_steps"], ["inspect_git"])
            self.assertEqual(completed["task"]["execution"]["provider"], "test-executor")
            self.assertEqual(completed["task"]["execution"]["model"], "deterministic-git-status")
            self.assertEqual(completed["task"]["context"]["planner_provider"], "chatgpt-web")
            self.assertEqual(executor.calls, 1)
            self.assertEqual(verifier.calls, 1)
            self.assertIsNone(completed["pending_approval"])
            self.assertTrue((Path(directory) / "chrome-session-001.input-001.json").is_file())

    def test_rejecting_pending_step_cancels_checkpoint_and_allows_a_new_task(self):
        with tempfile.TemporaryDirectory() as directory:
            service, executor, _, _, objective = self.make_service(directory)
            execution_id = "chrome-session-001.input-rejected"
            submitted = service.submit(execution_id, objective)
            pending = submitted["pending_approval"]
            self.assertEqual(submitted["task"]["status"], "blocked")

            rejected = service.reject_approval(execution_id, pending["approval_id"])
            self.assertEqual(rejected["task_status"], "cancelled")
            self.assertEqual(rejected["task"]["status"], "cancelled")
            self.assertIsNone(rejected["pending_approval"])
            self.assertEqual(executor.calls, 0)

            from task_contract import load_task_checkpoint
            checkpoint = load_task_checkpoint(execution_id, root=directory)
            self.assertEqual(checkpoint["task"]["status"], "cancelled")

            next_task = service.submit("chrome-session-001.input-next", objective)
            self.assertEqual(next_task["task"]["status"], "blocked")
            self.assertIsNotNone(next_task["pending_approval"])

    def test_session_cancellation_revokes_pending_approval_and_cancels_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            service, executor, _, _, objective = self.make_service(directory)
            execution_id = "chrome-session-001.input-stop-pending"
            submitted = service.submit(execution_id, objective)
            self.assertEqual(submitted["task"]["status"], "blocked")
            self.assertIsNotNone(submitted["pending_approval"])

            cancelled = service.cancel(execution_id)
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertIsNone(service.approvals.pending_for_task(execution_id))
            self.assertEqual(executor.calls, 0)

            from task_contract import load_task_checkpoint
            saved = load_task_checkpoint(execution_id, root=directory)["task"]
            self.assertEqual(saved["status"], "cancelled")

    def test_cancellation_at_dispatch_boundary_prevents_executor_invocation(self):
        with tempfile.TemporaryDirectory() as directory:
            service, executor, _, _, objective = self.make_service(
                directory, mode="autonomous",
            )
            execution_id = "chrome-session-001.input-dispatch-stop"
            signal = service._cancellation_event(execution_id)
            original_begin_step = signal.begin_step

            def cancel_at_dispatch(step_id):
                signal.set()
                return original_begin_step(step_id)

            signal.begin_step = cancel_at_dispatch
            submitted = service.submit(execution_id, objective)

            self.assertEqual(submitted["task"]["status"], "cancelled")
            self.assertIsNone(submitted["task"]["inflight_step"])
            self.assertEqual(executor.calls, 0)

    def test_session_cancellation_during_executor_preserves_result_without_next_step(self):
        with tempfile.TemporaryDirectory() as directory:
            entered = threading.Event()
            release = threading.Event()
            class BlockingExecutor:
                provider = "blocking-executor"
                model = "blocking-model"
                def __init__(self):
                    self.calls = 0
                def execute(self, task, step):
                    self.calls += 1
                    entered.set()
                    if not release.wait(2):
                        raise RuntimeError("test executor release timed out")
                    return {
                        "status": "completed",
                        "output": "executor returned before cancellation was committed",
                        "claims": [{
                            "id": "git-status-observed",
                            "statement": "The result was observed.",
                            "evidence": [],
                        }],
                    }

            executor = BlockingExecutor()
            objective = "Inspect the configured repository and report its Git status."
            plan = sample_plan(objective)
            second_step = copy.deepcopy(plan["subtasks"][0])
            second_step["id"] = "verify_git"
            second_step["depends_on"] = ["inspect_git"]
            plan["subtasks"].append(second_step)
            service, _, _, _, objective = self.make_service(
                directory, mode="autonomous", executor=executor, plan=plan,
            )
            execution_id = "chrome-session-001.input-stop-running"
            submitted = {}
            submitter = threading.Thread(target=lambda: submitted.setdefault(
                "result", service.submit(execution_id, objective)
            ))
            submitter.start()
            self.assertTrue(entered.wait(1))

            cancelled = {}
            stopper = threading.Thread(target=lambda: cancelled.setdefault(
                "task", service.cancel(execution_id)
            ))
            stopper.start()
            deadline = __import__("time").monotonic() + 1
            while not service._cancellation_event(execution_id).is_set() and __import__("time").monotonic() < deadline:
                __import__("time").sleep(0.005)
            self.assertTrue(service._cancellation_event(execution_id).is_set())
            release.set()
            submitter.join(2)
            stopper.join(2)
            self.assertFalse(submitter.is_alive())
            self.assertFalse(stopper.is_alive())

            result = submitted["result"]["task"]
            self.assertEqual(result["status"], "cancelled")
            self.assertEqual(result["completed_steps"], ["inspect_git"])
            self.assertEqual(result["results"]["inspect_git"]["output"],
                             "executor returned before cancellation was committed")
            self.assertEqual(executor.calls, 1)
            self.assertEqual(cancelled["task"]["status"], "cancelled")

    def test_cancellation_does_not_hide_uncertain_inflight_executor_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            entered = threading.Event()
            release = threading.Event()
            class UncertainExecutor:
                provider = "uncertain-executor"
                model = "uncertain-model"
                def execute(self, task, step):
                    entered.set()
                    if not release.wait(2):
                        raise RuntimeError("test executor release timed out")
                    raise RuntimeError("connection lost after dispatch")

            service, _, _, _, objective = self.make_service(
                directory, mode="autonomous", executor=UncertainExecutor(),
            )
            execution_id = "chrome-session-001.input-stop-uncertain"
            errors = {}
            def submit():
                try:
                    service.submit(execution_id, objective)
                except Exception as error:
                    errors["error"] = error
            submitter = threading.Thread(target=submit)
            submitter.start()
            self.assertTrue(entered.wait(1))

            cancelled = {}
            stopper = threading.Thread(target=lambda: cancelled.setdefault(
                "task", service.cancel(execution_id)
            ))
            stopper.start()
            deadline = __import__("time").monotonic() + 1
            while not service._cancellation_event(execution_id).is_set() and __import__("time").monotonic() < deadline:
                __import__("time").sleep(0.005)
            self.assertTrue(service._cancellation_event(execution_id).is_set())
            release.set()
            submitter.join(2)
            stopper.join(2)
            self.assertFalse(submitter.is_alive())
            self.assertFalse(stopper.is_alive())
            self.assertIn("error", errors)

            from task_contract import load_task_checkpoint
            saved = load_task_checkpoint(execution_id, root=directory)["task"]
            self.assertEqual(saved["status"], "blocked")
            self.assertEqual(saved["inflight_step"], "inspect_git")
            self.assertEqual(cancelled["task"]["status"], "blocked")

    def test_autonomous_mode_executes_without_human_step_approval_but_keeps_verification(self):
        with tempfile.TemporaryDirectory() as directory:
            service, executor, verifier, _, objective = self.make_service(
                directory, mode="autonomous",
            )
            result = service.submit("chrome-session-001.input-002", objective)
            self.assertEqual(result["task"]["status"], "completed")
            self.assertEqual(executor.calls, 1)
            self.assertEqual(verifier.calls, 1)
            self.assertIsNone(result["pending_approval"])

    def test_evidence_verifier_is_mandatory_and_cannot_weaken_two_source_policy(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ChromeTaskServiceError):
                self.make_service(directory, verifier=None)
            with self.assertRaisesRegex(ChromeTaskServiceError, "two independently authenticated evidence groups"):
                self.make_service(directory, verifier=WeakEvidenceVerifier())

    def test_plan_cannot_exceed_session_tool_call_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            objective = "Inspect the configured repository and report its Git status."
            plan = sample_plan(objective)
            second = copy.deepcopy(plan["subtasks"][0])
            second["id"] = "inspect_git_again"
            second["depends_on"] = ["inspect_git"]
            plan["subtasks"].append(second)
            service, executor, _, _, _ = self.make_service(
                directory, plan=plan, max_total_tool_calls=1,
            )
            with self.assertRaisesRegex(TaskPlanningError, "session-wide tool-call budget"):
                service.submit("chrome-session-001.input-budget", objective)
            self.assertEqual(executor.calls, 0)

    def test_planner_cannot_request_tools_outside_the_session_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            objective = "Inspect the configured repository and report its Git status."
            plan = sample_plan(objective)
            plan["subtasks"][0]["allowed_tools"] = ["shell"]
            service, executor, _, _, _ = self.make_service(directory, plan=plan)
            with self.assertRaises(TaskPlanningError):
                service.submit("chrome-session-001.input-forbidden", objective)
            self.assertEqual(executor.calls, 0)

    def test_approval_is_one_use_and_bound_to_exact_step_content(self):
        registry = StepApprovalRegistry()
        task = {"task_id": "chrome-session-001.input-003", "objective": "Inspect Git status"}
        step = {"id": "inspect_git", "description": "Read Git status", "allowed_tools": ["git.status"]}
        pending = registry.request(task, step)
        registry.approve(pending["approval_id"], task["task_id"])
        changed_step = dict(step, description="Run a different operation")
        self.assertFalse(registry.consume(task, changed_step))
        self.assertTrue(registry.consume(task, step))
        self.assertFalse(registry.consume(task, step))

    def test_approval_cannot_be_reused_for_another_execution(self):
        registry = StepApprovalRegistry()
        task = {"task_id": "chrome-session-001.input-004", "objective": "Inspect Git status"}
        step = {"id": "inspect_git", "description": "Read Git status", "allowed_tools": ["git.status"]}
        pending = registry.request(task, step)
        with self.assertRaises(ChromeTaskServiceError):
            registry.approve(pending["approval_id"], "another-execution")


if __name__ == "__main__":
    unittest.main()
