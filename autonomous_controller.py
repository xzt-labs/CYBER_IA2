"""Bounded autonomous control built on the existing planner, supervisor and orchestrator.

This module deliberately owns only the outer investigate/replan policy. Task
contracts, retries, evidence gates and durable step execution remain delegated
to the existing components. Its own checkpoint stores only outer-loop state and
never replays an uncertain in-flight executor invocation.
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import math
import time
from typing import Any, Callable

from execution_attempt_budget import ExecutionAttemptBudget
from autonomous_controller_checkpoint import AutonomousControllerCheckpointError, load_controller_checkpoint, save_controller_checkpoint
from experience_integration import record_iteration_experience
from task_contract import TaskContractError, create_task, load_task_checkpoint
from recovery_checkpoint import RecoveryCheckpointError
from result_comparator import compare_result
from task_orchestrator import run_task, resume_task
from task_supervisor import SupervisedStepExecutor
from execution_resource_budget import ResourceBudgetError


class AutonomousControllerError(ValueError):
    """Invalid autonomous-controller configuration or input."""


def _fingerprint(value: Any) -> str:
    try:
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise AutonomousControllerError("Plan must contain finite JSON data.") from error
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _retry_exhaustion_is_investigable(task_result: dict[str, Any]) -> bool:
    """Permit investigation after bounded executor/acceptance failure only.

    Never replan around an indeterminate/rejected evidence verdict, missing
    verifier, approval block, or any other policy-level blocked result.
    """
    pending = task_result.get("pending_steps", [])
    results = task_result.get("results", {})
    if not isinstance(pending, list) or not pending:
        return False
    for step_id in pending:
        result = results.get(step_id)
        if not isinstance(result, dict) or result.get("reason") != "supervisor_attempt_budget_exhausted":
            return False
        supervision = result.get("supervision", {})
        attempts = supervision.get("attempts", []) if isinstance(supervision, dict) else []
        if not isinstance(attempts, list) or not attempts:
            return False
        for attempt in attempts:
            if not isinstance(attempt, dict) or attempt.get("verification") is not None:
                return False
            if attempt.get("executor_status") not in {"failed", "completed"}:
                return False
    return True


class AutonomousTaskController:
    """Plan, execute under supervision, investigate failures and replan safely.

    The planner must expose create_plan(objective, context=...) and
    to_task_steps(plan). The investigator is a separate callback that returns
    a non-empty findings value. Evidence verification is mandatory and is
    delegated to SupervisedStepExecutor for every planned subtask.

    Only tasks whose orchestrator status is 'failed' are eligible for
    investigation/replanning. 'blocked' means a policy, approval, missing
    adapter, or indeterminate proof gate stopped execution and is never
    bypassed by an automatic retry.
    """

    def __init__(
        self, *, planner, executor, evidence_verifier,
        investigator: Callable[[dict[str, Any]], dict[str, Any]],
        ledger=None, checkpoint_root=None,
        max_iterations: int = 3, max_actions: int = 24,
        max_wall_seconds: float = 1800, max_attempts: int = 2,
        max_planner_calls: int = 10, max_investigation_calls: int = 8,
        resource_budget=None,
    ):
        if not callable(getattr(planner, "create_plan", None)) or not callable(
            getattr(planner, "to_task_steps", None)
        ):
            raise AutonomousControllerError("planner must implement create_plan and to_task_steps.")
        if executor is None or not callable(getattr(executor, "execute", None)):
            raise AutonomousControllerError("executor must implement execute(task, step).")
        if evidence_verifier is None or not callable(getattr(evidence_verifier, "verify", None)):
            raise AutonomousControllerError("An independent evidence verifier is mandatory.")
        minimum = getattr(evidence_verifier, "min_independent_sources", None)
        if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 2:
            raise AutonomousControllerError("The evidence verifier must require at least two independent sources.")
        if not callable(investigator):
            raise AutonomousControllerError("investigator must be callable.")
        for name, value, upper in (
            ("max_iterations", max_iterations, 10),
            ("max_actions", max_actions, 256),
            ("max_attempts", max_attempts, 8),
            ("max_planner_calls", max_planner_calls, 64),
            ("max_investigation_calls", max_investigation_calls, 64),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
                raise AutonomousControllerError(f"{name} must be between 1 and {upper}.")
        if (isinstance(max_wall_seconds, bool)
                or not isinstance(max_wall_seconds, (int, float))
                or not 1 <= max_wall_seconds <= 86400):
            raise AutonomousControllerError("max_wall_seconds must be between 1 and 86400.")
        self.planner = planner
        self.executor = executor
        self.evidence_verifier = evidence_verifier
        self.investigator = investigator
        self.ledger = ledger
        self.checkpoint_root = checkpoint_root
        self.max_iterations = max_iterations
        self.max_actions = max_actions
        self.max_wall_seconds = float(max_wall_seconds)
        self.max_attempts = max_attempts
        self.max_planner_calls = max_planner_calls
        self.max_investigation_calls = max_investigation_calls
        self.resource_budget = resource_budget

    def resume(self, task_id: str) -> dict[str, Any]:
        """Resume at a safe boundary or adopt a fully committed verified child task."""
        try:
            state = load_controller_checkpoint(task_id, root=self.checkpoint_root)
        except AutonomousControllerCheckpointError as error:
            raise AutonomousControllerError("Controller checkpoint is missing or invalid.") from error
        if state.get("status") != "running":
            raise AutonomousControllerError("Controller checkpoint is not resumable.")
        if state.get("phase") == "executing":
            return self._resume_executing_iteration(task_id, state)
        if state.get("phase") == "investigating":
            intent = state.get("investigation_intent") or {}
            intent_id = intent.get("id", "unknown") if isinstance(intent, dict) else "unknown"
            raise AutonomousControllerError(
                "Investigation outcome is uncertain (intent "
                f"{intent_id}); automatic replay is disabled. Reconcile the investigation "
                "result explicitly before continuing."
            )
        if state.get("phase") not in {"ready", "planning"}:
            raise AutonomousControllerError(
                "Automatic resume is unsafe: reconcile any in-flight task through task_orchestrator first."
            )
        return self.run(
            task_id, state["objective"], scope=state.get("scope"),
            constraints=state.get("constraints"), context=state.get("base_context"),
            _resume_state=state,
        )

    def reconcile_investigation(self, task_id: str, resolver) -> dict[str, Any]:
        """Resolve an interrupted investigator call without blind callback replay.

        The resolver is a trusted adapter that binds its proof to the persisted
        intent ID and input hash. It may confirm a completed result, confirm that
        the call never started, or report an unknown outcome.
        """
        resolver_id = getattr(resolver, "resolver_id", None)
        if not isinstance(resolver_id, str) or not resolver_id.strip() or not callable(resolver):
            raise AutonomousControllerError("A callable resolver with a stable resolver_id is required.")
        try:
            state = load_controller_checkpoint(task_id, root=self.checkpoint_root)
        except AutonomousControllerCheckpointError as error:
            raise AutonomousControllerError("Controller checkpoint is missing or invalid.") from error
        if state.get("status") != "running" or state.get("phase") != "investigating":
            raise AutonomousControllerError("Controller is not waiting for investigation reconciliation.")
        if state.get("resource_budget_id") != getattr(self.resource_budget, "budget_id", None):
            raise AutonomousControllerError("Investigation reconciliation must use the same persisted global resource budget ID.")
        intent = state.get("investigation_intent")
        if not isinstance(intent, dict):
            raise AutonomousControllerError("Investigation intent is missing or malformed.")
        intent_id = intent.get("id")
        input_data = intent.get("input")
        input_sha256 = intent.get("input_sha256")
        if (not isinstance(intent_id, str) or not intent_id
                or not isinstance(input_data, dict)
                or _fingerprint(input_data) != input_sha256):
            raise AutonomousControllerError("Persisted investigation intent cannot be validated.")
        try:
            proof = resolver(task_id, copy.deepcopy(intent))
        except Exception as error:
            raise AutonomousControllerError(
                "Investigation resolver failed; the original investigation will not be replayed."
            ) from error
        if (not isinstance(proof, dict) or proof.get("verified") is not True
                or proof.get("intent_id") != intent_id
                or proof.get("input_sha256") != input_sha256
                or proof.get("resolver_id") != resolver_id
                or proof.get("outcome") not in {
                    "confirmed_completed", "confirmed_not_started", "unknown"
                }
                or not isinstance(proof.get("evidence"), dict)
                or not proof["evidence"]):
            raise AutonomousControllerError("Investigation reconciliation proof is invalid or unbound.")

        outcome = proof["outcome"]
        budget_operation_id = intent.get("resource_budget_operation_id")
        if self.resource_budget is not None and not isinstance(budget_operation_id, str):
            raise AutonomousControllerError(
                "Investigation checkpoint lacks its durable resource reservation identity."
            )
        if self.resource_budget is not None and isinstance(budget_operation_id, str):
            budget_status = self.resource_budget.operation_status(budget_operation_id)
            if outcome == "confirmed_completed":
                if budget_status is None:
                    raise AutonomousControllerError(
                        "Completed investigation has no durable resource reservation."
                    )
                if budget_status["status"] == "reserved":
                    self.resource_budget.settle_tool_call(budget_operation_id)
            elif outcome == "confirmed_not_started" and budget_status is not None:
                if budget_status["status"] == "reserved":
                    self.resource_budget.settle(budget_operation_id, {"tool_calls": 0})
        if outcome == "unknown":
            state["status"] = "blocked"
            state["phase"] = "terminal"
            state["stop_reason"] = "investigation_outcome_unknown"
            state["investigation_intent"]["status"] = "reconciliation_unknown"
            state["investigation_intent"]["reconciliation"] = {
                "resolver_id": resolver_id, "evidence": copy.deepcopy(proof["evidence"]),
            }
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
            return state

        if outcome == "confirmed_completed":
            findings = proof.get("findings")
            if not isinstance(findings, (dict, list)) or not findings:
                raise AutonomousControllerError(
                    "A completed investigation proof must contain non-empty findings."
                )
            investigation = {
                "findings": copy.deepcopy(findings),
                "reconciled": True, "intent_id": intent_id,
                "resolver_id": resolver_id, "evidence": copy.deepcopy(proof["evidence"]),
            }
        else:
            # A trusted resolver proved that the previous call never began.
            # Persist the same correlation ID before safely invoking it now.
            state["investigation_intent"]["status"] = "started"
            state["investigation_intent"]["reconciled_not_started_by"] = resolver_id
            state["investigation_intent"]["reconciliation_evidence"] = copy.deepcopy(proof["evidence"])
            retry_number = int(state["investigation_intent"].get("resource_retry_count", 0)) + 1
            state["investigation_intent"]["resource_retry_count"] = retry_number
            retry_operation_id = f"investigator:{task_id}:{intent_id}:retry{retry_number}"
            state["investigation_intent"]["resource_budget_operation_id"] = retry_operation_id
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
            if self.resource_budget is not None:
                try:
                    self.resource_budget.reserve_tool_call(retry_operation_id)
                except ResourceBudgetError as error:
                    raise AutonomousControllerError("Global resource budget exhausted before investigation retry.") from error
            try:
                investigation = self.investigator(copy.deepcopy(input_data))
                if self.resource_budget is not None:
                    self.resource_budget.settle_tool_call(retry_operation_id)
            except Exception as error:
                raise AutonomousControllerError(
                    "Investigator failed after confirmed-not-started reconciliation; resolve the same intent again."
                ) from error
            if not isinstance(investigation, dict) or not investigation.get("findings"):
                state["status"] = "blocked"
                state["phase"] = "terminal"
                state["stop_reason"] = "investigation_produced_no_findings"
                save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
                return state

        state["investigations"].append(investigation)
        previous_context = dict(state.get("previous_context", {}))
        previous_context["latest_investigation"] = investigation
        if state.get("iterations"):
            previous_context["latest_failure"] = state["iterations"][-1]
        state["previous_context"] = previous_context
        state["investigation_intent"] = None
        state["phase"] = "ready"
        save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
        return self.run(
            task_id, state["objective"], scope=state.get("scope"),
            constraints=state.get("constraints"), context=state.get("base_context"),
            _resume_state=state,
        )

    def _recover_retryable_blocked_child(self, task_id: str, state: dict[str, Any],
                                         task: dict[str, Any]) -> dict[str, Any]:
        """Continue the outer loop after a fully recorded supervisor retry exhaustion."""
        child_id = state.get("active_task_id")
        iteration = state.get("iteration")
        expected_config = {
            "max_iterations": self.max_iterations, "max_actions": self.max_actions,
            "max_wall_seconds": self.max_wall_seconds, "max_attempts": self.max_attempts,
            "max_planner_calls": self.max_planner_calls,
            "max_investigation_calls": self.max_investigation_calls,
        }
        if (state.get("task_id") != task_id or state.get("config") != expected_config
                or isinstance(iteration, bool) or not isinstance(iteration, int) or iteration < 1
                or not isinstance(state.get("task_ids"), list)
                or state["task_ids"].count(child_id) != 1
                or not isinstance(state.get("seen_plan_fingerprints"), list)):
            raise AutonomousControllerError("Outer controller checkpoint bindings are inconsistent.")
        context = task.get("context", {})
        if (task.get("inflight_step") is not None
                or task.get("status") != "blocked"
                or not _retry_exhaustion_is_investigable(task)
                or task.get("task_id") != child_id
                or task.get("objective") != state.get("objective")
                or task.get("scope") != (state.get("scope") if state.get("scope") is not None else {})
                or task.get("constraints") != (state.get("constraints") if state.get("constraints") is not None else [])
                or not isinstance(context, dict)
                or context.get("autonomous_parent_task_id") != task_id
                or context.get("autonomous_iteration") != iteration):
            raise AutonomousControllerError(
                "Blocked child is not a fully recorded retry-exhaustion boundary; reconcile it explicitly."
            )
        plan = task.get("plan")
        if not isinstance(plan, list) or not plan:
            raise AutonomousControllerError("Retry-exhausted child has no valid plan.")
        plan_sha256 = _fingerprint(plan)
        if (context.get("plan_sha256") != plan_sha256
                or plan_sha256 not in state.get("seen_plan_fingerprints", [])):
            raise AutonomousControllerError("Retry-exhausted child plan binding is inconsistent.")
        attempts_count = 0
        for result in task.get("results", {}).values():
            if not isinstance(result, dict):
                raise AutonomousControllerError("Retry-exhausted child results are malformed.")
            supervision = result.get("supervision", {})
            attempts = supervision.get("attempts", []) if isinstance(supervision, dict) else []
            if (not isinstance(attempts, list)
                    or any(not isinstance(item, dict) for item in attempts)
                    or (isinstance(supervision, dict)
                        and supervision.get("active_attempt") is not None)):
                raise AutonomousControllerError("Retry-exhausted child has an uncertain attempt.")
            for index, attempt in enumerate(attempts, start=1):
                if (isinstance(attempt.get("attempt"), bool)
                        or attempt.get("attempt") != index
                        or attempt.get("executor_status") not in {"completed", "failed"}
                        or not isinstance(attempt.get("comparison"), dict)):
                    raise AutonomousControllerError("Retry-exhausted child attempt history is inconsistent.")
            attempts_count += len(attempts)
        baseline = state.get("action_count")
        if (isinstance(baseline, bool) or not isinstance(baseline, int)
                or baseline < 0 or baseline + attempts_count > self.max_actions):
            raise AutonomousControllerError("Retry-exhausted child exceeds the global attempt budget.")
        state["action_count"] = baseline + attempts_count
        state["executor_attempt_count"] = state["action_count"]
        iteration_record = {
            "iteration": iteration, "task_id": child_id, "status": task["status"],
            "completed_steps": list(task.get("completed_steps", [])),
            "pending_steps": list(task.get("pending_steps", [])),
            "failures": copy.deepcopy(task.get("failures", [])),
            "results": copy.deepcopy(task.get("results", {})),
            "plan_sha256": plan_sha256,
        }
        state["iterations"].append(iteration_record)
        state["active_task_id"] = None
        if self.ledger is not None:
            try:
                record_iteration_experience(
                    ledger=self.ledger, task=task, steps=plan,
                    result=task, iteration=iteration,
                )
            except Exception as error:
                raise AutonomousControllerError("Could not persist retry-exhaustion experience.") from error
        if (state["action_count"] >= self.max_actions
                or iteration >= self.max_iterations
                or state.get("investigation_call_count", 0) >= self.max_investigation_calls):
            state["status"] = "exhausted"
            state["phase"] = "terminal"
            state["stop_reason"] = (
                "action_limit" if state["action_count"] >= self.max_actions
                else "iteration_limit" if iteration >= self.max_iterations
                else "investigation_call_limit"
            )
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
            return state

        investigation_input = {
            "task_id": task_id, "objective": state["objective"],
            "failed_iteration": iteration_record,
            "prior_investigations": state["investigations"],
            "remaining_actions": self.max_actions - state["action_count"],
        }
        state["investigation_call_count"] += 1
        investigation_id = _fingerprint({
            "task_id": task_id, "iteration": iteration,
            "child_task_id": child_id, "input": investigation_input,
        })
        state["investigation_intent"] = {
            "id": investigation_id, "iteration": iteration,
            "child_task_id": child_id,
            "input_sha256": _fingerprint(investigation_input),
            "input": copy.deepcopy(investigation_input), "status": "started",
        }
        state["phase"] = "investigating"
        save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
        started = time.monotonic()
        investigation = self.investigator(copy.deepcopy(investigation_input))
        if not isinstance(investigation, dict) or not investigation.get("findings"):
            state["status"] = "blocked"
            state["phase"] = "terminal"
            state["stop_reason"] = "investigation_produced_no_findings"
            state["investigation_intent"]["status"] = "returned_without_findings"
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
            return state
        state["investigations"].append(investigation)
        previous_context = dict(state.get("previous_context", {}))
        previous_context.update({
            "latest_investigation": investigation,
            "latest_failure": iteration_record,
        })
        state["previous_context"] = previous_context
        state["investigation_intent"] = None
        state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started
        state["phase"] = "ready"
        save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
        return self.run(
            task_id, state["objective"], scope=state.get("scope"),
            constraints=state.get("constraints"), context=state.get("base_context"),
            _resume_state=state,
        )

    def _resume_executing_iteration(self, task_id: str, state: dict[str, Any]) -> dict[str, Any]:
        """Resume a child only at a durable boundary between supervisor attempts."""
        child_id = state.get("active_task_id")
        if not isinstance(child_id, str) or child_id != f"{task_id}.i{state.get('iteration')}":
            raise AutonomousControllerError("Active child task identity is invalid.")
        try:
            restored = load_task_checkpoint(child_id, root=self.checkpoint_root)
        except (RecoveryCheckpointError, TaskContractError, OSError) as error:
            raise AutonomousControllerError(
                "Active child checkpoint is missing or invalid; reconcile the child state explicitly."
            ) from error
        child = restored["task"]
        if child.get("status") == "completed":
            return self._adopt_committed_iteration(task_id, state)
        if (child.get("status") == "blocked"
                and child.get("inflight_step") is None
                and _retry_exhaustion_is_investigable(child)):
            return self._recover_retryable_blocked_child(task_id, state, child)
        if child.get("status") == "failed":
            raise AutonomousControllerError(
                "Child task is terminal (failed); reconcile its recorded result explicitly."
            )
        if child.get("status") == "blocked":
            reconciled = any(
                isinstance(item, dict)
                and item.get("type") in {
                    "inflight_reconciliation", "terminal_task_reconciliation"
                }
                and item.get("outcome") in {"confirmed_not_applied", "confirmed_applied"}
                for item in child.get("decisions", [])
            )
            if not reconciled:
                raise AutonomousControllerError(
                    "Child task is terminal (blocked); reconcile its recorded result explicitly."
                )
        elif child.get("status") != "running":
            raise AutonomousControllerError(
                "Active child is not resumable; reconcile it explicitly."
            )
        inflight = child.get("inflight_step")
        if inflight is not None:
            partial = child.get("results", {}).get(inflight, {})
            supervision = partial.get("supervision", {}) if isinstance(partial, dict) else {}
            if (not isinstance(supervision, dict)
                    or supervision.get("status") != "in_progress"
                    or supervision.get("active_attempt") is not None):
                raise AutonomousControllerError(
                    "A supervisor attempt may still have an external effect; reconcile it before resume."
                )
        attempt_count = 0
        for partial in child.get("results", {}).values():
            if not isinstance(partial, dict):
                raise AutonomousControllerError("Child result history is malformed.")
            supervision = partial.get("supervision", {})
            attempts = supervision.get("attempts", []) if isinstance(supervision, dict) else []
            if (not isinstance(attempts, list)
                    or any(not isinstance(item, dict) for item in attempts)):
                raise AutonomousControllerError("Persisted supervisor attempt history is malformed.")
            for index, attempt in enumerate(attempts, start=1):
                if (isinstance(attempt.get("attempt"), bool)
                        or attempt.get("attempt") != index
                        or attempt.get("executor_status") not in {"completed", "failed", "blocked"}
                        or not isinstance(attempt.get("comparison"), dict)):
                    raise AutonomousControllerError("Persisted supervisor attempt history is inconsistent.")
            attempt_count += len(attempts)
        baseline = state.get("action_count")
        if (isinstance(baseline, bool) or not isinstance(baseline, int)
                or baseline < 0 or baseline + attempt_count > self.max_actions):
            raise AutonomousControllerError("Restored supervisor attempts exceed the global executor budget.")
        budgeted = ExecutionAttemptBudget(
            self.executor, max_attempts=self.max_actions,
            initial_attempts=baseline + attempt_count,
        )
        supervised = SupervisedStepExecutor(
            budgeted, max_attempts=self.max_attempts,
            require_acceptance=True, evidence_verifier=self.evidence_verifier,
        )
        started = time.monotonic()
        try:
            result = resume_task(
                child_id, supervised, checkpoint_root=self.checkpoint_root,
                ledger=self.ledger,
                max_steps=max(1, self.max_actions - baseline - attempt_count),
            )
        except Exception as error:
            raise AutonomousControllerError(
                "Child task resume failed; its checkpoint remains the source of truth and may require reconciliation."
            ) from error
        elapsed = time.monotonic() - started
        if result.get("status") == "completed":
            state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + elapsed
            return self._adopt_committed_iteration(task_id, state)
        if result.get("status") == "blocked" and _retry_exhaustion_is_investigable(result):
            state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + elapsed
            return self._recover_retryable_blocked_child(task_id, state, result)
        state["action_count"] = budgeted.attempts
        state["executor_attempt_count"] = budgeted.attempts
        state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + elapsed
        state["status"] = "blocked"
        state["phase"] = "terminal"
        state["stop_reason"] = "child_task_requires_explicit_reconciliation"
        try:
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
        except AutonomousControllerCheckpointError as error:
            raise AutonomousControllerError("Could not persist resumed child controller state.") from error
        return state

    def _adopt_committed_iteration(self, task_id: str, state: dict[str, Any]) -> dict[str, Any]:
        """Adopt a completed child checkpoint without calling planner or executor."""
        expected_config = {
            "max_iterations": self.max_iterations,
            "max_actions": self.max_actions,
            "max_wall_seconds": self.max_wall_seconds,
            "max_attempts": self.max_attempts,
            "max_planner_calls": self.max_planner_calls,
            "max_investigation_calls": self.max_investigation_calls,
        }
        if state.get("config") != expected_config:
            raise AutonomousControllerError("Resume parameters do not match the saved budgets.")
        # A valid checkpoint hash proves byte integrity, not semantic consistency.
        # Validate the outer state before mutating it or trusting restored counters.
        for field in ("task_ids", "iterations", "investigations", "seen_plan_fingerprints"):
            if not isinstance(state.get(field), list):
                raise AutonomousControllerError(f"Controller checkpoint field {field} is malformed.")
        for field, upper in (
            ("action_count", self.max_actions),
            ("executor_attempt_count", self.max_actions),
            ("planner_call_count", self.max_planner_calls),
            ("investigation_call_count", self.max_investigation_calls),
        ):
            value = state.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= upper:
                raise AutonomousControllerError(f"Controller checkpoint counter {field} is invalid.")
        if (state.get("action_count") != state.get("executor_attempt_count")
                or state.get("action_count_unit") != "executor_invocations"):
            raise AutonomousControllerError("Controller executor budget accounting is inconsistent.")
        if (state.get("iteration") != len(state["task_ids"])
                or len(state["iterations"]) > state["iteration"]
                or any(not isinstance(item, str) or not item for item in state["seen_plan_fingerprints"])):
            raise AutonomousControllerError("Controller iteration history is inconsistent.")
        elapsed = state.get("elapsed_wall_seconds")
        if (isinstance(elapsed, bool) or not isinstance(elapsed, (int, float))
                or not math.isfinite(elapsed) or elapsed < 0):
            raise AutonomousControllerError("Controller elapsed-time accounting is invalid.")
        iteration = state.get("iteration")
        child_id = state.get("active_task_id")
        if (isinstance(iteration, bool) or not isinstance(iteration, int) or iteration < 1
                or child_id != f"{task_id}.i{iteration}"
                or not isinstance(state.get("task_ids"), list)
                or state["task_ids"].count(child_id) != 1):
            raise AutonomousControllerError("Active iteration identity is invalid; refusing adoption.")

        try:
            restored = load_task_checkpoint(child_id, root=self.checkpoint_root)
        except (RecoveryCheckpointError, TaskContractError, OSError) as error:
            raise AutonomousControllerError(
                "Committed child task checkpoint is missing or invalid; reconcile the child state before resuming."
            ) from error
        task = restored["task"]
        context = task.get("context", {})
        if task.get("status") in {"failed", "blocked"}:
            raise AutonomousControllerError(
                f"Child task is terminal ({task['status']}); automatic retry or replanning "
                "is disabled. Reconcile its recorded result explicitly."
            )
        if task.get("inflight_step") is not None:
            raise AutonomousControllerError(
                "Child task contains an uncertain in-flight step; reconcile it through "
                "task_orchestrator before autonomous recovery."
            )
        if (task.get("status") != "completed"
                or task.get("objective") != state.get("objective")
                or task.get("scope") != (state.get("scope") if state.get("scope") is not None else {})
                or task.get("constraints") != (state.get("constraints") if state.get("constraints") is not None else [])
                or context.get("autonomous_parent_task_id") != task_id
                or context.get("autonomous_iteration") != iteration):
            raise AutonomousControllerError(
                "Child task is not a completed checkpoint bound to this autonomous iteration."
            )

        plan = task.get("plan")
        if not isinstance(plan, list) or not plan:
            raise AutonomousControllerError("Completed child task has no adoptable plan.")
        step_ids = []
        for step in plan:
            if not isinstance(step, dict) or not isinstance(step.get("id"), str) or not step["id"].strip():
                raise AutonomousControllerError("Completed child task plan is malformed.")
            step_ids.append(step["id"])
        if len(step_ids) != len(set(step_ids)):
            raise AutonomousControllerError("Completed child task plan contains duplicate step IDs.")
        plan_sha256 = _fingerprint(plan)
        outer_fingerprints = state.get("seen_plan_fingerprints")
        if (context.get("plan_sha256") != plan_sha256
                or not isinstance(outer_fingerprints, list)
                or plan_sha256 not in outer_fingerprints):
            raise AutonomousControllerError(
                "Child plan fingerprint does not match the parent and child checkpoint bindings."
            )
        if (task.get("completed_steps") != step_ids or task.get("pending_steps") != []
                or set(task.get("results", {})) != set(step_ids)):
            raise AutonomousControllerError("Child task completion state is inconsistent with its plan.")

        invocation_count = 0
        for step_id, step in zip(step_ids, plan):
            step_result = task["results"].get(step_id)
            supervision = step_result.get("supervision", {}) if isinstance(step_result, dict) else {}
            attempts = supervision.get("attempts") if isinstance(supervision, dict) else None
            verification = supervision.get("verification") if isinstance(supervision, dict) else None
            policy = step.get("verification", {})
            minimum_sources = policy.get("min_independent_sources", 2) if isinstance(policy, dict) else None
            step_budget = step.get("budget", {})
            if not isinstance(step_budget, dict):
                raise AutonomousControllerError(f"Step {step_id} has a malformed attempt budget.")
            attempt_limit = step_budget.get("max_attempts", self.max_attempts)
            if (not isinstance(step_result, dict) or step_result.get("status") != "completed"
                    or supervision.get("status") != "passed"
                    or not isinstance(attempts, list) or not attempts
                    or not isinstance(verification, dict) or verification.get("status") != "verified"
                    or not isinstance(policy, dict) or policy.get("required") is not True
                    or isinstance(minimum_sources, bool) or not isinstance(minimum_sources, int)
                    or not 2 <= minimum_sources <= 16
                    or getattr(self.evidence_verifier, "min_independent_sources", 0) < minimum_sources
                    or isinstance(attempt_limit, bool) or not isinstance(attempt_limit, int)
                    or not 1 <= attempt_limit <= self.max_attempts
                    or supervision.get("max_attempts") != attempt_limit
                    or len(attempts) > attempt_limit):
                raise AutonomousControllerError(
                    f"Step {step_id} lacks a valid acceptance and independent-verification record."
                )
            for index, attempt in enumerate(attempts, start=1):
                comparison = attempt.get("comparison") if isinstance(attempt, dict) else None
                if (not isinstance(attempt, dict) or isinstance(attempt.get("attempt"), bool)
                        or attempt.get("attempt") != index
                        or attempt.get("executor_status") not in {"completed", "failed"}
                        or not isinstance(comparison, dict)
                        or comparison.get("status") not in {"passed", "failed"}
                        or not isinstance(comparison.get("checks"), list)
                        or any(not isinstance(check, dict) or not isinstance(check.get("passed"), bool)
                               for check in comparison["checks"])
                        or (comparison["status"] == "passed"
                            and (not comparison["checks"]
                                 or not all(check["passed"] for check in comparison["checks"])))
                        or (attempt.get("executor_status") == "failed"
                            and comparison["status"] != "failed")):
                    raise AutonomousControllerError(f"Step {step_id} has malformed attempt history.")
            final_attempt = attempts[-1]
            final_verification = final_attempt.get("verification")
            acceptance_input = {
                key: value for key, value in step_result.items()
                if key not in {"supervision", "verification"}
            }
            try:
                recomputed_acceptance = compare_result(acceptance_input, step.get("acceptance"))
            except Exception as error:
                raise AutonomousControllerError(
                    f"Step {step_id} acceptance contract cannot be revalidated."
                ) from error
            if (final_attempt.get("executor_status") != "completed"
                    or final_attempt.get("comparison") != recomputed_acceptance
                    or recomputed_acceptance.get("status") != "passed"
                    or supervision.get("acceptance") != recomputed_acceptance
                    or not isinstance(final_verification, dict)
                    or final_verification != verification
                    or step_result.get("verification") != verification
                    or final_verification.get("status") != "verified"):
                raise AutonomousControllerError(
                    f"Step {step_id} final attempt lacks passed acceptance and independent verification."
                )
            invocation_count += len(attempts)

        # Experience events use deterministic per-step IDs. Before appending,
        # inspect the ledger so a crash after recording but before the outer
        # checkpoint cannot duplicate those events on the next adoption attempt.
        if self.ledger is not None:
            try:
                # Deterministic event IDs are enforced transactionally by the
                # ledger. Re-appending all steps is safe, independent of history
                # window size and concurrent recovery attempts.
                record_iteration_experience(
                    ledger=self.ledger, task=task, steps=plan,
                    result={"status": "completed", "results": task["results"]},
                    iteration=iteration,
                )
            except Exception as error:
                raise AutonomousControllerError(
                    "Could not reconcile experience events for the adopted iteration."
                ) from error

        previous_count = state.get("action_count")
        if (isinstance(previous_count, bool) or not isinstance(previous_count, int)
                or previous_count < 0 or previous_count + invocation_count > self.max_actions):
            raise AutonomousControllerError("Adopted executor invocation count exceeds its saved budget.")
        state["action_count"] = previous_count + invocation_count
        state["executor_attempt_count"] = state["action_count"]
        state["iterations"].append({
            "iteration": iteration,
            "task_id": child_id,
            "status": "completed",
            "completed_steps": list(task["completed_steps"]),
            "pending_steps": [],
            "failures": copy.deepcopy(task.get("failures", [])),
            "results": copy.deepcopy(task["results"]),
            "plan_sha256": plan_sha256,
        })
        state["active_task_id"] = None
        state["status"] = "succeeded"
        state["stop_reason"] = "all_steps_independently_verified"
        state["phase"] = "terminal"
        try:
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)
        except AutonomousControllerCheckpointError as error:
            raise AutonomousControllerError(
                "Could not persist adopted autonomous-controller checkpoint."
            ) from error
        return state

    def run(self, task_id: str, objective: str, *, scope=None,
            constraints=None, context=None, _resume_state=None) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 120:
            raise AutonomousControllerError("task_id must be non-empty and at most 120 characters.")
        if not isinstance(objective, str) or not objective.strip():
            raise AutonomousControllerError("objective must be non-empty text.")
        if context is not None and not isinstance(context, dict):
            raise AutonomousControllerError("context must be an object.")

        config = {
            "max_iterations": self.max_iterations,
            "max_actions": self.max_actions,
            "max_wall_seconds": self.max_wall_seconds,
            "max_attempts": self.max_attempts,
            "max_planner_calls": self.max_planner_calls,
            "max_investigation_calls": self.max_investigation_calls,
        }
        if _resume_state is None:
            state = {
                "schema": "cyber-ia2-autonomous-controller-v1",
                "task_id": task_id, "objective": objective.strip(),
                "resource_budget_id": getattr(self.resource_budget, "budget_id", None),
                "status": "running", "phase": "ready", "iteration": 0,
                "action_count": 0, "executor_attempt_count": 0,
                "action_count_unit": "executor_invocations",
                "planner_call_count": 0, "investigation_call_count": 0,
                "task_ids": [], "iterations": [], "investigations": [],
                "seen_plan_fingerprints": [], "stop_reason": None,
                "base_context": dict(context or {}),
                "previous_context": dict(context or {}),
                "scope": scope, "constraints": constraints,
                "config": config, "elapsed_wall_seconds": 0.0,
            }
        else:
            state = _resume_state
            if state.get("task_id") != task_id or state.get("objective") != objective.strip() or state.get("config") != config:
                raise AutonomousControllerError("Resume parameters do not match the saved objective or budgets.")
            if state.get("resource_budget_id") != getattr(self.resource_budget, "budget_id", None):
                raise AutonomousControllerError("Resume must use the same persisted global resource budget ID.")
            if state.get("phase") not in {"ready", "planning"} or state.get("status") != "running":
                raise AutonomousControllerError("Checkpoint is not at a safe iteration boundary; reconcile in-flight work first.")
            if scope is not None and scope != state.get("scope"):
                raise AutonomousControllerError("Resume scope differs from the saved task.")
            if constraints is not None and constraints != state.get("constraints"):
                raise AutonomousControllerError("Resume constraints differ from the saved task.")
            if context is not None and context != state.get("base_context"):
                raise AutonomousControllerError("Resume context differs from the saved task.")
        started = time.monotonic()
        seen_plans = set(state.get("seen_plan_fingerprints", []))
        previous_context = dict(state.get("previous_context", {}))
        budgeted_executor = ExecutionAttemptBudget(self.executor, max_attempts=self.max_actions,
                                                   initial_attempts=state["action_count"])

        def persist(phase=None):
            if phase is not None:
                state["phase"] = phase
            state["seen_plan_fingerprints"] = sorted(seen_plans)
            state["previous_context"] = previous_context
            state["action_count"] = budgeted_executor.attempts
            state["executor_attempt_count"] = budgeted_executor.attempts
            save_controller_checkpoint(task_id, state, root=self.checkpoint_root)

        def finish():
            state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started
            persist("terminal")
            return state
        supervised = SupervisedStepExecutor(
            budgeted_executor, max_attempts=self.max_attempts,
            require_acceptance=True, evidence_verifier=self.evidence_verifier,
        )

        while state["iteration"] < self.max_iterations:
            if float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started >= self.max_wall_seconds:
                state.update(status="exhausted", stop_reason="wall_time_limit")
                return finish()
            remaining_actions = self.max_actions - state["action_count"]
            if remaining_actions <= 0:
                state.update(status="exhausted", stop_reason="action_limit")
                return finish()

            if state["planner_call_count"] >= self.max_planner_calls:
                state.update(status="exhausted", stop_reason="planner_call_limit")
                return finish()
            iteration_number = state["iteration"] + 1
            state["planner_call_count"] += 1
            persist("planning")
            planning_context = {
                **previous_context,
                "autonomous_iteration": iteration_number,
                "planner_call_number": state["planner_call_count"],
                "prior_iterations": state["iterations"],
                "investigations": state["investigations"],
                "instruction": (
                    "Treat prior failures as evidence. Reassess knowledge and "
                    "skills, research missing information only through configured "
                    "authorized adapters, and propose a materially improved plan."
                ),
            }
            create_plan = self.planner.create_plan
            if "timeout_seconds" in inspect.signature(create_plan).parameters:
                elapsed_now = float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started
                remaining_wall = self.max_wall_seconds - elapsed_now
                if remaining_wall <= 0:
                    state.update(status="exhausted", stop_reason="wall_clock_limit")
                    return finish()
                plan = create_plan(
                    objective.strip(), context=planning_context,
                    timeout_seconds=remaining_wall,
                )
            else:
                plan = create_plan(objective.strip(), context=planning_context)
            steps = self.planner.to_task_steps(plan)
            if not isinstance(steps, list) or not steps:
                state.update(status="blocked", stop_reason="planner_returned_no_steps")
                return finish()
            fingerprint = _fingerprint(steps)
            if fingerprint in seen_plans:
                state.update(status="exhausted", stop_reason="repeated_identical_plan")
                return finish()
            seen_plans.add(fingerprint)
            state["seen_plan_fingerprints"] = sorted(seen_plans)

            iteration_task_id = f"{task_id}.i{iteration_number}"
            task = create_task(
                iteration_task_id, objective.strip(), scope=scope,
                constraints=constraints,
                context={
                    **previous_context,
                    "autonomous_parent_task_id": task_id,
                    "autonomous_iteration": iteration_number,
                    "plan_id": plan.get("plan_id") if isinstance(plan, dict) else None,
                    "plan_sha256": fingerprint,
                },
                plan=steps,
            )
            state["iteration"] = iteration_number
            state["task_ids"].append(iteration_task_id)
            state["phase"] = "executing"
            state["active_task_id"] = iteration_task_id
            persist()
            result = run_task(
                task, supervised, checkpoint_root=self.checkpoint_root,
                ledger=self.ledger, max_steps=remaining_actions,
            )
            # Count every executor invocation, including failed attempts and
            # supervisor retries, rather than only successfully completed steps.
            state["action_count"] = budgeted_executor.attempts
            state["executor_attempt_count"] = budgeted_executor.attempts
            iteration_record = {
                "iteration": iteration_number, "task_id": iteration_task_id,
                "status": result["status"],
                "completed_steps": list(result.get("completed_steps", [])),
                "pending_steps": list(result.get("pending_steps", [])),
                "failures": result.get("failures", []),
                "results": result.get("results", {}),
                "plan_sha256": fingerprint,
            }
            state["iterations"].append(iteration_record)
            state["active_task_id"] = None

            if self.ledger is not None:
                try:
                    record_iteration_experience(
                        ledger=self.ledger, task=task, steps=steps,
                        result=result, iteration=iteration_number,
                    )
                except Exception:
                    state.update(status="blocked", stop_reason="experience_recording_failed")
                    return finish()

            if budgeted_executor.exhausted and result["status"] != "completed":
                state.update(status="exhausted", stop_reason="action_limit")
                return finish()

            if result["status"] == "completed":
                # A task is successful only if every planned step passed both gates.
                for step in steps:
                    step_result = result.get("results", {}).get(step["id"], {})
                    supervision = step_result.get("supervision", {})
                    verification = supervision.get("verification", {})
                    if supervision.get("status") != "passed" or verification.get("status") != "verified":
                        state.update(status="blocked", stop_reason="completion_without_verified_step")
                        return finish()
                state.update(status="succeeded", stop_reason="all_steps_independently_verified")
                return finish()

            if result["status"] == "running":
                state.update(status="exhausted", stop_reason="action_limit")
                return finish()
            retryable_failure = (
                result["status"] == "blocked"
                and _retry_exhaustion_is_investigable(result)
            )
            if result["status"] == "blocked" and not retryable_failure:
                state.update(status="blocked", stop_reason="execution_blocked")
                return finish()
            if result["status"] not in {"failed", "blocked"}:
                state.update(status="blocked", stop_reason="unexpected_task_state")
                return finish()
            if iteration_number >= self.max_iterations:
                state.update(status="exhausted", stop_reason="iteration_limit")
                return finish()
            if float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started >= self.max_wall_seconds:
                state.update(status="exhausted", stop_reason="wall_time_limit")
                return finish()

            investigation_input = {
                "task_id": task_id, "objective": objective.strip(),
                "failed_iteration": iteration_record,
                "prior_investigations": state["investigations"],
                "remaining_actions": self.max_actions - state["action_count"],
            }
            if state["investigation_call_count"] >= self.max_investigation_calls:
                state.update(status="exhausted", stop_reason="investigation_call_limit")
                return finish()
            state["investigation_call_count"] += 1
            investigation_id = _fingerprint({
                "task_id": task_id,
                "iteration": iteration_number,
                "child_task_id": iteration_task_id,
                "input": investigation_input,
            })
            investigation_operation_id = f"investigator:{task_id}:{investigation_id}"
            state["investigation_intent"] = {
                "id": investigation_id,
                "iteration": iteration_number,
                "child_task_id": iteration_task_id,
                "input_sha256": _fingerprint(investigation_input),
                "input": copy.deepcopy(investigation_input),
                "status": "started",
                "resource_budget_operation_id": investigation_operation_id,
            }
            # Commit intent and budget identity before invoking external research.
            persist("investigating")
            if self.resource_budget is not None:
                try:
                    self.resource_budget.reserve_tool_call(investigation_operation_id)
                except ResourceBudgetError as error:
                    state.update(status="blocked", phase="terminal",
                                 stop_reason="global_resource_budget_exhausted")
                    persist()
                    return state
            investigation = self.investigator(investigation_input)
            if self.resource_budget is not None:
                self.resource_budget.settle_tool_call(investigation_operation_id)
            if not isinstance(investigation, dict) or not investigation.get("findings"):
                state["investigation_intent"]["status"] = "returned_without_findings"
                state.update(status="blocked", stop_reason="investigation_produced_no_findings")
                return finish()
            state["investigations"].append(investigation)
            state["investigation_intent"] = None
            previous_context = {
                **previous_context,
                "latest_investigation": investigation,
                "latest_failure": iteration_record,
            }
            state["elapsed_wall_seconds"] = float(state.get("elapsed_wall_seconds", 0.0)) + time.monotonic() - started
            started = time.monotonic()
            persist("ready")

        state.update(status="exhausted", stop_reason="iteration_limit")
        return finish()


__all__ = ["AutonomousControllerError", "AutonomousTaskController"]
