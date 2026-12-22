"""Strict, idempotent receiver for the first Chrome ↔ GPT command."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
from pathlib import Path
from typing import Callable

from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools

PROTOCOL = "CYBER_EXEC_V1"
RESULT_PROTOCOL = "CYBER_RESULT_V1"
_AGENT_ID = "chrome-gpt-bridge"
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_HASH_PATTERN = re.compile(r"^[a-f0-9]{64}$")
_TOP_KEYS = {"protocolo", "disparador", "task_id", "action_id", "payload_hash", "accion"}


class CommandRejected(ValueError):
    """A command failed the fixed protocol contract."""


def canonical_payload(command: dict) -> bytes:
    unsigned = {key: value for key, value in command.items() if key != "payload_hash"}
    try:
        return json.dumps(
            unsigned, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise CommandRejected("Command is not finite JSON data.") from error


def validate_command(command: object) -> dict:
    if not isinstance(command, dict) or set(command) != _TOP_KEYS:
        raise CommandRejected("Command fields do not match CYBER_EXEC_V1.")
    if command.get("protocolo") != PROTOCOL or command.get("disparador") != "EJECUTAR":
        raise CommandRejected("Unsupported protocol or trigger.")
    for field in ("task_id", "action_id"):
        value = command.get(field)
        if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
            raise CommandRejected(f"Invalid {field}.")
    supplied_hash = command.get("payload_hash")
    if not isinstance(supplied_hash, str) or not _HASH_PATTERN.fullmatch(supplied_hash):
        raise CommandRejected("Invalid payload_hash.")
    action = command.get("accion")
    if (not isinstance(action, dict) or set(action) != {"herramienta", "argumentos"}
            or action.get("herramienta") != "git.status"
            or action.get("argumentos") != {} or type(action.get("argumentos")) is not dict):
        raise CommandRejected("Only git.status with empty arguments is allowed.")
    calculated = hashlib.sha256(canonical_payload(command)).hexdigest()
    if not hmac.compare_digest(supplied_hash, calculated):
        raise CommandRejected("payload_hash mismatch.")
    return command


def build_command(task_id: str, action_id: str) -> dict:
    """Helper for tests and local protocol clients; never used to trust a received hash."""
    command = {
        "protocolo": PROTOCOL,
        "disparador": "EJECUTAR",
        "task_id": task_id,
        "action_id": action_id,
        "accion": {"herramienta": "git.status", "argumentos": {}},
    }
    command["payload_hash"] = hashlib.sha256(canonical_payload(command)).hexdigest()
    return command


def _invoke_git_status(workspace: Path) -> dict:
    registry = ToolRegistry()
    register_workspace_tools(registry, workspace, {_AGENT_ID})
    runtime = ToolRuntime(registry, max_result_bytes=32_000)
    return runtime.invoke(_AGENT_ID, "git.status", {})


def execute_command(
    command: object,
    workspace: str | Path,
    database_path: str | Path,
    *,
    executor: Callable[[Path], dict] | None = None,
) -> dict:
    """Validate, reserve atomically, execute the sole allowed read-only action, persist result."""
    order = validate_command(command)
    root = Path(workspace).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Workspace must be an existing directory.")
    db_path = Path(database_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    invoke = executor or _invoke_git_status

    with sqlite3.connect(db_path, timeout=10, isolation_level=None) as db:
        db.execute("PRAGMA busy_timeout = 10000")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chrome_gpt_commands (
                task_id TEXT NOT NULL,
                action_id TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('in_progress','completado','fallido')),
                result_json TEXT,
                error_type TEXT,
                PRIMARY KEY(task_id, action_id)
            )
        """)
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT payload_hash, state, result_json, error_type "
            "FROM chrome_gpt_commands WHERE task_id=? AND action_id=?",
            (order["task_id"], order["action_id"]),
        ).fetchone()
        if existing:
            db.execute("COMMIT")
            old_hash, state, result_json, error_type = existing
            if not hmac.compare_digest(old_hash, order["payload_hash"]):
                raise CommandRejected("action_id already exists with a different payload_hash.")
            if state == "in_progress":
                return _result(order, "in_progress", None, repeated=True)
            if state == "completado":
                return _result(order, "completado", json.loads(result_json), repeated=True)
            return _result(order, "fallido", {"error_type": error_type}, repeated=True)
        db.execute(
            "INSERT INTO chrome_gpt_commands(task_id, action_id, payload_hash, state) "
            "VALUES (?, ?, ?, 'in_progress')",
            (order["task_id"], order["action_id"], order["payload_hash"]),
        )
        db.execute("COMMIT")

    try:
        actual_result = invoke(root)
        result_json = json.dumps(actual_result, ensure_ascii=False, allow_nan=False)
    except Exception as error:
        error_type = type(error).__name__
        with sqlite3.connect(db_path, timeout=10) as db:
            db.execute(
                "UPDATE chrome_gpt_commands SET state='fallido', error_type=? "
                "WHERE task_id=? AND action_id=? AND payload_hash=? AND state='in_progress'",
                (error_type, order["task_id"], order["action_id"], order["payload_hash"]),
            )
        return _result(order, "fallido", {"error_type": error_type}, repeated=False)

    with sqlite3.connect(db_path, timeout=10) as db:
        db.execute(
            "UPDATE chrome_gpt_commands SET state='completado', result_json=? "
            "WHERE task_id=? AND action_id=? AND payload_hash=? AND state='in_progress'",
            (result_json, order["task_id"], order["action_id"], order["payload_hash"]),
        )
    return _result(order, "completado", actual_result, repeated=False)


def _result(order: dict, state: str, result: dict | None, *, repeated: bool) -> dict:
    return {
        "protocolo": RESULT_PROTOCOL,
        "task_id": order["task_id"],
        "action_id": order["action_id"],
        "payload_hash": order["payload_hash"],
        "estado": state,
        "resultado": result,
        "repetida": repeated,
        "no_confiable": True,
    }


__all__ = [
    "CommandRejected", "build_command", "canonical_payload",
    "execute_command", "validate_command",
]
