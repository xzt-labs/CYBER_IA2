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
    """Wrap a step executor and retry until declared acceptance checks pass.

    Per-step retry budgets may lower, but never raise, the supervisor-wide cap.
    The comparator is deterministic and does not authenticate evidence.
    """

    def __init__(self, executor: Executor, *, max_attempts: int = 3,
                 require_acceptance: bool = True, evidence_verifier=None):
        if executor is None or not callable(getattr(executor, "execute", None)):
            raise TaskSupervisorError("executor must implement execute(task, step).")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise TaskSupervisorError("max_attempts must be a positive integer.")
        if not isinstance(require_acceptance, bool):
            raise TaskSupervisorError("require_acceptance must be a boolean.")
        self.executor = executor
        self.max_attempts = max_attempts
        self.require_acceptance = require_acceptance
        if evidence_verifier is not None and not callable(getattr(evidence_verifier, "verify", None)):
            raise TaskSupervisorError("evidence_verifier must implement verify(result).")
        self.evidence_verifier = evidence_verifier
        self.provider = getattr(executor, "provider", None)
        self.model = getattr(executor, "model", None)

    def role_identities(self, task):
        identity_reader = getattr(self.executor, "role_identities", None)
        if not callable(identity_reader):
            return None
        return identity_reader(task)

    def validate_resume(self, task, previous_identity, current_identity):
        # A same-identity process restart is not a provider/model replacement.
        if previous_identity == current_identity:
            return {"status": "compatible", "checked_pending_steps": []}
        revalidate = getattr(self.executor, "validate_resume", None)
        if not callable(revalidate):
            raise TaskSupervisorError("Wrapped executor does not provide capability revalidation.")
        return revalidate(task, previous_identity, current_identity)

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        return self._execute(task, step)

    def execute_with_attempt_callbacks(
        self, task: dict[str, Any], step: dict[str, Any], *,
        on_attempt_started, on_attempt_finished,
    ) -> dict[str, Any]:
        if not callable(on_attempt_started) or not callable(on_attempt_finished):
            raise TaskSupervisorError("Attempt checkpoint callbacks must be callable.")
        return self._execute(
            task, step, on_attempt_started=on_attempt_started,
            on_attempt_finished=on_attempt_finished,
        )

    def _execute(self, task: dict[str, Any], step: dict[str, Any], *,
                 on_attempt_started=None, on_attempt_finished=None) -> dict[str, Any]:
        budget = step.get("budget", {}) if isinstance(step, dict) else {}
        if not isinstance(budget, dict):
            raise TaskSupervisorError("step budget must be an object.")
        attempt_budget = budget.get("max_attempts", self.max_attempts)
        if (isinstance(attempt_budget, bool) or not isinstance(attempt_budget, int)
                or not 1 <= attempt_budget <= self.max_attempts):
            raise TaskSupervisorError("step max_attempts must be between 1 and the supervisor limit.")

        acceptance = step.get("acceptance") if isinstance(step, dict) else None
        if acceptance is None:
            if self.require_acceptance:
                return {
                    "status": "blocked",
                    "reason": "acceptance_contract_required",
                    "supervision": {
                        "status": "indeterminate", "attempts": [],
                        "max_attempts": attempt_budget,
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
        if (not isinstance(history, list)
                or any(not isinstance(item, dict) for item in history)):
            raise TaskSupervisorError("Persisted supervision attempts are malformed.")
        for index, item in enumerate(history, start=1):
            if (isinstance(item.get("attempt"), bool)
                    or item.get("attempt") != index
                    or item.get("executor_status") not in {"completed", "failed", "blocked"}
                    or not isinstance(item.get("comparison"), dict)):
                raise TaskSupervisorError("Persisted supervision attempt history is inconsistent.")
        if history and history[-1].get("terminal_success") is True:
            recovered = history[-1].get("result")
            if not isinstance(recovered, dict) or recovered.get("status") != "completed":
                raise TaskSupervisorError("Persisted successful attempt has no recoverable result.")
            return {
                **copy.deepcopy(recovered),
                "supervision": {
                    "status": "passed", "attempts": history,
                    "max_attempts": attempt_budget,
                    "acceptance": copy.deepcopy(history[-1]["comparison"]),
                    **({"verification": copy.deepcopy(history[-1]["verification"])}
                       if isinstance(history[-1].get("verification"), dict) else {}),
                },
            }
        if history and history[-1].get("supervisor_terminal") is True:
            reason = history[-1].get("block_reason", "supervisor_policy_blocked")
            recovered = history[-1].get("result", {})
            return {
                **(copy.deepcopy(recovered) if isinstance(recovered, dict) else {}),
                "status": "blocked", "reason": reason,
                "supervision": {
                    "status": "blocked", "attempts": history,
                    "max_attempts": attempt_budget,
                },
            }
        if len(history) >= attempt_budget:
            return {
                "status": "blocked",
                "reason": "supervisor_attempt_budget_exhausted",
                "supervision": {
                    "status": "exhausted", "attempts": history,
                    "max_attempts": attempt_budget,
                },
            }

        feedback = prior_supervision.get("last_feedback") if history else None
        while len(history) < attempt_budget:
            attempt_number = len(history) + 1
            task_for_attempt = copy.deepcopy(task)
            task_for_attempt.setdefault("context", {})
            task_for_attempt["context"]["supervision_retry"] = {
                "attempt": attempt_number,
                "max_attempts": attempt_budget,
                "previous_feedback": copy.deepcopy(feedback),
            }
            step_for_attempt = copy.deepcopy(step)
            step_for_attempt["supervision_attempt"] = attempt_number
            if feedback is not None:
                step_for_attempt["retry_feedback"] = copy.deepcopy(feedback)

            if on_attempt_started is not None:
                on_attempt_started(attempt_number, copy.deepcopy(history))
            result = self.executor.execute(task_for_attempt, step_for_attempt)
            if not isinstance(result, dict) or result.get("status") not in {"completed", "blocked", "failed"}:
                raise TaskSupervisorError(
                    "executor must return an object with status completed, blocked or failed."
                )
            if result["status"] == "blocked":
                attempt_record = {
                    "attempt": attempt_number, "executor_status": "blocked",
                    "comparison": {"status": "blocked", "checks": [],
                                   "reason": result.get("reason", "executor_blocked")},
                    "result": copy.deepcopy(result), "terminal_success": False,
                    "supervisor_terminal": True,
                    "block_reason": result.get("reason", "executor_blocked"),
                }
                history.append(attempt_record)
                if on_attempt_finished is not None:
                    on_attempt_finished(copy.deepcopy(attempt_record), copy.deepcopy(history),
                                        None, "blocked")
                return {
                    **result,
                    "supervision": {
                        "status": "blocked", "attempts": history,
                        "max_attempts": attempt_budget,
                    },
                }

            comparison = (
                compare_result(result, acceptance)
                if result["status"] == "completed"
                else {"status": "failed", "checks": [], "reason": result.get("error", "executor_failed")}
            )
            verification = None
            verification_policy = step.get("verification", {}) if isinstance(step, dict) else {}
            if not isinstance(verification_policy, dict):
                raise TaskSupervisorError("step verification policy must be an object.")
            verification_required = verification_policy.get("required", False)
            if not isinstance(verification_required, bool):
                raise TaskSupervisorError("step verification.required must be boolean.")
            minimum_sources = verification_policy.get("min_independent_sources", 2)
            if (isinstance(minimum_sources, bool) or not isinstance(minimum_sources, int)
                    or not 1 <= minimum_sources <= 16):
                raise TaskSupervisorError("verification.min_independent_sources must be between 1 and 16.")
            if result["status"] == "completed" and comparison["status"] == "passed" and verification_required:
                if self.evidence_verifier is None:
                    attempt_record = {
                        "attempt": attempt_number, "executor_status": result["status"],
                        "comparison": comparison,
                        "verification": {"status": "indeterminate", "reason": "verifier_not_configured"},
                        "result": copy.deepcopy(result), "terminal_success": False,
                        "supervisor_terminal": True,
                        "block_reason": "independent_verifier_not_configured",
                    }
                    history.append(attempt_record)
                    if on_attempt_finished is not None:
                        on_attempt_finished(copy.deepcopy(attempt_record), copy.deepcopy(history),
                                            None, "blocked")
                    return {
                        "status": "blocked", "reason": "independent_verifier_not_configured",
                        "supervision": {
                            "status": "indeterminate", "attempts": history,
                            "max_attempts": attempt_budget, "acceptance": comparison,
                        },
                    }
                configured_minimum = getattr(
                    self.evidence_verifier, "min_independent_sources", None
                )
                if (isinstance(configured_minimum, bool)
                        or not isinstance(configured_minimum, int)
                        or configured_minimum < minimum_sources):
                    attempt_record = {
                        "attempt": attempt_number, "executor_status": result["status"],
                        "comparison": comparison,
                        "verification": {"status": "indeterminate", "reason": "verifier_policy_too_weak"},
                        "result": copy.deepcopy(result), "terminal_success": False,
                        "supervisor_terminal": True,
                        "block_reason": "independent_verifier_policy_too_weak",
                    }
                    history.append(attempt_record)
                    if on_attempt_finished is not None:
                        on_attempt_finished(copy.deepcopy(attempt_record), copy.deepcopy(history),
                                            None, "blocked")
                    return {
                        "status": "blocked", "reason": "independent_verifier_policy_too_weak",
                        "supervision": {
                            "status": "indeterminate", "attempts": history,
                            "max_attempts": attempt_budget, "acceptance": comparison,
                        },
                    }
                try:
                    verification = self.evidence_verifier.verify(result)
                except Exception as error:
                    verification = {
                        "status": "indeterminate",
                        "reason": "verifier_error:" + type(error).__name__,
                    }
                if not isinstance(verification, dict) or verification.get("status") not in {
                    "verified", "rejected", "indeterminate"
                }:
                    verification = {"status": "indeterminate", "reason": "invalid_verifier_response"}
                result = {**result, "verification": verification}

            terminal_success = (
                result["status"] == "completed" and comparison["status"] == "passed"
                and (not verification_required or (
                    isinstance(verification, dict) and verification.get("status") == "verified"
                ))
            )
            attempt_record = {
                "attempt": attempt_number,
                "executor_status": result["status"],
                "comparison": comparison,
                **({"verification": verification} if verification is not None else {}),
                "result": copy.deepcopy(result),
                "terminal_success": terminal_success,
            }
            history.append(attempt_record)
            if terminal_success:
                if on_attempt_finished is not None:
                    on_attempt_finished(copy.deepcopy(attempt_record), copy.deepcopy(history),
                                        None, "passed")
                return {
                    **result,
                    "supervision": {
                        "status": "passed", "attempts": history,
                        "max_attempts": attempt_budget, "acceptance": comparison,
                        **({"verification": verification} if verification is not None else {}),
                    },
                }

            feedback = {
                "reason": (
                    "independent_verification_" + str(verification.get("status", "indeterminate"))
                    if verification_required and verification is not None
                    else "independent_verifier_not_configured"
                    if verification_required
                    else "acceptance_checks_failed" if result["status"] == "completed"
                    else "executor_failed"
                ),
                "comparison": comparison,
                **({"verification": verification} if verification is not None else {}),
                "instruction": "Correct failed acceptance checks and provide independently verifiable evidence; never claim completion without satisfying both gates.",
            }
            if on_attempt_finished is not None:
                on_attempt_finished(copy.deepcopy(attempt_record), copy.deepcopy(history),
                                    copy.deepcopy(feedback), "in_progress")

        return {
            "status": "blocked",
            "reason": "supervisor_attempt_budget_exhausted",
            "error": "Acceptance criteria were not satisfied within the configured attempt budget.",
            "supervision": {
                "status": "exhausted", "attempts": history,
                "max_attempts": attempt_budget, "last_feedback": feedback,
            },
        }


def supervise_executor(executor: Executor, *, max_attempts: int = 3) -> SupervisedStepExecutor:
    return SupervisedStepExecutor(executor, max_attempts=max_attempts, require_acceptance=True)


__all__ = ["TaskSupervisorError", "SupervisedStepExecutor", "supervise_executor"]
