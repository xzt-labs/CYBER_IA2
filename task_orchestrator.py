"""Durable sequential task orchestrator with injectable provider executors.

The orchestrator owns task lifecycle and persistence. Provider-specific inference
is deliberately supplied through an executor object implementing execute(task,
step); no model SDK or network client is imported here.
"""
from __future__ import annotations

import copy
import time
from typing import Any, Protocol

from execution_ledger import ExecutionLedger
from recovery_checkpoint import RecoveryCheckpointError
from task_contract import (
    TaskContractError,
    load_task_checkpoint,
    save_task_checkpoint,
    transition_task,
    update_task,
    validate_task,
)

NAMESPACE = "cyber_ia2.orchestration"


class TaskExecutionError(RuntimeError):
    """Execution failed after the task state was safely recorded."""


class StepExecutor(Protocol):
    """Provider adapter contract; implementations may wrap any model/runtime."""

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        """Execute one step and return a structured result."""
        ...


class OrchestrationError(RuntimeError):
    """Invalid orchestration input or unsafe task lifecycle operation."""


def _step_id(step: Any, index: int) -> str:
    if isinstance(step, str) and step.strip():
        return step.strip()
    if isinstance(step, dict):
        value = step.get("id")
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise OrchestrationError(f"El paso {index} debe ser texto o incluir un id no vacío.")


def _normalize_plan(task: dict[str, Any]) -> dict[str, Any]:
    plan = task["plan"]
    seen = set()
    for index, step in enumerate(plan):
        identifier = _step_id(step, index)
        if identifier in seen:
            raise OrchestrationError(f"ID de paso duplicado: {identifier}.")
        seen.add(identifier)
    completed = task["completed_steps"]
    if len(completed) != len(set(completed)) or not set(completed).issubset(seen):
        raise OrchestrationError("completed_steps contiene IDs duplicados o ajenos al plan.")
    expected_pending = [ _step_id(step, i) for i, step in enumerate(plan)
                         if _step_id(step, i) not in set(completed) ]
    if task["pending_steps"]:
        if task["pending_steps"] != expected_pending:
            raise OrchestrationError("pending_steps no coincide con el plan y los pasos completados.")
        return task
    return update_task(task, pending_steps=expected_pending)


def _record(ledger, task, *, status, tool, evidence, provider=None, model=None):
    if ledger is None:
        return None
    return ledger.append(
        namespace=NAMESPACE, task=task["objective"], status=status,
        tool=tool, evidence=evidence, duration_ms=0,
        model=str(model or task["execution"].get("model") or "none"),
        metadata={
            "task_id": task["task_id"], "revision": task["revision"],
            "provider": provider or task["execution"].get("provider"),
            "task_status": task["status"],
        },
    )


def _persist(task, root, ledger):
    try:
        return save_task_checkpoint(task, root=root, ledger=ledger)
    except (RecoveryCheckpointError, TaskContractError, OSError) as error:
        raise OrchestrationError(
            f"No se pudo confirmar el checkpoint de la tarea {task['task_id']}."
        ) from error


def _executor_identity(executor, task):
    provider = getattr(executor, "provider", None) or task["execution"].get("provider")
    model = getattr(executor, "model", None) or task["execution"].get("model")
    return provider, model


def run_task(task: dict[str, Any], executor: StepExecutor, *, checkpoint_root=None,
             ledger: ExecutionLedger | None = None, max_steps: int | None = None) -> dict[str, Any]:
    """Run pending steps sequentially, checkpointing before and after each call.

    Executor results must contain status=completed|blocked|failed. Optional keys:
    output, decisions, evidence_refs, artifacts, provider, model.
    """
    validate_task(task)
    if executor is None or not callable(getattr(executor, "execute", None)):
        raise OrchestrationError("executor debe implementar execute(task, step).")
    if max_steps is not None and (
        isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 1
    ):
        raise OrchestrationError("max_steps debe ser un entero positivo.")
    current = _normalize_plan(copy.deepcopy(task))
    if current["status"] in {"completed", "failed", "cancelled"}:
        raise OrchestrationError("Una tarea terminal no se puede ejecutar de nuevo.")
    if current["status"] == "blocked":
        current = transition_task(current, "running", reason="resume_requested")
    elif current["status"] == "pending":
        current = transition_task(current, "running", reason="execution_started")
    provider, model = _executor_identity(executor, current)
    current = update_task(current, execution={"provider": provider, "model": model})
    _persist(current, checkpoint_root, ledger)
    _record(ledger, current, status="started", tool="task_orchestrator.run",
            evidence={"event": "task_started", "pending_steps": current["pending_steps"]},
            provider=provider, model=model)

    completed_this_run = 0
    while current["pending_steps"] and (max_steps is None or completed_this_run < max_steps):
        step_id = current["pending_steps"][0]
        index = next(i for i, item in enumerate(current["plan"]) if _step_id(item, i) == step_id)
        step = copy.deepcopy(current["plan"][index])
        # Persist the in-flight step before calling the executor. If the process
        # dies during the call, resume_task must fail closed rather than replay it.
        current = update_task(current, inflight_step=step_id)
        _persist(current, checkpoint_root, ledger)
        started = time.monotonic()
        try:
            result = executor.execute(copy.deepcopy(current), step)
        except Exception as error:
            elapsed = int((time.monotonic() - started) * 1000)
            failure = {"step_id": step_id, "error_type": type(error).__name__,
                       "message": str(error), "recorded_at": current["updated_at"]}
            current = update_task(
                current, inflight_step=None, failures=current["failures"] + [failure]
            )
            current = transition_task(current, "failed", reason="executor_exception")
            _persist(current, checkpoint_root, ledger)
            _record(ledger, current, status="failed", tool="task_orchestrator.execute",
                    evidence={"step_id": step_id, "error_type": type(error).__name__},
                    provider=provider, model=model)
            raise TaskExecutionError(
                f"Falló el paso {step_id}; el estado fallido quedó guardado."
            ) from error

        elapsed = int((time.monotonic() - started) * 1000)
        if not isinstance(result, dict) or result.get("status") not in {"completed", "blocked", "failed"}:
            raise OrchestrationError(
                "El ejecutor debe devolver un objeto con status completed, blocked o failed."
            )
        result_provider = result.get("provider", provider)
        result_model = result.get("model", model)
        if result_provider != provider or result_model != model:
            provider, model = result_provider, result_model
        execution = {"provider": provider, "model": model}
        messages = current["messages"] + (
            [{"role": "executor", "step_id": step_id, "content": str(result.get("output", ""))}]
            if result.get("output") is not None else []
        )
        decisions = current["decisions"] + result.get("decisions", [])
        evidence_refs = current["evidence_refs"] + result.get("evidence_refs", [])
        artifacts = current["artifacts"] + result.get("artifacts", [])
        results = copy.deepcopy(current["results"])
        results[step_id] = copy.deepcopy(result)
        current = update_task(
            current, execution=execution, inflight_step=None, messages=messages,
            decisions=decisions, evidence_refs=evidence_refs, artifacts=artifacts,
            results=results,
        )

        if result["status"] == "completed":
            current = update_task(
                current,
                completed_steps=current["completed_steps"] + [step_id],
                pending_steps=current["pending_steps"][1:],
            )
            completed_this_run += 1
            _record(ledger, current, status="completed", tool="task_orchestrator.execute",
                    evidence={"step_id": step_id, "result": result, "duration_ms": elapsed},
                    provider=provider, model=model)
        elif result["status"] == "blocked":
            current = transition_task(current, "blocked", reason=str(result.get("reason", "executor_blocked")))
            _persist(current, checkpoint_root, ledger)
            _record(ledger, current, status="interrupted", tool="task_orchestrator.execute",
                    evidence={"step_id": step_id, "reason": result.get("reason")},
                    provider=provider, model=model)
            return current
        else:
            current = update_task(
                current,
                failures=current["failures"] + [{
                    "step_id": step_id, "error_type": result.get("error_type", "ExecutorFailure"),
                    "message": str(result.get("error", "step_failed")),
                }],
            )
            current = transition_task(current, "failed", reason="executor_reported_failure")
            _persist(current, checkpoint_root, ledger)
            _record(ledger, current, status="failed", tool="task_orchestrator.execute",
                    evidence={"step_id": step_id, "error": result.get("error")},
                    provider=provider, model=model)
            return current

        _persist(current, checkpoint_root, ledger)

    if not current["pending_steps"]:
        current = transition_task(current, "completed", reason="all_steps_completed")
        _persist(current, checkpoint_root, ledger)
        _record(ledger, current, status="completed", tool="task_orchestrator.run",
                evidence={"completed_steps": current["completed_steps"]},
                provider=provider, model=model)
    return current


def resume_task(task_id: str, executor: StepExecutor, *, checkpoint_root=None,
                ledger: ExecutionLedger | None = None, max_steps: int | None = None) -> dict[str, Any]:
    """Restore a verified task checkpoint and continue its pending steps."""
    try:
        restored = load_task_checkpoint(task_id, root=checkpoint_root)
    except (RecoveryCheckpointError, TaskContractError) as error:
        raise OrchestrationError(f"No se puede reanudar {task_id}: checkpoint inválido o ausente.") from error
    task = restored["task"]
    inflight_step = task.get("inflight_step")
    if inflight_step:
        raise OrchestrationError(
            f"No se reanudará {task_id}: el paso {inflight_step} quedó en ejecución "
            "cuando el proceso terminó. Su resultado es incierto; requiere reconciliación "
            "explícita antes de continuar."
        )
    if task["status"] not in {"pending", "running", "blocked"}:
        raise OrchestrationError(f"La tarea {task_id} está en estado terminal: {task['status']}.")
    return run_task(task, executor, checkpoint_root=checkpoint_root, ledger=ledger,
                    max_steps=max_steps)


__all__ = [
    "NAMESPACE", "StepExecutor", "OrchestrationError", "TaskExecutionError",
    "run_task", "resume_task",
]
