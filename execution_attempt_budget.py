"""Execution-attempt budget shared across all subtasks and supervisor retries."""
from __future__ import annotations

from typing import Any


class ExecutionAttemptBudget:
    """Count every executor invocation, including failed and retried attempts.

    This budget measures step-executor invocations. Model turns and tool calls
    remain separately bounded by each specialist executor's own per-step limits.
    """

    def __init__(self, executor, *, max_attempts: int, initial_attempts: int = 0):
        if executor is None or not callable(getattr(executor, "execute", None)):
            raise ValueError("executor must implement execute(task, step).")
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ValueError("max_attempts must be a positive integer.")
        if isinstance(initial_attempts, bool) or not isinstance(initial_attempts, int) or not 0 <= initial_attempts <= max_attempts:
            raise ValueError("initial_attempts must be between zero and max_attempts.")
        self.executor = executor
        self.max_attempts = max_attempts
        self.attempts = initial_attempts
        self.exhausted = initial_attempts >= max_attempts

    @property
    def provider(self):
        return getattr(self.executor, "provider", None)

    @property
    def model(self):
        return getattr(self.executor, "model", None)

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
            raise ValueError("Wrapped executor does not provide capability revalidation.")
        return revalidate(task, previous_identity, current_identity)

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        if self.attempts >= self.max_attempts:
            self.exhausted = True
            return {
                "status": "blocked",
                "reason": "global_execution_attempt_budget_exhausted",
                "output": "",
                "evidence_refs": [],
            }
        self.attempts += 1
        result = self.executor.execute(task, step)
        if self.attempts >= self.max_attempts:
            # Marking the budget as exhausted means no further invocation is
            # available; a successfully completed final attempt remains valid.
            self.exhausted = True
        return result


__all__ = ["ExecutionAttemptBudget"]
