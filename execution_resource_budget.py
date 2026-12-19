"""Durable, provider-neutral resource budget with crash-safe reservations.

Reservations are committed before an operation starts. Unsettled reservations
remain charged after process failure; callers must reconcile them explicitly.
This is tamper-evident only through local filesystem/SQLite controls, not an
external anti-rollback trust anchor.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

from safe_io import ensure_private_directory

DIMENSIONS = ("model_turns", "tool_calls", "tokens")


class ResourceBudgetError(RuntimeError):
    """Invalid budget configuration, exhausted budget, or unsafe operation."""


class ResourceBudgetExhausted(ResourceBudgetError):
    """A requested operation cannot be reserved within the global budget."""


class ResourceBudget:
    """SQLite-backed atomic budget shared by planner and specialist components."""

    def __init__(self, budget_id: str, limits: dict[str, int | None], *,
                 path=None, max_tokens_per_call: int | None = None):
        if not isinstance(budget_id, str) or not budget_id.strip():
            raise ResourceBudgetError("budget_id must be non-empty text.")
        if not isinstance(limits, dict) or set(limits) != set(DIMENSIONS):
            raise ResourceBudgetError("limits must define model_turns, tool_calls and tokens.")
        normalized = {}
        for key, value in limits.items():
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ResourceBudgetError(f"limits.{key} must be a non-negative integer or null.")
            normalized[key] = value
        if max_tokens_per_call is not None and (
            isinstance(max_tokens_per_call, bool)
            or not isinstance(max_tokens_per_call, int)
            or max_tokens_per_call < 1
        ):
            raise ResourceBudgetError("max_tokens_per_call must be a positive integer.")
        if normalized["tokens"] is not None and max_tokens_per_call is None:
            raise ResourceBudgetError(
                "A token limit requires max_tokens_per_call so token capacity can be reserved before inference."
            )
        self.budget_id = budget_id.strip()
        self.limits = normalized
        self.max_tokens_per_call = max_tokens_per_call
        if path is None:
            state_home = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
            path = state_home / "cyber_ia2" / "resource_budgets.sqlite3"
        self.path = Path(os.path.abspath(os.fspath(path)))
        ensure_private_directory(self.path.parent, create=True)
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            info = None
        except OSError as error:
            raise ResourceBudgetError("Cannot inspect resource budget database.") from error
        if info is not None and (
            stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
            or (os.name == "posix" and (info.st_uid != os.geteuid() or info.st_nlink != 1))
        ):
            raise ResourceBudgetError("Resource budget database must be a private regular file.")
        if info is None:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                descriptor = os.open(self.path, flags, 0o600)
                os.close(descriptor)
            except FileExistsError as error:
                raise ResourceBudgetError("Resource budget database appeared during initialization.") from error
            except OSError as error:
                raise ResourceBudgetError("Cannot create private resource budget database.") from error
        self._initialize()

    @contextmanager
    def _connect(self):
        try:
            info = self.path.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise ResourceBudgetError("Unsafe resource budget database path.")
            if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_nlink != 1):
                raise ResourceBudgetError("Resource budget database ownership or link count is unsafe.")
            if os.name == "posix" and stat.S_IMODE(info.st_mode) & 0o077:
                os.chmod(self.path, 0o600, follow_symlinks=False)
            db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=30000")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            try:
                yield db
            finally:
                db.close()
        except ResourceBudgetError:
            raise
        except (OSError, sqlite3.Error) as error:
            raise ResourceBudgetError("Cannot open resource budget database.") from error

    def _initialize(self):
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS resource_budget_policies (
                    budget_id TEXT PRIMARY KEY,
                    limits_json TEXT NOT NULL,
                    max_tokens_per_call INTEGER
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS resource_budget_operations (
                    operation_id TEXT NOT NULL,
                    budget_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    reserved_json TEXT NOT NULL,
                    actual_json TEXT,
                    status TEXT NOT NULL CHECK(status IN ('reserved','settled')),
                    usage_known INTEGER NOT NULL DEFAULT 1 CHECK(usage_known IN (0,1)),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    settled_at TEXT,
                    PRIMARY KEY(budget_id,operation_id),
                    FOREIGN KEY(budget_id) REFERENCES resource_budget_policies(budget_id)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_resource_budget_operations ON resource_budget_operations(budget_id,status)")

        expected = json.dumps(self.limits, sort_keys=True, separators=(",", ":"))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT limits_json,max_tokens_per_call FROM resource_budget_policies WHERE budget_id=?",
                (self.budget_id,),
            ).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO resource_budget_policies(budget_id,limits_json,max_tokens_per_call) VALUES(?,?,?)",
                    (self.budget_id, expected, self.max_tokens_per_call),
                )
            elif row["limits_json"] != expected or row["max_tokens_per_call"] != self.max_tokens_per_call:
                db.rollback()
                raise ResourceBudgetError("Persisted budget policy differs; limits cannot be reset on resume.")
            db.commit()

    @staticmethod
    def _amounts(value: dict[str, int] | None, *, label: str) -> dict[str, int]:
        if value is None:
            value = {}
        if not isinstance(value, dict) or set(value) - set(DIMENSIONS):
            raise ResourceBudgetError(f"{label} contains unsupported dimensions.")
        result = {key: value.get(key, 0) for key in DIMENSIONS}
        for key, amount in result.items():
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                raise ResourceBudgetError(f"{label}.{key} must be a non-negative integer.")
        return result

    def reserve(self, operation_id: str, kind: str, amounts: dict[str, int]) -> dict[str, Any]:
        if not isinstance(operation_id, str) or not operation_id.strip() or len(operation_id) > 512:
            raise ResourceBudgetError("operation_id must be non-empty text up to 512 characters.")
        if not isinstance(kind, str) or not kind.strip():
            raise ResourceBudgetError("kind must be non-empty text.")
        requested = self._amounts(amounts, label="amounts")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM resource_budget_operations WHERE operation_id=? AND budget_id=?",
                (operation_id, self.budget_id),
            ).fetchone():
                db.rollback()
                raise ResourceBudgetError("Operation ID already exists; automatic replay is forbidden.")
            rows = db.execute(
                "SELECT reserved_json,actual_json,status FROM resource_budget_operations WHERE budget_id=?",
                (self.budget_id,),
            ).fetchall()
            used = {key: 0 for key in DIMENSIONS}
            for row in rows:
                charged = json.loads(row["actual_json"] or row["reserved_json"])
                for key in DIMENSIONS:
                    used[key] += charged[key]
            for key, amount in requested.items():
                limit = self.limits[key]
                if limit is not None and used[key] + amount > limit:
                    db.rollback()
                    raise ResourceBudgetExhausted(
                        f"Global {key} budget exhausted: {used[key]} used, {amount} requested, {limit} limit."
                    )
            db.execute(
                "INSERT INTO resource_budget_operations(operation_id,budget_id,kind,reserved_json,status) VALUES(?,?,?,?, 'reserved')",
                (operation_id, self.budget_id, kind,
                 json.dumps(requested, sort_keys=True, separators=(",", ":"))),
            )
            db.commit()
        return {"operation_id": operation_id, "status": "reserved", "reserved": requested}

    def settle(self, operation_id: str, actual: dict[str, int] | None = None) -> dict[str, Any]:
        """Settle measured usage; None conservatively charges the full reservation."""
        normalized = None if actual is None else self._amounts(actual, label="actual")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT reserved_json,status FROM resource_budget_operations WHERE operation_id=? AND budget_id=?",
                (operation_id, self.budget_id),
            ).fetchone()
            if row is None or row["status"] != "reserved":
                db.rollback()
                raise ResourceBudgetError("Only an existing unsettled reservation can be settled.")
            reserved = json.loads(row["reserved_json"])
            charged = reserved if normalized is None else normalized
            db.execute(
                "UPDATE resource_budget_operations SET actual_json=?,status='settled',usage_known=?,settled_at=CURRENT_TIMESTAMP WHERE operation_id=? AND budget_id=?",
                (json.dumps(charged, sort_keys=True, separators=(",", ":")),
                 0 if normalized is None else 1, operation_id, self.budget_id),
            )
            db.commit()
        return {"operation_id": operation_id, "status": "settled",
                "actual": charged, "usage_unknown": actual is None}

    def operation_status(self, operation_id: str):
        with self._connect() as db:
            row = db.execute(
                "SELECT status,actual_json,reserved_json,kind FROM resource_budget_operations WHERE operation_id=? AND budget_id=?",
                (operation_id, self.budget_id),
            ).fetchone()
        if row is None:
            return None
        return {"status": row["status"], "kind": row["kind"],
                "charged": json.loads(row["actual_json"] or row["reserved_json"])}

    def snapshot(self) -> dict[str, Any]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT operation_id,kind,reserved_json,actual_json,status,usage_known,created_at FROM resource_budget_operations WHERE budget_id=? ORDER BY created_at,operation_id",
                (self.budget_id,),
            ).fetchall()
        used = {key: 0 for key in DIMENSIONS}
        inflight = []
        unmetered_token_operations = 0
        for row in rows:
            charged = json.loads(row["actual_json"] or row["reserved_json"])
            for key in DIMENSIONS:
                used[key] += charged[key]
            if row["kind"] == "model_turn" and row["status"] == "settled" and row["usage_known"] == 0:
                unmetered_token_operations += 1
            if row["status"] == "reserved":
                inflight.append({"operation_id": row["operation_id"], "kind": row["kind"],
                                 "reserved": charged, "created_at": row["created_at"]})
        remaining = {
            key: None if self.limits[key] is None else max(0, self.limits[key] - used[key])
            for key in DIMENSIONS
        }
        return {"budget_id": self.budget_id, "limits": dict(self.limits),
                "used": used, "remaining": remaining, "inflight": inflight,
                "operation_count": len(rows), "unmetered_token_operations": unmetered_token_operations}

    def reserve_model_turn(self, operation_id: str) -> dict[str, Any]:
        return self.reserve(operation_id, "model_turn", {
            "model_turns": 1,
            **({"tokens": self.max_tokens_per_call} if self.max_tokens_per_call is not None else {}),
        })

    def settle_model_turn(self, operation_id: str, usage: dict[str, int] | None):
        actual = {"model_turns": 1}
        if usage is not None and "tokens" in usage:
            actual["tokens"] = usage["tokens"]
        return self.settle(operation_id, actual if usage is not None else None)

    def reserve_tool_call(self, operation_id: str) -> dict[str, Any]:
        return self.reserve(operation_id, "tool_call", {"tool_calls": 1})

    def settle_tool_call(self, operation_id: str):
        return self.settle(operation_id, {"tool_calls": 1})


__all__ = ["ResourceBudget", "ResourceBudgetError", "ResourceBudgetExhausted", "DIMENSIONS"]
