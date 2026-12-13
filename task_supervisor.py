"""Bounded retry supervisor for deterministic task acceptance checks."""
from __future__ import annotations

import copy
from typing import Any, Protocol

from result_comparator import ResultComparisonError, compare_result, validate_acceptance


class Executor(Protocol):
    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]: ...


class TaskSupervisorError(ValueError):
    """Invalid supervisor configuration or executor response."""


class SupervisedStepExecutor:
    """Wrap a step executor and retry until its declared acceptance checks pass.

    The comparator is deterministic and does not invoke a model. A step without
    an acceptance contract retains legacy one-shot behavior. Retry limits are
    cumulative across checkpoint/resume cycles and exhaustion returns blocked,
    allowing a planner or operator to change the strategy.
    """

    def __init__(self, executor: Executor, *, max_attempts: int = 3,
                 require_acceptance: bool = True):
        if executor is None or not callable(getattr(executor, "execute", None)):
            raise TaskSupervisorError("executor must implement execute(task, step).")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise TaskSupervisorError("max_attempts must be a positive integer.")
        self.executor = executor
        if not isinstance(require_acceptance, bool):
            raise TaskSupervisorError("require_acceptance must be a boolean.")
        self.max_attempts = max_attempts
        self.require_acceptance = require_acceptance
        self.provider = getattr(executor, "provider", None)
        self.model = getattr(executor, "model", None)

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        budget = step.get("budget", {}) if isinstance(step, dict) else {}
        if not isinstance(budget, dict):
            raise TaskSupervisorError("step budget must be an object.")
        max_attempts = budget.get("max_attempts", max_attempts)
        if (isinstance(max_attempts, bool) or not isinstance(max_attempts, int)
                or not 1 <= max_attempts <= self.max_attempts):
            raise TaskSupervisorError("step max_attempts must be between 1 and the supervisor limit.")
        acceptance = step.get("acceptance")
        if acceptance is None:
            if self.require_acceptance:
                return {
                    "status": "blocked",
                    "reason": "acceptance_contract_required",
                    "supervision": {
                        "status": "indeterminate", "attempts": [],
                        "max_attempts": self.max_attempts,
                        "last_feedback": "Define explicit acceptance.checks before execution.",
                    },
                }
            return self.executor.execute(task, step)
        try:
            validate_acceptance(acceptance)
        except ResultComparisonError as error:
            raise TaskSupervisorError(str(error)) from error

        step_id = step.get("id")
        prior = task.get("results", {}).get(step_id, {})
        prior_supervision = prior.get("supervision", {}) if isinstance(prior, dict) else {}
        history = copy.deepcopy(prior_supervision.get("attempts", []))
        if not isinstance(history, list):
            raise TaskSupervisorError("Persisted supervision attempts are malformed.")
        if len(history) >= self.max_attempts:
            return {
                "status": "blocked",
                "reason": "supervisor_attempt_budget_exhausted",
                "supervision": {
                    "status": "exhausted", "attempts": history,
                    "max_attempts": self.max_attempts,
                },
            }

        feedback = None
        if history:
            feedback = prior_supervision.get("last_feedback")
        while len(history) < self.max_attempts:
            attempt_number = len(history) + 1
            task_for_attempt = copy.deepcopy(task)
            task_for_attempt.setdefault("context", {})
            task_for_attempt["context"]["supervision_retry"] = {
                "attempt": attempt_number, "max_attempts": self.max_attempts,
                "previous_feedback": copy.deepcopy(feedback),
            }
            step_for_attempt = copy.deepcopy(step)
            step_for_attempt["supervision_attempt"] = attempt_number
            if feedback is not None:
                step_for_attempt["retry_feedback"] = copy.deepcopy(feedback)

            result = self.executor.execute(task_for_attempt, step_for_attempt)
            if not isinstance(result, dict) or result.get("status") not in {"completed", "blocked", "failed"}:
                raise TaskSupervisorError(
                    "executor must return an object with status completed, blocked or failed."
                )
            if result["status"] == "blocked":
                return {
                    **result,
                    "supervision": {
                        "status": "blocked", "attempts": history,
                        "max_attempts": self.max_attempts,
                    },
                }

            comparison = (
                compare_result(result, acceptance)
                if result["status"] == "completed"
                else {"status": "failed", "checks": [], "reason": result.get("error", "executor_failed")}
            )
            history.append({
                "attempt": attempt_number, "executor_status": result["status"],
                "comparison": comparison,
            })
            if result["status"] == "completed" and comparison["status"] == "passed":
                return {
                    **result,
                    "supervision": {
                        "status": "passed", "attempts": history,
                        "max_attempts": self.max_attempts,
                        "acceptance": comparison,
                    },
                }

            feedback = {
                "reason": "acceptance_checks_failed" if result["status"] == "completed" else "executor_failed",
                "comparison": comparison,
                "instruction": "Correct the listed failures; do not claim completion without satisfying every acceptance check.",
            }

        return {
            "status": "blocked",
            "reason": "supervisor_attempt_budget_exhausted",
            "error": "Acceptance criteria were not satisfied within the configured attempt budget.",
            "supervision": {
                "status": "exhausted", "attempts": history,
                "max_attempts": self.max_attempts, "last_feedback": feedback,
            },
        }


def supervise_executor(executor: Executor, *, max_attempts: int = 3) -> SupervisedStepExecutor:
    """Convenience factory for passing a supervised executor to run_task."""
    return SupervisedStepExecutor(
        executor, max_attempts=max_attempts, require_acceptance=True
    )


__all__ = ["TaskSupervisorError", "SupervisedStepExecutor", "supervise_executor"]
