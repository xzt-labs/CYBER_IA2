"""Chrome provider adapter into CYBER's existing task orchestration path.

ChatGPT Web is used only as the planner gateway. Execution is delegated to
configured CYBER role executors, supervised by the existing verifier, and
persisted by TaskOrchestrator. This module does not create a parallel runner.
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agent_router import RoleBasedStepExecutor
from execution_ledger import ExecutionLedger
from task_contract import (
    TASK_ID, create_task, load_task_checkpoint, save_task_checkpoint, transition_task,
)
from task_orchestrator import OrchestrationError, resume_task, run_task
from task_planner import TaskPlanner, TaskPlanningError
from task_supervisor import SupervisedStepExecutor


class ChromeTaskServiceError(RuntimeError):
    """Invalid Chrome-to-CYBER runtime configuration or lifecycle request."""


class _CancellationSignal:
    """Atomic cancellation/step-dispatch boundary for one task execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False

    def is_set(self) -> bool:
        with self._lock:
            return self._cancelled

    def set(self) -> None:
        with self._lock:
            self._cancelled = True

    def begin_step(self, step_id: str) -> bool:
        # The lock defines the linearization point: if cancel() wins, the
        # executor is never invoked; if this wins, the step is in-flight.
        with self._lock:
            return not self._cancelled


def _step_fingerprint(task: dict[str, Any], step: dict[str, Any]) -> str:
    payload = {
        "task_id": task["task_id"],
        "objective": task["objective"],
        "step": step,
    }
    try:
        canonical = json.dumps(
            payload, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise ChromeTaskServiceError("Approval target is not finite JSON data.") from error
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class StepApprovalRegistry:
    """One-use, in-memory approvals bound to an exact task step fingerprint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._approved: dict[str, tuple[str, str]] = {}

    def request(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        fingerprint = _step_fingerprint(task, step)
        with self._lock:
            for pending in self._pending.values():
                if pending["fingerprint"] == fingerprint:
                    return copy.deepcopy(pending)
            approval = {
                "approval_id": uuid.uuid4().hex,
                "task_id": task["task_id"],
                "step_id": step["id"],
                "fingerprint": fingerprint,
                "agent_role": step.get("agent_role"),
                "description": step.get("description", step.get("objective", "")),
                "allowed_tools": list(step.get("allowed_tools", [])),
            }
            self._pending[approval["approval_id"]] = approval
            return copy.deepcopy(approval)

    def approve(self, approval_id: str, task_id: str) -> dict[str, Any]:
        if not isinstance(approval_id, str) or not approval_id.strip():
            raise ChromeTaskServiceError("approval_id is required.")
        with self._lock:
            pending = self._pending.get(approval_id)
            if pending is None or pending["task_id"] != task_id:
                raise ChromeTaskServiceError("Approval is unknown, expired, or bound to another task.")
            self._approved[pending["fingerprint"]] = (task_id, approval_id)
            del self._pending[approval_id]
            return copy.deepcopy(pending)

    def reject(self, approval_id: str, task_id: str) -> dict[str, Any]:
        if not isinstance(approval_id, str) or not approval_id.strip():
            raise ChromeTaskServiceError("approval_id is required.")
        with self._lock:
            pending = self._pending.get(approval_id)
            if pending is None or pending["task_id"] != task_id:
                raise ChromeTaskServiceError("Approval is unknown, expired, or bound to another task.")
            del self._pending[approval_id]
            return copy.deepcopy(pending)

    def consume(self, task: dict[str, Any], step: dict[str, Any]) -> bool:
        fingerprint = _step_fingerprint(task, step)
        with self._lock:
            return self._approved.pop(fingerprint, None) is not None

    def pending_for_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            for pending in self._pending.values():
                if pending["task_id"] == task_id:
                    return copy.deepcopy(pending)
        return None

    def cancel_task(self, task_id: str) -> None:
        with self._lock:
            for approval_id, pending in list(self._pending.items()):
                if pending["task_id"] == task_id:
                    del self._pending[approval_id]
            for fingerprint, approved in list(self._approved.items()):
                if approved[0] == task_id:
                    del self._approved[fingerprint]


class _StepApprovalGate:
    """Require human approval before supervised steps that invoke tools."""

    def __init__(self, executor, *, mode: str, approvals: StepApprovalRegistry):
        self.executor = executor
        self.mode = mode
        self.approvals = approvals
        self.provider = getattr(executor, "provider", None)
        self.model = getattr(executor, "model", None)

    def _pending(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any] | None:
        tools = step.get("allowed_tools", [])
        if self.mode != "supervised" or not tools:
            return None
        if self.approvals.consume(task, step):
            return None
        return self.approvals.request(task, step)

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        pending = self._pending(task, step)
        if pending is not None:
            return {
                "status": "blocked",
                "reason": "human_approval_required",
                "pending_approval": pending,
                "evidence_refs": [],
            }
        return self.executor.execute(task, step)

    def execute_with_attempt_callbacks(
        self, task: dict[str, Any], step: dict[str, Any], *,
        on_attempt_started, on_attempt_finished,
    ) -> dict[str, Any]:
        pending = self._pending(task, step)
        if pending is not None:
            return {
                "status": "blocked",
                "reason": "human_approval_required",
                "pending_approval": pending,
                "evidence_refs": [],
            }
        callback = getattr(self.executor, "execute_with_attempt_callbacks", None)
        if callable(callback):
            return callback(
                task, step,
                on_attempt_started=on_attempt_started,
                on_attempt_finished=on_attempt_finished,
            )
        return self.executor.execute(task, step)


class ChromeTaskService:
    """Plan through ChatGPT Web, then execute through CYBER's core components."""

    def __init__(
        self,
        *,
        session_task_id: str,
        mode: str,
        planner_gateway,
        executors_by_role: Mapping[str, Any],
        evidence_verifier,
        available_tools,
        allowed_tools_by_role: Mapping[str, Any],
        checkpoint_root: str | Path,
        ledger: ExecutionLedger | None = None,
        approval_registry: StepApprovalRegistry | None = None,
        max_subtasks: int = 12,
        max_total_tool_calls: int = 12,
        max_attempts: int = 3,
        max_execution_model_turns: int = 4,
        max_execution_seconds: int = 300,
    ) -> None:
        if not isinstance(session_task_id, str) or not TASK_ID.fullmatch(session_task_id):
            raise ChromeTaskServiceError("session_task_id does not satisfy the CYBER task ID contract.")
        if mode not in {"supervised", "autonomous"}:
            raise ChromeTaskServiceError("Unsupported Chrome session mode.")
        if evidence_verifier is None or not callable(
            getattr(evidence_verifier, "verify", None)
        ):
            raise ChromeTaskServiceError("A real evidence_verifier implementing verify(result) is required.")
        minimum_sources = getattr(evidence_verifier, "min_independent_sources", None)
        if (isinstance(minimum_sources, bool) or not isinstance(minimum_sources, int)
                or minimum_sources < 2):
            raise ChromeTaskServiceError("The evidence verifier must enforce at least two independently authenticated evidence groups.")
        if not isinstance(allowed_tools_by_role, Mapping):
            raise ChromeTaskServiceError("allowed_tools_by_role must map configured roles to tool names.")
        if not isinstance(executors_by_role, Mapping) or not executors_by_role:
            raise ChromeTaskServiceError("At least one CYBER role executor must be configured.")
        if set(allowed_tools_by_role) != set(executors_by_role):
            raise ChromeTaskServiceError("Every executor role must have exactly one explicit tool allowlist.")
        if isinstance(available_tools, (str, bytes)):
            raise ChromeTaskServiceError("available_tools must be an iterable of tool names.")
        if any(isinstance(names, (str, bytes)) for names in allowed_tools_by_role.values()):
            raise ChromeTaskServiceError("Role allowlists must be iterables of tool names.")
        try:
            tools = tuple(sorted(set(available_tools)))
            role_tools = {
                role: tuple(sorted(set(names)))
                for role, names in allowed_tools_by_role.items()
            }
        except (TypeError, ValueError) as error:
            raise ChromeTaskServiceError("Tool allowlists must contain valid names.") from error
        if any(not isinstance(name, str) or not name.strip() for name in tools):
            raise ChromeTaskServiceError("available_tools contains an invalid name.")
        for role, names in role_tools.items():
            if not isinstance(role, str) or not role.strip():
                raise ChromeTaskServiceError("Executor roles must be non-empty strings.")
            if any(not isinstance(name, str) or not name.strip() for name in names):
                raise ChromeTaskServiceError(f"Tool allowlist for {role} contains an invalid name.")
            if not set(names).issubset(set(tools)):
                raise ChromeTaskServiceError(f"Role {role} exceeds the global session tool allowlist.")
        if isinstance(max_total_tool_calls, bool) or not isinstance(max_total_tool_calls, int) or max_total_tool_calls < 0:
            raise ChromeTaskServiceError("max_total_tool_calls must be a non-negative integer.")

        self.session_task_id = session_task_id
        self.mode = mode
        self.available_tools = tools
        self.checkpoint_root = Path(checkpoint_root)
        self.ledger = ledger
        self.approvals = approval_registry or StepApprovalRegistry()
        self.planner = TaskPlanner(
            planner_gateway,
            available_tools=tools,
            research_tools=(),
            allowed_tools_by_role=role_tools,
            max_subtasks=max_subtasks,
            max_model_turns=1,
            max_execution_attempts=max_attempts,
            max_execution_model_turns=max_execution_model_turns,
            max_execution_tool_calls=max_total_tool_calls,
            max_execution_seconds=max_execution_seconds,
        )
        dispatcher = RoleBasedStepExecutor(executors_by_role)
        providers = {getattr(item, "provider", "unknown") for item in executors_by_role.values()}
        models = {getattr(item, "model", "unknown") for item in executors_by_role.values()}
        execution_provider = next(iter(providers)) if len(providers) == 1 else "cyber-role-dispatch"
        execution_model = next(iter(models)) if len(models) == 1 else "role-mapped"
        supervised = SupervisedStepExecutor(
            dispatcher,
            max_attempts=max_attempts,
            require_acceptance=True,
            evidence_verifier=evidence_verifier,
        )
        self.executor = _StepApprovalGate(
            supervised, mode=mode, approvals=self.approvals,
        )
        self.executor.provider = execution_provider
        self.executor.model = execution_model
        self.planner_provider = getattr(planner_gateway, "provider", "unknown")
        self.planner_model = getattr(planner_gateway, "model", "unknown")
        self.max_total_tool_calls = max_total_tool_calls
        self._execution_locks: dict[str, threading.RLock] = {}
        self._execution_locks_lock = threading.Lock()
        self._cancellation_events: dict[str, _CancellationSignal] = {}
        self._cancellation_events_lock = threading.Lock()

    def _execution_lock(self, execution_id: str) -> threading.RLock:
        with self._execution_locks_lock:
            return self._execution_locks.setdefault(execution_id, threading.RLock())

    def _cancellation_event(self, execution_id: str) -> _CancellationSignal:
        with self._cancellation_events_lock:
            return self._cancellation_events.setdefault(execution_id, _CancellationSignal())

    def cancel(self, execution_id: str) -> dict[str, Any] | None:
        if not isinstance(execution_id, str) or not TASK_ID.fullmatch(execution_id):
            raise ChromeTaskServiceError("execution_id does not satisfy the CYBER task ID contract.")
        self._cancellation_event(execution_id).set()
        with self._execution_lock(execution_id):
            checkpoint_path = self.checkpoint_root / f"{execution_id}.json"
            if not checkpoint_path.exists() and not checkpoint_path.is_symlink():
                self.approvals.cancel_task(execution_id)
                return None
            restored = load_task_checkpoint(execution_id, root=self.checkpoint_root)
            task = restored["task"]
            if (task.get("status") in {"pending", "blocked"}
                    and task.get("inflight_step") is None):
                task = transition_task(task, "cancelled", reason="session_stopped")
                save_task_checkpoint(task, root=self.checkpoint_root, ledger=self.ledger)
            self.approvals.cancel_task(execution_id)
            return task

    def submit(
        self,
        execution_id: str,
        objective: str,
        *,
        context: dict[str, Any] | None = None,
        scope: dict[str, Any] | None = None,
        constraints: list[str] | None = None,
        timeout_seconds: float = 125,
    ) -> dict[str, Any]:
        if not isinstance(execution_id, str) or not TASK_ID.fullmatch(execution_id):
            raise ChromeTaskServiceError("execution_id does not satisfy the CYBER task ID contract.")
        if context is not None and not isinstance(context, dict):
            raise ChromeTaskServiceError("context must be an object when supplied.")
        checkpoint_path = self.checkpoint_root / f"{execution_id}.json"
        if checkpoint_path.exists() or checkpoint_path.is_symlink():
            restored = load_task_checkpoint(execution_id, root=self.checkpoint_root)
            existing_task = restored["task"]
            if existing_task["status"] in {"completed", "failed", "cancelled"}:
                return {
                    "execution_id": execution_id,
                    "plan": None,
                    "task": existing_task,
                    "duplicate": True,
                    "pending_approval": self.approvals.pending_for_task(execution_id),
                }
            return self.resume(execution_id)
        plan = self.planner.create_plan(
            objective, context=context, timeout_seconds=timeout_seconds,
        )
        steps = self.planner.to_task_steps(plan)
        total_tool_calls = sum(step.get("budget", {}).get("max_tool_calls", 0) for step in steps)
        if total_tool_calls > self.max_total_tool_calls:
            raise TaskPlanningError(
                "Plan exceeds the session-wide tool-call budget; no step was executed."
            )
        task = create_task(
            execution_id, objective,
            scope=scope or {},
            constraints=constraints or [],
            context={
                **(copy.deepcopy(context) if isinstance(context, dict) else {}),
                "session_task_id": self.session_task_id,
                "planner_plan_id": plan["plan_id"],
                "planner_provider": self.planner_provider,
                "planner_model": self.planner_model,
            },
            plan=steps,
            provider=self.executor.provider,
            model=self.executor.model,
        )
        with self._execution_lock(execution_id):
            result = run_task(
                task, self.executor,
                checkpoint_root=self.checkpoint_root, ledger=self.ledger,
                cancel_event=self._cancellation_event(execution_id),
            )
        return {
            "execution_id": execution_id,
            "plan": plan,
            "task": result,
            "pending_approval": self.approvals.pending_for_task(execution_id),
        }

    def resume(self, execution_id: str) -> dict[str, Any]:
        with self._execution_lock(execution_id):
            return self._resume_unlocked(execution_id)

    def _resume_unlocked(self, execution_id: str) -> dict[str, Any]:
        result = resume_task(
            execution_id, self.executor,
            checkpoint_root=self.checkpoint_root, ledger=self.ledger,
            cancel_event=self._cancellation_event(execution_id),
        )
        return {
            "execution_id": execution_id,
            "task": result,
            "pending_approval": self.approvals.pending_for_task(execution_id),
        }

    def approve_and_resume(self, execution_id: str, approval_id: str) -> dict[str, Any]:
        with self._execution_lock(execution_id):
            self.approvals.approve(approval_id, execution_id)
            return self._resume_unlocked(execution_id)

    def reject_approval(self, execution_id: str, approval_id: str) -> dict[str, Any]:
        with self._execution_lock(execution_id):
            pending = self.approvals.pending_for_task(execution_id)
            if pending is None or pending.get("approval_id") != approval_id:
                raise ChromeTaskServiceError(
                    "Approval is unknown, expired, or bound to another task."
                )
            restored = load_task_checkpoint(execution_id, root=self.checkpoint_root)
            task = restored["task"]
            if task.get("status") != "blocked":
                raise ChromeTaskServiceError(
                    "Only a blocked task can be cancelled by rejecting its pending step."
                )
            cancelled = transition_task(
                task, "cancelled", reason="human_rejected_step",
            )
            save_task_checkpoint(
                cancelled, root=self.checkpoint_root, ledger=self.ledger,
            )
            rejected = self.approvals.reject(approval_id, execution_id)
            return {
                "execution_id": execution_id,
                "rejected_approval": rejected,
                "task": cancelled,
                "task_status": cancelled["status"],
                "pending_approval": self.approvals.pending_for_task(execution_id),
            }


__all__ = [
    "ChromeTaskService", "ChromeTaskServiceError", "StepApprovalRegistry",
]
