"""Bounded autonomous control built on the existing planner, supervisor and orchestrator.

This module deliberately owns only the outer investigate/replan policy. Task
contracts, retries, evidence gates and durable step execution remain delegated
to the existing components; it does not implement a second executor/checkpoint.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from execution_attempt_budget import ExecutionAttemptBudget
from experience_integration import record_iteration_experience
from task_contract import create_task
from task_orchestrator import run_task
from task_supervisor import SupervisedStepExecutor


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

    def run(self, task_id: str, objective: str, *, scope=None,
            constraints=None, context=None) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 120:
            raise AutonomousControllerError("task_id must be non-empty and at most 120 characters.")
        if not isinstance(objective, str) or not objective.strip():
            raise AutonomousControllerError("objective must be non-empty text.")
        if context is not None and not isinstance(context, dict):
            raise AutonomousControllerError("context must be an object.")

        started = time.monotonic()
        state = {
            "task_id": task_id, "objective": objective.strip(),
            "status": "running", "iteration": 0, "action_count": 0,
            "executor_attempt_count": 0,
            "action_count_unit": "executor_invocations",
            "task_ids": [], "iterations": [], "investigations": [],
            "stop_reason": None,
        }
        seen_plans = set()
        previous_context = dict(context or {})
        budgeted_executor = ExecutionAttemptBudget(
            self.executor, max_attempts=self.max_actions,
        )
        supervised = SupervisedStepExecutor(
            budgeted_executor, max_attempts=self.max_attempts,
            require_acceptance=True, evidence_verifier=self.evidence_verifier,
        )

        while state["iteration"] < self.max_iterations:
            if time.monotonic() - started >= self.max_wall_seconds:
                state.update(status="exhausted", stop_reason="wall_time_limit")
                return state
            remaining_actions = self.max_actions - state["action_count"]
            if remaining_actions <= 0:
                state.update(status="exhausted", stop_reason="action_limit")
                return state

            iteration_number = state["iteration"] + 1
            plan = self.planner.create_plan(
                objective.strip(),
                context={
                    **previous_context,
                    "autonomous_iteration": iteration_number,
                    "prior_iterations": state["iterations"],
                    "investigations": state["investigations"],
                    "instruction": (
                        "Treat prior failures as evidence. Reassess knowledge and "
                        "skills, research missing information only through configured "
                        "authorized adapters, and propose a materially improved plan."
                    ),
                },
            )
            steps = self.planner.to_task_steps(plan)
            if not isinstance(steps, list) or not steps:
                state.update(status="blocked", stop_reason="planner_returned_no_steps")
                return state
            fingerprint = _fingerprint(steps)
            if fingerprint in seen_plans:
                state.update(status="exhausted", stop_reason="repeated_identical_plan")
                return state
            seen_plans.add(fingerprint)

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

            if self.ledger is not None:
                try:
                    record_iteration_experience(
                        ledger=self.ledger, task=task, steps=steps,
                        result=result, iteration=iteration_number,
                    )
                except Exception:
                    state.update(status="blocked", stop_reason="experience_recording_failed")
                    return state

            if budgeted_executor.exhausted and result["status"] != "completed":
                state.update(status="exhausted", stop_reason="action_limit")
                return state

            if result["status"] == "completed":
                # A task is successful only if every planned step passed both gates.
                for step in steps:
                    step_result = result.get("results", {}).get(step["id"], {})
                    supervision = step_result.get("supervision", {})
                    verification = supervision.get("verification", {})
                    if supervision.get("status") != "passed" or verification.get("status") != "verified":
                        state.update(status="blocked", stop_reason="completion_without_verified_step")
                        return state
                state.update(status="succeeded", stop_reason="all_steps_independently_verified")
                return state

            if result["status"] == "running":
                state.update(status="exhausted", stop_reason="action_limit")
                return state
            retryable_failure = (
                result["status"] == "blocked"
                and _retry_exhaustion_is_investigable(result)
            )
            if result["status"] == "blocked" and not retryable_failure:
                state.update(status="blocked", stop_reason="execution_blocked")
                return state
            if result["status"] not in {"failed", "blocked"}:
                state.update(status="blocked", stop_reason="unexpected_task_state")
                return state
            if iteration_number >= self.max_iterations:
                state.update(status="exhausted", stop_reason="iteration_limit")
                return state
            if time.monotonic() - started >= self.max_wall_seconds:
                state.update(status="exhausted", stop_reason="wall_time_limit")
                return state

            investigation_input = {
                "task_id": task_id, "objective": objective.strip(),
                "failed_iteration": iteration_record,
                "prior_investigations": state["investigations"],
                "remaining_actions": self.max_actions - state["action_count"],
            }
            investigation = self.investigator(investigation_input)
            if not isinstance(investigation, dict) or not investigation.get("findings"):
                state.update(status="blocked", stop_reason="investigation_produced_no_findings")
                return state
            state["investigations"].append(investigation)
            previous_context = {
                **previous_context,
                "latest_investigation": investigation,
                "latest_failure": iteration_record,
            }

        state.update(status="exhausted", stop_reason="iteration_limit")
        return state


__all__ = ["AutonomousControllerError", "AutonomousTaskController"]
