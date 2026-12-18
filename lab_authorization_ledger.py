"""Durable, atomic consumption of synthetic lab authorizations.

Uses the existing ExecutionLedger SQLite database and hash chain. This module
adds no network or execution capability; it records one bounded fixture operation.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from execution_ledger import (
    GENESIS, ExecutionLedger, LedgerError, _canonical, _clean, _digest, _redact_text,
)
from lab_authorization_anchor import LedgerAnchorError, SignedFileLedgerAnchor
from remote_ledger_anchor import MonotonicAnchorBackend, RemoteMonotonicLedgerAnchor

_NAMESPACE = "cyber_ia2.lab_authorization"
_OPERATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_EVENT_TYPE = "lab_authorization_operation_v1"


class AuthorizationConsumptionError(LedgerError):
    """A durable authorization budget could not be safely consumed."""


class AuthorizationConsumptionLedger(ExecutionLedger):
    """ExecutionLedger with persistent budgets and a required external anchor."""

    def __init__(self, path=None, *, anchor, initialize=True):
        if not isinstance(anchor, (SignedFileLedgerAnchor, RemoteMonotonicLedgerAnchor)):
            raise AuthorizationConsumptionError(
                "A signed file anchor or remote monotonic CAS anchor is required."
            )
        self.anchor = anchor
        super().__init__(path, initialize=initialize)
        if isinstance(anchor, SignedFileLedgerAnchor):
            # Compare resolved paths, not only immediate parents: an anchor in
            # any descendant directory is still inside the SQLite trust domain.
            try:
                ledger_path = self.path.resolve(strict=False)
                ledger_directory = ledger_path.parent
                anchor_path = Path(anchor.path).resolve(strict=False)
                try:
                    anchor_path.relative_to(ledger_directory)
                    inside_ledger_directory = True
                except ValueError:
                    inside_ledger_directory = False
            except (OSError, RuntimeError, ValueError) as error:
                raise AuthorizationConsumptionError(
                    "Could not establish separation between ledger and anchor paths."
                ) from error
            if anchor_path == ledger_path or inside_ledger_directory:
                raise AuthorizationConsumptionError(
                    "External anchor must be outside the entire SQLite ledger directory tree."
                )

    def verify_authorization_history(self) -> dict:
        """Verify SQLite, the global hash chain, and authorization event semantics."""
        base = self.verify()
        if not base.get("valid"):
            return {"valid": False, "checked": base.get("checked", 0),
                    "reason": base.get("reason", "ledger_invalid")}
        try:
            with self.connect() as db:
                rows = db.execute(
                    "SELECT * FROM execution_events WHERE namespace=? ORDER BY sequence",
                    (_NAMESPACE,),
                ).fetchall()
        except (sqlite3.DatabaseError, LedgerError, OSError):
            return {"valid": False, "checked": 0, "reason": "ledger_unavailable"}

        contracts = {}
        requests = set()
        counts = {}
        for index, row in enumerate(rows, 1):
            item = dict(row)
            try:
                metadata = json.loads(item["metadata"])
                auth_id = metadata["auth_id"]
                digest = metadata["auth_digest"]
                request_id = metadata["request_id"]
                budget = metadata["budget"]
                ordinal = metadata["ordinal"]
                if metadata.get("kind") != _EVENT_TYPE:
                    raise ValueError("event_type")
                if not isinstance(auth_id, str) or not auth_id.strip():
                    raise ValueError("authorization_id")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError("authorization_digest")
                if not isinstance(request_id, str) or not _OPERATION_ID.fullmatch(request_id):
                    raise ValueError("request_id")
                if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 100:
                    raise ValueError("budget")
                if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 1:
                    raise ValueError("ordinal")
                if item["event_id"] != "authop-" + hashlib.sha256(
                    (digest + ":" + request_id).encode("utf-8")
                ).hexdigest():
                    raise ValueError("event_id")
                if item["status"] != "completed" or item["tool"] != "synthetic_lab_adapter":
                    raise ValueError("event_status")
                prior = contracts.setdefault(auth_id, (digest, budget))
                if prior != (digest, budget):
                    raise ValueError("contract_changed")
                request_key = (auth_id, request_id)
                if request_key in requests:
                    raise ValueError("duplicate_request")
                requests.add(request_key)
                expected_ordinal = counts.get(auth_id, 0) + 1
                if ordinal != expected_ordinal or ordinal > budget:
                    raise ValueError("ordinal_or_budget")
                counts[auth_id] = ordinal
            except (KeyError, TypeError, ValueError):
                return {"valid": False, "checked": index - 1,
                        "failed_sequence": item.get("sequence"),
                        "reason": "authorization_event_invalid"}
        anchor_sequence = rows[-1]["sequence"] if rows else 0
        anchor_ledger_hash = rows[-1]["event_hash"] if rows else GENESIS
        try:
            anchor = self.anchor.verify_matches(anchor_sequence, anchor_ledger_hash)
        except LedgerAnchorError:
            return {"valid": False, "checked": len(rows), "reason": "external_anchor_mismatch"}
        return {
            "valid": True, "checked": len(rows),
            "authorizations": len(contracts), "operations": len(rows),
            "head_hash": base.get("head_hash"), "anchor_hash": anchor["anchor_hash"],
        }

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
            authorization_contracts = {}
            authorization_requests = set()
            authorization_counts = {}
            authorization_sequence = 0
            authorization_hash = GENESIS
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
                if item["namespace"] != _NAMESPACE:
                    continue
                authorization_sequence = item["sequence"]
                authorization_hash = item["event_hash"]
                try:
                    event_auth_id = metadata["auth_id"]
                    event_digest = metadata["auth_digest"]
                    event_request = metadata["request_id"]
                    event_budget = metadata["budget"]
                    event_ordinal = metadata["ordinal"]
                    if metadata.get("kind") != _EVENT_TYPE:
                        raise ValueError("event type")
                    if not isinstance(event_auth_id, str) or not event_auth_id.strip():
                        raise ValueError("authorization ID")
                    if not isinstance(event_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", event_digest):
                        raise ValueError("authorization digest")
                    if not isinstance(event_request, str) or not _OPERATION_ID.fullmatch(event_request):
                        raise ValueError("request ID")
                    if isinstance(event_budget, bool) or not isinstance(event_budget, int) or not 1 <= event_budget <= 100:
                        raise ValueError("budget")
                    if isinstance(event_ordinal, bool) or not isinstance(event_ordinal, int):
                        raise ValueError("ordinal")
                    if item["event_id"] != "authop-" + hashlib.sha256(
                        (event_digest + ":" + event_request).encode("utf-8")
                    ).hexdigest():
                        raise ValueError("event ID")
                    contract = authorization_contracts.setdefault(
                        event_auth_id, (event_digest, event_budget)
                    )
                    if contract != (event_digest, event_budget):
                        raise ValueError("authorization contract changed")
                    request_key = (event_auth_id, event_request)
                    if request_key in authorization_requests:
                        raise ValueError("duplicate request")
                    authorization_requests.add(request_key)
                    expected_ordinal = authorization_counts.get(event_auth_id, 0) + 1
                    if event_ordinal != expected_ordinal or event_ordinal > event_budget:
                        raise ValueError("invalid ordinal")
                    authorization_counts[event_auth_id] = event_ordinal
                except (KeyError, TypeError, ValueError) as error:
                    raise AuthorizationConsumptionError(
                        "Authorization history is malformed; operation denied."
                    ) from error
                if event_auth_id == authorization_id:
                    if event_digest != authorization_digest:
                        raise AuthorizationConsumptionError(
                            "Authorization ID was previously used with a different contract."
                        )
                    if event_budget != max_operations:
                        raise AuthorizationConsumptionError(
                            "Authorization budget differs from its recorded contract."
                        )
                    if event_request == operation_id:
                        raise AuthorizationConsumptionError("Duplicate or replayed operation_id.")
                    used += 1

            try:
                self.anchor.verify_matches(authorization_sequence, authorization_hash)
            except LedgerAnchorError as error:
                raise AuthorizationConsumptionError(
                    "External ledger anchor is missing or inconsistent; operation denied."
                ) from error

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
                "kind": _EVENT_TYPE,
                "auth_id": authorization_id,
                "auth_digest": authorization_digest,
                "request_id": operation_id,
                "asset": asset_id,
                "op": operation,
                "budget": max_operations,
                "ordinal": used + 1,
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
            # Anchor first, then SQLite commit. A crash between these durable
            # writes leaves an anchor-ahead mismatch and intentionally blocks
            # future operations; it is never repaired automatically.
            try:
                if isinstance(self.anchor, RemoteMonotonicLedgerAnchor):
                    self.anchor.append(sequence, event_hash, operation_id=operation_id)
                else:
                    self.anchor.append(sequence, event_hash)
            except LedgerAnchorError as error:
                raise AuthorizationConsumptionError(
                    "External ledger anchor could not be committed; operation denied."
                ) from error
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
            if db is not None:
                db.close()


__all__ = ["AuthorizationConsumptionError", "AuthorizationConsumptionLedger"]
