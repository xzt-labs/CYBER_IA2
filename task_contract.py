"""Versioned, provider-neutral task contract and checkpoint adapter."""
from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from typing import Any

from recovery_checkpoint import (
    RecoveryCheckpointError,
    load_recovery_checkpoint,
    save_recovery_checkpoint,
)
from secret_redaction import redact_sensitive_data

SCHEMA = "cyber-ia2-task-v1"
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
STATUSES = {"pending", "running", "blocked", "completed", "failed", "cancelled"}
TERMINAL = {"completed", "failed", "cancelled"}
TRANSITIONS = {
    "pending": {"running", "cancelled"},
    "running": {"blocked", "completed", "failed", "cancelled"},
    "blocked": {"running", "cancelled"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
}


class TaskContractError(ValueError):
    """Invalid task contract, state transition, or checkpoint mapping."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _nonempty(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TaskContractError(f"{field} debe ser texto no vacío.")
    return value.strip()


def create_task(task_id: str, objective: str, *, scope=None, constraints=None,
                context=None, plan=None, provider=None, model=None) -> dict[str, Any]:
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise TaskContractError("task_id no cumple el formato seguro.")
    now = _now()
    task = {
        "schema": SCHEMA, "schema_version": 1, "task_id": task_id,
        "revision": 1, "objective": _nonempty(objective, "objective"),
        "scope": copy.deepcopy(scope if scope is not None else {}),
        "constraints": copy.deepcopy(constraints if constraints is not None else []),
        "status": "pending", "plan": copy.deepcopy(plan if plan is not None else []),
        "completed_steps": [], "pending_steps": [],
        "decisions": [], "evidence_refs": [], "artifacts": [],
        "failures": [], "context": copy.deepcopy(context if context is not None else {}),
        "messages": [], "results": {}, "created_at": now, "updated_at": now,
        "execution": {"provider": provider, "model": model},
    }
    validate_task(task)
    return task


def validate_task(task: Any) -> dict[str, Any]:
    if not isinstance(task, dict):
        raise TaskContractError("La tarea debe ser un objeto.")
    required = {
        "schema", "schema_version", "task_id", "revision", "objective",
        "scope", "constraints", "status", "plan", "completed_steps",
        "pending_steps", "decisions", "evidence_refs", "artifacts",
        "failures", "context", "messages", "results", "created_at",
        "updated_at", "execution",
    }
    missing = sorted(required - task.keys())
    if missing:
        raise TaskContractError("Faltan campos: " + ", ".join(missing))
    if task["schema"] != SCHEMA or task["schema_version"] != 1:
        raise TaskContractError("Versión de contrato no compatible.")
    if not isinstance(task["task_id"], str) or not TASK_ID.fullmatch(task["task_id"]):
        raise TaskContractError("task_id no válido.")
    _nonempty(task["objective"], "objective")
    if isinstance(task["revision"], bool) or not isinstance(task["revision"], int) or task["revision"] < 1:
        raise TaskContractError("revision debe ser un entero positivo.")
    if task["status"] not in STATUSES:
        raise TaskContractError("status no permitido.")
    for field in ("scope", "context", "results", "execution"):
        if not isinstance(task[field], dict):
            raise TaskContractError(f"{field} debe ser un objeto.")
    for field in ("constraints", "plan", "completed_steps", "pending_steps",
                  "decisions", "evidence_refs", "artifacts", "failures", "messages"):
        if not isinstance(task[field], list):
            raise TaskContractError(f"{field} debe ser una lista.")
    for field in ("created_at", "updated_at"):
        _nonempty(task[field], field)
    return task


def transition_task(task: dict[str, Any], new_status: str, *, reason=None) -> dict[str, Any]:
    validate_task(task)
    if new_status not in STATUSES:
        raise TaskContractError("Nuevo estado no permitido.")
    if new_status not in TRANSITIONS[task["status"]]:
        raise TaskContractError(f"Transición no permitida: {task['status']} -> {new_status}.")
    updated = copy.deepcopy(task)
    updated["status"] = new_status
    updated["revision"] += 1
    updated["updated_at"] = _now()
    if reason is not None:
        updated["decisions"].append({
            "type": "status_transition", "from": task["status"],
            "to": new_status, "reason": str(reason),
            "recorded_at": updated["updated_at"],
        })
    return updated


def reopen_reconciled_task(task: dict[str, Any], *, reconciliation_id: str,
                            verifier_id: str, outcome: str,
                            evidence: dict[str, Any]) -> dict[str, Any]:
    """Reopen a failed task only after a checkpoint-bound explicit reconciliation."""
    validate_task(task)
    if task["status"] != "failed":
        raise TaskContractError("Only a failed task can be reopened by terminal reconciliation.")
    if (not isinstance(reconciliation_id, str) or not reconciliation_id
            or not isinstance(verifier_id, str) or not verifier_id
            or outcome not in {"confirmed_applied", "confirmed_not_applied"}
            or not isinstance(evidence, dict) or not evidence):
        raise TaskContractError("Terminal reconciliation identity and evidence are required.")
    updated = copy.deepcopy(task)
    updated["status"] = "blocked"
    updated["revision"] += 1
    updated["updated_at"] = _now()
    updated["decisions"].append({
        "type": "terminal_task_reconciliation",
        "reconciliation_id": reconciliation_id,
        "verifier_id": verifier_id, "outcome": outcome,
        "evidence": copy.deepcopy(evidence),
        "recorded_at": updated["updated_at"],
    })
    validate_task(updated)
    return updated


def update_task(task: dict[str, Any], **changes) -> dict[str, Any]:
    """Apply a controlled revision without permitting identity/schema/status mutation."""
    validate_task(task)
    forbidden = {"schema", "schema_version", "task_id", "revision", "status",
                 "created_at", "updated_at"}
    if forbidden.intersection(changes):
        raise TaskContractError("Los campos de identidad, estado y revisión no se editan aquí.")
    updated = copy.deepcopy(task)
    updated.update(copy.deepcopy(changes))
    updated["revision"] += 1
    updated["updated_at"] = _now()
    validate_task(updated)
    return updated


def to_checkpoint_payload(task: dict[str, Any]) -> dict[str, Any]:
    validate_task(task)
    safe = redact_sensitive_data(copy.deepcopy(task))
    return {
        "task_id": safe["task_id"], "objective": safe["objective"],
        "context": {
            "task_contract": safe, "scope": safe["scope"],
            "constraints": safe["constraints"],
        },
        "messages": safe["messages"],
        "plan": {"items": safe["plan"], "completed_steps": safe["completed_steps"],
                 "pending_steps": safe["pending_steps"]},
        "decisions": {"items": safe["decisions"]},
        "files": safe["artifacts"],
        "results": safe["results"],
        "pending": safe["pending_steps"],
        "metadata": {
            "contract_schema": SCHEMA, "revision": safe["revision"],
            "status": safe["status"], "provider": safe["execution"].get("provider"),
            "model": safe["execution"].get("model"),
        },
    }


def from_checkpoint_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise TaskContractError("Payload de checkpoint inválido.")
    contract = payload.get("context", {}).get("task_contract")
    if not isinstance(contract, dict):
        raise TaskContractError("El checkpoint no contiene task_contract versionado.")
    restored = copy.deepcopy(contract)
    validate_task(restored)
    if restored["task_id"] != payload.get("task_id") or restored["objective"] != payload.get("objective"):
        raise TaskContractError("La identidad u objetivo del contrato no coincide con el checkpoint.")
    return restored


def save_task_checkpoint(task: dict[str, Any], *, root=None, ledger=None) -> dict[str, Any]:
    validate_task(task)
    payload = to_checkpoint_payload(task)
    saved = save_recovery_checkpoint(task["task_id"], payload, root=root)
    if ledger is not None:
        ledger.append(
            namespace="cyber_ia2.tasks", task=task["objective"],
            status="completed" if task["status"] == "completed" else
                   "failed" if task["status"] == "failed" else
                   "cancelled" if task["status"] == "cancelled" else "started",
            tool="task_contract.save_checkpoint", evidence={
                "task_id": task["task_id"], "revision": task["revision"],
                "checkpoint_sha256": saved["sha256"], "task_status": task["status"],
            }, duration_ms=0, model=str(task["execution"].get("model") or "none"),
            metadata={"task_id": task["task_id"], "revision": task["revision"],
                      "provider": task["execution"].get("provider")},
        )
    return saved


def load_task_checkpoint(task_id: str, *, root=None) -> dict[str, Any]:
    restored = load_recovery_checkpoint(task_id, root=root)
    task = from_checkpoint_payload(restored["payload"])
    return {"task": task, "sha256": restored["sha256"], "path": restored["path"]}


__all__ = [
    "SCHEMA", "STATUSES", "TERMINAL", "TaskContractError", "create_task",
    "validate_task", "transition_task", "reopen_reconciled_task", "update_task", "to_checkpoint_payload",
    "from_checkpoint_payload", "save_task_checkpoint", "load_task_checkpoint",
]
