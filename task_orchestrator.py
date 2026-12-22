"""Durable sequential task orchestrator with injectable provider executors.

The orchestrator owns task lifecycle and persistence. Provider-specific inference
is deliberately supplied through an executor object implementing execute(task,
step); no model SDK or network client is imported here.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any, Protocol

from execution_ledger import ExecutionLedger
from recovery_checkpoint import RecoveryCheckpointError
from result_comparator import compare_result
from task_contract import (
    TaskContractError,
    load_task_checkpoint,
    reopen_reconciled_task,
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
    ordered = []
    for index, step in enumerate(plan):
        identifier = _step_id(step, index)
        if identifier in seen:
            raise OrchestrationError(f"ID de paso duplicado: {identifier}.")
        dependencies = step.get("depends_on", []) if isinstance(step, dict) else []
        if (not isinstance(dependencies, list)
                or any(not isinstance(item, str) or not item.strip() for item in dependencies)
                or len(dependencies) != len(set(dependencies))):
            raise OrchestrationError(f"Dependencias inválidas en el paso {identifier}.")
        unresolved = set(dependencies) - seen
        if unresolved:
            raise OrchestrationError(
                f"El paso {identifier} no está topológicamente ordenado; "
                f"dependencias desconocidas o aún no ejecutadas: {sorted(unresolved)}."
            )
        seen.add(identifier)
        ordered.append(identifier)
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
    resuming_existing = task["status"] in {"running", "blocked"}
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
    role_identity_reader = getattr(executor, "role_identities", None)
    role_identity_snapshot = (
        role_identity_reader(copy.deepcopy(current))
        if callable(role_identity_reader) else None
    )
    if role_identity_snapshot is not None:
        try:
            current_roles = role_identity_snapshot
            if not isinstance(current_roles, dict):
                raise OrchestrationError("Executor returned malformed role identities.")
            pending_roles = set()
            for step_id in current["pending_steps"]:
                index = next(
                    i for i, item in enumerate(current["plan"])
                    if _step_id(item, i) == step_id
                )
                step = current["plan"][index]
                role = step.get("agent_role") if isinstance(step, dict) else None
                if role is None:
                    role = getattr(executor, "default_role", None)
                if not isinstance(role, str) or role not in current_roles:
                    raise OrchestrationError(
                        f"Pending step {step_id!r} has no stable role identity."
                    )
                pending_roles.add(role)
            previous_roles = current["execution"].get("role_identities", {})
            if not isinstance(previous_roles, dict):
                raise OrchestrationError("Checkpoint role identities are malformed.")
            missing_history = pending_roles - set(previous_roles)
            if current["completed_steps"] and missing_history:
                raise OrchestrationError(
                    "Legacy multi-role checkpoint has completed work but lacks identity history "
                    "for pending roles; resume is blocked to avoid trusting unknown provenance."
                )
            changed_roles = {
                role for role in pending_roles
                if previous_roles.get(role) != current_roles.get(role)
            }
            if changed_roles:
                revalidate = getattr(executor, "validate_resume", None)
                if not callable(revalidate):
                    raise OrchestrationError(
                        "Role provider/model switch requires an explicit capability revalidation adapter."
                    )
                validation = revalidate(
                    copy.deepcopy(current),
                    {"role_identities": copy.deepcopy(previous_roles)},
                    {"role_identities": copy.deepcopy(current_roles)},
                )
                if not isinstance(validation, dict) or validation.get("status") != "compatible":
                    raise OrchestrationError(
                        "Role provider/model switch capability revalidation did not confirm compatibility."
                    )
            adopted_roles = copy.deepcopy(previous_roles)
            if not adopted_roles:
                adopted_roles = copy.deepcopy(current_roles)
            else:
                for role in pending_roles:
                    adopted_roles[role] = copy.deepcopy(current_roles[role])
            provider = model = None
            current = update_task(
                current,
                execution={
                    "provider": None, "model": None,
                    "role_identities": adopted_roles,
                },
            )
        except OrchestrationError:
            raise
        except Exception as error:
            raise OrchestrationError(
                "Role-scoped capability revalidation failed; task checkpoint was preserved."
            ) from error
    else:
        previous_provider = current["execution"].get("provider")
        previous_model = current["execution"].get("model")
        provider, model = _executor_identity(executor, current)
        identity_changed = (
            previous_provider is not None and previous_model is not None
            and (previous_provider != provider or previous_model != model)
        )
        revalidate = getattr(executor, "validate_resume", None)
        # Capability revalidation is mandatory when the provider/model identity
        # changes. A process restart with the same implementation is not a switch.
        if identity_changed and not callable(revalidate):
            raise OrchestrationError(
                "Provider/model switch requires an explicit capability revalidation adapter."
            )
        if identity_changed:
            previous_identity = {"provider": previous_provider, "model": previous_model}
            current_identity = {"provider": provider, "model": model}
            try:
                validation = revalidate(
                    copy.deepcopy(current), previous_identity, current_identity
                )
            except Exception as error:
                raise OrchestrationError(
                    "Provider/model switch capability revalidation failed; task checkpoint was preserved."
                ) from error
            if not isinstance(validation, dict) or validation.get("status") != "compatible":
                raise OrchestrationError(
                    "Provider/model switch capability revalidation did not confirm compatibility."
                )
        current = update_task(
            current, execution={"provider": provider, "model": model},
        )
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
            attempt_callback = getattr(executor, "execute_with_attempt_callbacks", None)
            if callable(attempt_callback):
                def attempt_started(attempt_number, prior_attempts):
                    nonlocal current
                    results = copy.deepcopy(current["results"])
                    results[step_id] = {
                        "status": "in_progress",
                        "supervision": {
                            "status": "in_progress",
                            "attempts": copy.deepcopy(prior_attempts),
                            "active_attempt": {"attempt": attempt_number, "status": "in_flight"},
                        },
                    }
                    current = update_task(current, results=results)
                    _persist(current, checkpoint_root, ledger)

                def attempt_finished(record, attempts, feedback, supervision_status):
                    nonlocal current
                    results = copy.deepcopy(current["results"])
                    results[step_id] = {
                        "status": "in_progress",
                        "supervision": {
                            "status": "in_progress",
                            "attempts": copy.deepcopy(attempts),
                            "active_attempt": None,
                            "last_feedback": copy.deepcopy(feedback),
                            "max_attempts": step.get("budget", {}).get("max_attempts"),
                            "last_boundary": supervision_status,
                        },
                    }
                    current = update_task(current, results=results)
                    _persist(current, checkpoint_root, ledger)

                result = attempt_callback(
                    copy.deepcopy(current), step,
                    on_attempt_started=attempt_started,
                    on_attempt_finished=attempt_finished,
                )
            else:
                result = executor.execute(copy.deepcopy(current), step)
        except Exception as error:
            elapsed = int((time.monotonic() - started) * 1000)
            failure = {"step_id": step_id, "error_type": type(error).__name__,
                       "message": str(error), "recorded_at": current["updated_at"]}
            partial = current.get("results", {}).get(step_id, {})
            supervision = partial.get("supervision", {}) if isinstance(partial, dict) else {}
            active_attempt = supervision.get("active_attempt") if isinstance(supervision, dict) else None
            if isinstance(active_attempt, dict):
                # The executor raised after its durable intent was recorded.
                # The exception does not prove that no external effect occurred.
                current = update_task(
                    current, inflight_step=step_id,
                    failures=current["failures"] + [failure],
                )
                current = transition_task(current, "blocked", reason="uncertain_executor_exception")
                _persist(current, checkpoint_root, ledger)
                _record(ledger, current, status="interrupted", tool="task_orchestrator.execute",
                        evidence={"step_id": step_id, "error_type": type(error).__name__,
                                  "outcome": "unknown"},
                        provider=provider, model=model)
                raise TaskExecutionError(
                    f"El resultado del paso {step_id} es incierto; requiere reconciliación explícita."
                ) from error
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
        execution = copy.deepcopy(current["execution"])
        execution.update({"provider": provider, "model": model})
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
        partial = task.get("results", {}).get(inflight_step, {})
        supervision = partial.get("supervision", {}) if isinstance(partial, dict) else {}
        if (not isinstance(supervision, dict)
                or supervision.get("status") != "in_progress"
                or supervision.get("active_attempt") is not None
                or not isinstance(supervision.get("attempts"), list)):
            raise OrchestrationError(
                f"No se reanudará {task_id}: el resultado es incierto para el paso {inflight_step}; "
                "la invocación no tiene resultado confirmado y requiere reconciliación explícita."
            )
        task = update_task(task, inflight_step=None)
        _persist(task, checkpoint_root, ledger)
    if task["status"] not in {"pending", "running", "blocked"}:
        raise OrchestrationError(f"La tarea {task_id} está en estado terminal: {task['status']}.")
    return run_task(task, executor, checkpoint_root=checkpoint_root, ledger=ledger,
                    max_steps=max_steps)


def reconcile_inflight_step(task_id: str, verifier, *, checkpoint_root=None,
                            ledger: ExecutionLedger | None = None) -> dict[str, Any]:
    """Reconcile a crashed step using an explicitly trusted evidence verifier.

    The verifier must expose a stable non-empty verifier_id and accept
    (task, step, checkpoint_sha256). It must return verified=True, exact
    task_id/step_id/checkpoint_sha256 bindings, an allowed outcome, and evidence.
    confirmed_applied also requires a completed recovered result.

    The verifier is the trust boundary. This function validates bindings and
    structure but cannot independently authenticate an external evidence source.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise OrchestrationError("task_id es obligatorio.")
    verifier_id = getattr(verifier, "verifier_id", None)
    if not isinstance(verifier_id, str) or not verifier_id.strip():
        raise OrchestrationError("El verificador debe declarar un verifier_id estable.")
    if not callable(verifier):
        raise OrchestrationError("verifier debe ser invocable.")

    try:
        restored = load_task_checkpoint(task_id, root=checkpoint_root)
    except (RecoveryCheckpointError, TaskContractError) as error:
        raise OrchestrationError(
            f"No se puede reconciliar {task_id}: checkpoint inválido o ausente."
        ) from error
    task = restored["task"]
    step_id = task.get("inflight_step")
    if not step_id:
        raise OrchestrationError(f"La tarea {task_id} no tiene un paso en vuelo.")
    if not task["pending_steps"] or task["pending_steps"][0] != step_id:
        raise OrchestrationError("El paso en vuelo no coincide con el primer paso pendiente.")
    index = next(
        (i for i, item in enumerate(task["plan"]) if _step_id(item, i) == step_id),
        None,
    )
    if index is None:
        raise OrchestrationError("El paso en vuelo no existe en el plan.")
    step = copy.deepcopy(task["plan"][index])
    checkpoint_sha256 = restored["sha256"]
    proof = verifier(copy.deepcopy(task), copy.deepcopy(step), checkpoint_sha256)
    if not isinstance(proof, dict) or proof.get("verified") is not True:
        raise OrchestrationError("El verificador no confirmó evidencia verificable.")
    if (
        proof.get("task_id") != task_id
        or proof.get("step_id") != step_id
        or proof.get("checkpoint_sha256") != checkpoint_sha256
        or proof.get("verifier_id") != verifier_id
    ):
        raise OrchestrationError("La evidencia no está vinculada a esta tarea, paso y checkpoint.")
    outcome = proof.get("outcome")
    if outcome not in {"confirmed_applied", "confirmed_not_applied", "unknown"}:
        raise OrchestrationError("El verificador devolvió un outcome no permitido.")
    evidence = proof.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise OrchestrationError("La reconciliación requiere evidencia no vacía.")
    recovered_result = proof.get("result")
    if outcome == "confirmed_applied":
        if not isinstance(recovered_result, dict) or recovered_result.get("status") != "completed":
            raise OrchestrationError(
                "confirmed_applied requiere un resultado completed recuperado por el verificador."
            )
    elif recovered_result is not None:
        raise OrchestrationError("Solo confirmed_applied puede aportar un resultado recuperado.")

    identity = {
        "task_id": task_id, "step_id": step_id,
        "checkpoint_sha256": checkpoint_sha256, "verifier_id": verifier_id,
        "outcome": outcome, "evidence": evidence, "result": recovered_result,
    }
    try:
        canonical = json.dumps(identity, sort_keys=True, ensure_ascii=False,
                                separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OrchestrationError("La evidencia de reconciliación no es serializable.") from error
    reconciliation_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if ledger is not None:
        ledger.append(
            namespace=NAMESPACE, task=task["objective"],
            status=("completed" if outcome == "confirmed_applied"
                    else "failed" if outcome == "confirmed_not_applied"
                    else "interrupted"),
            tool="task_orchestrator.reconcile_inflight",
            evidence={"reconciliation_id": reconciliation_id,
                      "outcome": outcome, "evidence": evidence,
                      "recovered_result": recovered_result},
            duration_ms=0, model=str(task["execution"].get("model") or "none"),
            metadata={"task_id": task_id, "step_id": step_id,
                      "verifier_id": verifier_id,
                      "checkpoint_sha256": checkpoint_sha256,
                      "reconciliation_id": reconciliation_id},
            event_id="reconcile-" + reconciliation_id,
        )

    if outcome == "unknown":
        # Fail closed: preserve inflight_step so resume_task cannot replay it.
        return task

    partial_result = task.get("results", {}).get(step_id, {})
    partial_supervision = (
        partial_result.get("supervision", {}) if isinstance(partial_result, dict) else {}
    )
    active_attempt = (
        partial_supervision.get("active_attempt")
        if isinstance(partial_supervision, dict) else None
    )
    if isinstance(active_attempt, dict):
        attempts = partial_supervision.get("attempts", [])
        if not isinstance(attempts, list):
            raise OrchestrationError("El historial de intentos supervisados está malformado.")
        attempt_number = active_attempt.get("attempt")
        if (isinstance(attempt_number, bool) or not isinstance(attempt_number, int)
                or attempt_number != len(attempts) + 1):
            raise OrchestrationError("La identidad del intento en vuelo no coincide con el historial.")
        if outcome == "confirmed_applied":
            acceptance = step.get("acceptance")
            if not isinstance(acceptance, dict):
                raise OrchestrationError(
                    "No se adopta un efecto aplicado sin contrato de aceptación supervisada."
                )
            try:
                comparison = compare_result(recovered_result, acceptance)
            except Exception as error:
                raise OrchestrationError("No se pudo validar la aceptación del resultado recuperado.") from error
            if comparison.get("status") != "passed":
                raise OrchestrationError(
                    "El resultado recuperado no satisface todos los criterios de aceptación."
                )
            verification_policy = step.get("verification", {})
            verification_required = (
                verification_policy.get("required", False)
                if isinstance(verification_policy, dict) else False
            )
            verification = recovered_result.get("verification")
            if verification_required:
                minimum = verification_policy.get("min_independent_sources", 2)
                if (not isinstance(verification, dict)
                        or verification.get("status") != "verified"
                        or not isinstance(verification.get("verifier_id"), str)
                        or not verification.get("verifier_id").strip()
                        or isinstance(verification.get("min_independent_sources"), bool)
                        or not isinstance(verification.get("min_independent_sources"), int)
                        or verification["min_independent_sources"] < minimum):
                    raise OrchestrationError(
                        "El resultado recuperado carece de verificación independiente suficiente."
                    )
            attempt_record = {
                "attempt": attempt_number, "executor_status": "completed",
                "comparison": comparison, "result": copy.deepcopy(recovered_result),
                "terminal_success": True,
                **({"verification": copy.deepcopy(verification)}
                   if isinstance(verification, dict) else {}),
                "reconciliation_id": reconciliation_id,
            }
            attempts = attempts + [attempt_record]
            recovered_result = {
                **copy.deepcopy(recovered_result),
                "supervision": {
                    "status": "passed", "attempts": attempts,
                    "max_attempts": partial_supervision.get("max_attempts")
                                    or step.get("budget", {}).get("max_attempts", len(attempts)),
                    "acceptance": comparison,
                    **({"verification": copy.deepcopy(verification)}
                       if isinstance(verification, dict) else {}),
                },
            }
        else:
            attempt_record = {
                "attempt": attempt_number, "executor_status": "failed",
                "comparison": {"status": "failed", "checks": [],
                               "reason": "reconciled_confirmed_not_applied"},
                "result": {"status": "failed", "error": "confirmed_not_applied"},
                "terminal_success": False,
                "reconciliation_id": reconciliation_id,
            }
            attempts = attempts + [attempt_record]
            results = copy.deepcopy(task["results"])
            results[step_id] = {
                "status": "in_progress",
                "supervision": {
                    **copy.deepcopy(partial_supervision),
                    "status": "in_progress", "attempts": attempts,
                    "active_attempt": None,
                    "last_feedback": {
                        "reason": "reconciled_confirmed_not_applied",
                        "evidence": copy.deepcopy(evidence),
                    },
                },
            }
            task = update_task(task, results=results)

    decision = {
        "type": "inflight_reconciliation", "reconciliation_id": reconciliation_id,
        "step_id": step_id, "outcome": outcome, "verifier_id": verifier_id,
        "evidence": copy.deepcopy(evidence),
    }
    if outcome == "confirmed_applied":
        results = copy.deepcopy(task["results"])
        results[step_id] = copy.deepcopy(recovered_result)
        messages = task["messages"] + [{
            "role": "executor", "step_id": step_id,
            "content": str(recovered_result.get("output", "")),
        }]
        task = update_task(
            task, inflight_step=None, results=results, messages=messages,
            decisions=task["decisions"] + [decision],
            evidence_refs=task["evidence_refs"] + [
                {"type": "reconciliation", "reconciliation_id": reconciliation_id,
                 "verifier_id": verifier_id, "evidence": copy.deepcopy(evidence)}
            ],
            artifacts=task["artifacts"] + copy.deepcopy(recovered_result.get("artifacts", [])),
            completed_steps=task["completed_steps"] + [step_id],
            pending_steps=task["pending_steps"][1:],
        )
    else:
        # A trusted verifier proved the effect did not occur. Leave the step
        # pending and clear inflight so normal execution may safely retry it.
        task = update_task(
            task, inflight_step=None,
            decisions=task["decisions"] + [decision],
            evidence_refs=task["evidence_refs"] + [
                {"type": "reconciliation", "reconciliation_id": reconciliation_id,
                 "verifier_id": verifier_id, "evidence": copy.deepcopy(evidence)}
            ],
        )
    _persist(task, checkpoint_root, ledger)
    return task


def reconcile_terminal_task(task_id: str, verifier, *, checkpoint_root=None,
                            ledger: ExecutionLedger | None = None) -> dict[str, Any]:
    """Reopen a failed task only with checkpoint-bound proof of the effect outcome.

    This is intentionally separate from resume_task: a failed task is terminal
    until a trusted verifier proves whether the pending effect was applied.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        raise OrchestrationError("task_id es obligatorio.")
    verifier_id = getattr(verifier, "verifier_id", None)
    if not isinstance(verifier_id, str) or not verifier_id.strip() or not callable(verifier):
        raise OrchestrationError("El reconciliador debe declarar verifier_id y ser invocable.")
    try:
        restored = load_task_checkpoint(task_id, root=checkpoint_root)
    except (RecoveryCheckpointError, TaskContractError) as error:
        raise OrchestrationError("No se puede reconciliar una tarea fallida con checkpoint inválido.") from error
    task = restored["task"]
    if task.get("status") != "failed" or task.get("inflight_step") is not None:
        raise OrchestrationError("Solo se reconcilian tareas failed sin un paso en vuelo.")
    if not task.get("pending_steps"):
        raise OrchestrationError("La tarea fallida no tiene un paso pendiente para reconciliar.")
    step_id = task["pending_steps"][0]
    index = next(
        (i for i, item in enumerate(task["plan"]) if _step_id(item, i) == step_id),
        None,
    )
    if index is None:
        raise OrchestrationError("El paso pendiente no existe en el plan.")
    step = copy.deepcopy(task["plan"][index])
    checkpoint_sha256 = restored["sha256"]
    proof = verifier(copy.deepcopy(task), copy.deepcopy(step), checkpoint_sha256)
    if not isinstance(proof, dict) or proof.get("verified") is not True:
        raise OrchestrationError("El reconciliador no confirmó evidencia verificable.")
    if (proof.get("task_id") != task_id or proof.get("step_id") != step_id
            or proof.get("checkpoint_sha256") != checkpoint_sha256
            or proof.get("verifier_id") != verifier_id):
        raise OrchestrationError("La prueba no está vinculada a esta tarea, paso y checkpoint.")
    outcome = proof.get("outcome")
    if outcome not in {"confirmed_applied", "confirmed_not_applied", "unknown"}:
        raise OrchestrationError("El resultado de reconciliación no está permitido.")
    evidence = proof.get("evidence")
    if not isinstance(evidence, dict) or not evidence:
        raise OrchestrationError("La reconciliación terminal requiere evidencia no vacía.")
    if outcome == "unknown":
        unknown_identity = {
            "task_id": task_id, "step_id": step_id,
            "checkpoint_sha256": checkpoint_sha256, "verifier_id": verifier_id,
            "outcome": "unknown", "evidence": evidence,
        }
        unknown_id = hashlib.sha256(json.dumps(
            unknown_identity, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        if ledger is not None:
            ledger.append(
                namespace=NAMESPACE, task=task["objective"], status="interrupted",
                tool="task_orchestrator.reconcile_terminal_task",
                evidence={"reconciliation_id": unknown_id, "outcome": "unknown",
                          "evidence": evidence},
                duration_ms=0, model=str(task["execution"].get("model") or "none"),
                metadata={"task_id": task_id, "step_id": step_id,
                          "verifier_id": verifier_id, "checkpoint_sha256": checkpoint_sha256,
                          "reconciliation_id": unknown_id},
                event_id="terminal-reconcile-" + unknown_id,
            )
        return task

    recovered_result = proof.get("result")
    if outcome == "confirmed_applied":
        if not isinstance(recovered_result, dict) or recovered_result.get("status") != "completed":
            raise OrchestrationError("confirmed_applied requiere un resultado completed recuperado.")
    elif recovered_result is not None:
        raise OrchestrationError("Solo confirmed_applied puede aportar un resultado recuperado.")

    previous_result = task.get("results", {}).get(step_id, {})
    previous_supervision = (
        previous_result.get("supervision", {}) if isinstance(previous_result, dict) else {}
    )
    if (not isinstance(previous_supervision, dict)
            or previous_supervision.get("active_attempt") is not None):
        raise OrchestrationError("El paso conserva un intento activo; use la reconciliación de paso en vuelo.")
    attempts = previous_supervision.get("attempts", [])
    if not isinstance(attempts, list) or any(not isinstance(item, dict) for item in attempts):
        raise OrchestrationError("El historial de intentos del paso está malformado.")

    comparison = None
    verification = None
    if outcome == "confirmed_applied" and isinstance(step.get("acceptance"), dict):
        try:
            comparison = compare_result(recovered_result, step["acceptance"])
        except Exception as error:
            raise OrchestrationError("No se pudo validar la aceptación del resultado recuperado.") from error
        if comparison.get("status") != "passed":
            raise OrchestrationError("El resultado recuperado no satisface los criterios de aceptación.")
        policy = step.get("verification", {})
        if isinstance(policy, dict) and policy.get("required") is True:
            verification = recovered_result.get("verification")
            minimum = policy.get("min_independent_sources", 2)
            if (not isinstance(verification, dict)
                    or verification.get("status") != "verified"
                    or not isinstance(verification.get("verifier_id"), str)
                    or not verification.get("verifier_id").strip()
                    or isinstance(verification.get("min_independent_sources"), bool)
                    or not isinstance(verification.get("min_independent_sources"), int)
                    or verification["min_independent_sources"] < minimum):
                raise OrchestrationError(
                    "El resultado recuperado no contiene verificación independiente suficiente."
                )

    identity = {
        "task_id": task_id, "step_id": step_id,
        "checkpoint_sha256": checkpoint_sha256, "verifier_id": verifier_id,
        "outcome": outcome, "evidence": evidence, "result": recovered_result,
    }
    try:
        canonical = json.dumps(identity, sort_keys=True, ensure_ascii=False,
                                separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise OrchestrationError("La evidencia terminal no es serializable.") from error
    reconciliation_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    if ledger is not None:
        ledger.append(
            namespace=NAMESPACE, task=task["objective"],
            status="completed" if outcome == "confirmed_applied" else "failed",
            tool="task_orchestrator.reconcile_terminal_task",
            evidence={"reconciliation_id": reconciliation_id, "outcome": outcome,
                      "evidence": evidence, "recovered_result": recovered_result},
            duration_ms=0, model=str(task["execution"].get("model") or "none"),
            metadata={"task_id": task_id, "step_id": step_id,
                      "verifier_id": verifier_id, "checkpoint_sha256": checkpoint_sha256,
                      "reconciliation_id": reconciliation_id},
            event_id="terminal-reconcile-" + reconciliation_id,
        )

    if outcome == "confirmed_not_applied":
        attempt_number = len(attempts) + 1
        attempt_record = {
            "attempt": attempt_number, "executor_status": "failed",
            "comparison": {"status": "failed", "checks": [],
                           "reason": "terminal_reconciliation_confirmed_not_applied"},
            "result": {"status": "failed", "error": "confirmed_not_applied"},
            "terminal_success": False, "reconciliation_id": reconciliation_id,
        }
        attempts = attempts + [attempt_record]
        partial = {
            "status": "in_progress",
            "supervision": {
                **copy.deepcopy(previous_supervision),
                "status": "in_progress", "attempts": attempts,
                "active_attempt": None,
                "last_feedback": {"reason": "reconciled_confirmed_not_applied",
                                  "evidence": copy.deepcopy(evidence)},
            },
        }
        changes = {"results": {**copy.deepcopy(task["results"]), step_id: partial}}
    else:
        result_for_task = copy.deepcopy(recovered_result)
        if comparison is not None:
            attempt_number = len(attempts) + 1
            attempt_record = {
                "attempt": attempt_number, "executor_status": "completed",
                "comparison": comparison, "result": copy.deepcopy(recovered_result),
                "terminal_success": True, "reconciliation_id": reconciliation_id,
                **({"verification": copy.deepcopy(verification)}
                   if isinstance(verification, dict) else {}),
            }
            attempts = attempts + [attempt_record]
            result_for_task["supervision"] = {
                "status": "passed", "attempts": attempts,
                "max_attempts": previous_supervision.get("max_attempts")
                                or step.get("budget", {}).get("max_attempts", len(attempts)),
                "acceptance": comparison,
                **({"verification": copy.deepcopy(verification)}
                   if isinstance(verification, dict) else {}),
            }
        changes = {
            "results": {**copy.deepcopy(task["results"]), step_id: result_for_task},
            "completed_steps": task["completed_steps"] + [step_id],
            "pending_steps": task["pending_steps"][1:],
            "messages": task["messages"] + [{
                "role": "executor", "step_id": step_id,
                "content": str(result_for_task.get("output", "")),
            }],
            "artifacts": task["artifacts"] + copy.deepcopy(result_for_task.get("artifacts", [])),
            "evidence_refs": task["evidence_refs"] + [{
                "type": "terminal_reconciliation",
                "reconciliation_id": reconciliation_id,
                "verifier_id": verifier_id,
                "evidence": copy.deepcopy(evidence),
            }],
        }

    task = reopen_reconciled_task(
        task, reconciliation_id=reconciliation_id, verifier_id=verifier_id,
        outcome=outcome, evidence=copy.deepcopy(evidence),
    )
    task = update_task(task, **changes)
    _persist(task, checkpoint_root, ledger)
    return task


__all__ = [
    "NAMESPACE", "StepExecutor", "OrchestrationError", "TaskExecutionError",
    "run_task", "resume_task", "reconcile_inflight_step", "reconcile_terminal_task",
]
