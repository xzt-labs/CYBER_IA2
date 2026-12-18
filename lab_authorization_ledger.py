"""Durable, atomic consumption of synthetic lab authorizations.

Uses the existing ExecutionLedger SQLite database and hash chain. This module
adds no network or execution capability; it records one bounded fixture operation.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone

from execution_ledger import (
    GENESIS, ExecutionLedger, LedgerError, _canonical, _clean, _digest, _redact_text,
)

_NAMESPACE = "cyber_ia2.lab_authorization"
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_EVENT_TYPE = "lab_authorization_operation_v1"


class AuthorizationConsumptionError(LedgerError):
    """A durable authorization budget could not be safely consumed."""


class AuthorizationConsumptionLedger(ExecutionLedger):
    """ExecutionLedger with atomic replay protection and persistent budgets."""

    def consume_authorization_operation(
        self, *, authorization_id: str, authorization_digest: str,
        max_operations: int, operation_id: str, asset_id: str, operation: str,
    ) -> dict:
        values = (
            ("authorization_id", authorization_id),
            ("asset_id", asset_id),
            ("operation", operation),
        )
        for name, value in values:
            if not isinstance(value, str) or not value.strip() or len(value) > 256:
                raise AuthorizationConsumptionError(f"{name} must be non-empty bounded text.")
        if not isinstance(authorization_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}", authorization_digest
        ):
            raise AuthorizationConsumptionError("Authorization digest is malformed.")
        if isinstance(max_operations, bool) or not isinstance(max_operations, int) or not 1 <= max_operations <= 100:
            raise AuthorizationConsumptionError("Authorization operation budget is invalid.")
        if not isinstance(operation_id, str) or not _OPERATION_ID.fullmatch(operation_id):
            raise AuthorizationConsumptionError("A unique operation_id is required.")

        db = self.connect()
        try:
            # Serializes budget checks and event insertion across threads/processes.
            db.execute("BEGIN IMMEDIATE")
            integrity = db.execute("PRAGMA quick_check").fetchall()
            if not integrity or any(row[0] != "ok" for row in integrity):
                raise AuthorizationConsumptionError("Ledger integrity check failed; operation denied.")

            rows = db.execute(
                "SELECT * FROM execution_events ORDER BY sequence"
            ).fetchall()
            previous_hash = GENESIS
            used = 0
            for expected_sequence, row in enumerate(rows, 1):
                item = dict(row)
                if item["sequence"] != expected_sequence or item["previous_hash"] != previous_hash:
                    raise AuthorizationConsumptionError("Ledger hash chain is broken; operation denied.")
                try:
                    payload = {
                        key: item[key] for key in (
                            "event_id", "created_at", "namespace", "task_fingerprint", "task",
                            "status", "tool", "tool_version", "model", "environment",
                            "duration_ms", "cost_microunits", "evidence_sha256", "previous_hash",
                        )
                    }
                    payload["validator_results"] = json.loads(item["validator_results"])
                    payload["metadata"] = json.loads(item["metadata"])
                    calculated = _digest(previous_hash, _canonical(payload))
                except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                    raise AuthorizationConsumptionError(
                        "Ledger contains an unreadable event; operation denied."
                    ) from error
                if calculated != item["event_hash"]:
                    raise AuthorizationConsumptionError("Ledger hash verification failed; operation denied.")
                previous_hash = item["event_hash"]

                metadata = payload["metadata"]
                if not isinstance(metadata, dict):
                    raise AuthorizationConsumptionError("Ledger metadata is malformed; operation denied.")
                if metadata.get("authorization_event_type") != _EVENT_TYPE:
                    continue
                if metadata.get("authorization_id") == authorization_id:
                    if metadata.get("authorization_digest") != authorization_digest:
                        raise AuthorizationConsumptionError(
                            "Authorization ID was previously used with a different contract."
                        )
                    if metadata.get("operation_id") == operation_id:
                        raise AuthorizationConsumptionError("Duplicate or replayed operation_id.")
                    used += 1

            if used >= max_operations:
                raise AuthorizationConsumptionError("Authorization operation budget exhausted.")

            created_at = datetime.now(timezone.utc).isoformat()
            event_id = "authop-" + hashlib.sha256(
                (authorization_digest + ":" + operation_id).encode("utf-8")
            ).hexdigest()
            task = _redact_text(
                f"lab authorization {authorization_id} operation {operation_id}"[:16384]
            )
            import hashlib as _hashlib
            evidence_hash = _hashlib.sha256(_canonical({
                "authorization_digest": authorization_digest,
                "operation_id": operation_id,
                "asset_id": asset_id,
                "operation": operation,
            }).encode("utf-8")).hexdigest()
            metadata = _clean({
                "authorization_event_type": _EVENT_TYPE,
                "authorization_id": authorization_id,
                "authorization_digest": authorization_digest,
                "operation_id": operation_id,
                "asset_id": asset_id,
                "operation": operation,
                "max_operations": max_operations,
                "consumed_ordinal": used + 1,
            })
            fingerprint = _hashlib.sha256(task.casefold().encode("utf-8")).hexdigest()
            previous = db.execute(
                "SELECT event_hash FROM execution_events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            previous_hash = previous["event_hash"] if previous else GENESIS
            payload = {
                "event_id": event_id, "created_at": created_at,
                "namespace": _NAMESPACE, "task_fingerprint": fingerprint,
                "task": task, "status": "completed", "tool": "synthetic_lab_adapter",
                "tool_version": "1", "model": "none", "environment": "synthetic_fixture",
                "duration_ms": 0, "cost_microunits": None,
                "evidence_sha256": evidence_hash, "validator_results": [],
                "metadata": metadata, "previous_hash": previous_hash,
            }
            event_hash = _digest(previous_hash, _canonical(payload))
            db.execute("""
                INSERT INTO execution_events (
                    event_id,created_at,namespace,task_fingerprint,task,status,tool,
                    tool_version,model,environment,duration_ms,cost_microunits,
                    evidence_sha256,validator_results,metadata,previous_hash,event_hash
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (
                event_id, created_at, _NAMESPACE, fingerprint, task, "completed",
                "synthetic_lab_adapter", "1", "none", "synthetic_fixture", 0, None,
                evidence_hash, "[]", _canonical(metadata), previous_hash, event_hash,
            ))
            sequence = db.execute("SELECT last_insert_rowid()").fetchone()[0]
            db.commit()
            return {
                "sequence": sequence, "event_id": event_id,
                "authorization_id": authorization_id,
                "operation_id": operation_id, "consumed": used + 1,
                "remaining": max_operations - used - 1, "event_hash": event_hash,
            }
        except AuthorizationConsumptionError:
            db.rollback()
            raise
        except (sqlite3.DatabaseError, OSError, LedgerError) as error:
            db.rollback()
            raise AuthorizationConsumptionError(
                "Durable authorization ledger unavailable; operation denied."
            ) from error
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


__all__ = ["AuthorizationConsumptionError", "AuthorizationConsumptionLedger"]
