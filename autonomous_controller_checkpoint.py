"""Integrity-checked checkpoints for safe autonomous-controller resumption.

Controller checkpoints are stored separately from per-iteration task checkpoints.
Planning may be repeated after interruption because it is text-only. An executing
iteration is never replayed automatically; it must be reconciled through the task
orchestrator first.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from recovery_checkpoint import (
    DEFAULT_ROOT,
    RecoveryCheckpointError,
    load_recovery_checkpoint,
    save_recovery_checkpoint,
)
from secret_redaction import redact_sensitive_data

SCHEMA = "cyber-ia2-autonomous-controller-v1"


class AutonomousControllerCheckpointError(RuntimeError):
    """A controller checkpoint is missing, malformed, or unsafe to resume."""


def _checkpoint_root(root):
    return (Path(root) if root is not None else DEFAULT_ROOT) / "autonomous_controller"


def save_controller_checkpoint(task_id: str, state: dict[str, Any], *, root=None) -> dict:
    if not isinstance(state, dict) or state.get("task_id") != task_id:
        raise AutonomousControllerCheckpointError("Controller checkpoint identity mismatch.")
    if state.get("schema") != SCHEMA:
        raise AutonomousControllerCheckpointError("Unsupported controller checkpoint schema.")
    if state.get("phase") not in {"ready", "planning", "executing", "investigating", "terminal"}:
        raise AutonomousControllerCheckpointError("Invalid controller checkpoint phase.")
    try:
        safe_state = redact_sensitive_data(copy.deepcopy(state))
        if not isinstance(safe_state, dict):
            raise TypeError("redactor returned a non-object")
        payload = {
            "task_id": task_id,
            "objective": safe_state.get("objective"),
            "context": {},
            "messages": [],
            "plan": {},
            "decisions": {},
            "files": [],
            "results": {},
            "pending": [],
            "metadata": {"kind": SCHEMA, "state": safe_state},
        }
        return save_recovery_checkpoint(task_id, payload, root=_checkpoint_root(root))
    except (RecoveryCheckpointError, TypeError, ValueError) as error:
        raise AutonomousControllerCheckpointError("Could not persist controller checkpoint.") from error


def load_controller_checkpoint(task_id: str, *, root=None) -> dict:
    try:
        restored = load_recovery_checkpoint(task_id, root=_checkpoint_root(root))
    except RecoveryCheckpointError as error:
        raise AutonomousControllerCheckpointError("Controller checkpoint is missing or invalid.") from error
    metadata = restored["payload"].get("metadata", {})
    state = metadata.get("state") if isinstance(metadata, dict) else None
    if metadata.get("kind") != SCHEMA or not isinstance(state, dict):
        raise AutonomousControllerCheckpointError("Controller checkpoint payload is malformed.")
    if state.get("task_id") != task_id or state.get("schema") != SCHEMA:
        raise AutonomousControllerCheckpointError("Controller checkpoint binding mismatch.")
    if state.get("phase") not in {"ready", "planning", "executing", "investigating", "terminal"}:
        raise AutonomousControllerCheckpointError("Controller checkpoint phase is invalid.")
    return copy.deepcopy(state)


__all__ = [
    "AutonomousControllerCheckpointError",
    "save_controller_checkpoint",
    "load_controller_checkpoint",
]
