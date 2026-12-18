"""Provider-neutral adapter for a remote monotonic ledger checkpoint service.

The backend MUST provide linearizable compare-and-swap semantics and durable
state. This module contains no HTTP client, credentials, or provider SDK.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Protocol, runtime_checkable

from lab_authorization_anchor import LedgerAnchorError

_GENESIS = "0" * 64


@runtime_checkable
class MonotonicAnchorBackend(Protocol):
    """Contract implemented by a remote service or HSM-backed store.

    read_checkpoint must return the current durable checkpoint for anchor_id.
    compare_and_swap must atomically compare the expected version, sequence and
    hash, then replace the checkpoint. A successful return means durable commit.
    """

    def read_checkpoint(self, anchor_id: str) -> dict: ...

    def compare_and_swap(
        self, anchor_id: str, *, expected_version: int,
        expected_sequence: int, expected_hash: str, new_checkpoint: dict,
    ) -> bool: ...


class RemoteMonotonicLedgerAnchor:
    """Fail-closed client adapter for an externally monotonic checkpoint.

    Authentication, transport security, authorization, durability and
    linearizability belong to the injected backend. A local mock is suitable
    only for tests and provides no remote security guarantee.
    """

    def __init__(self, *, anchor_id: str, backend: MonotonicAnchorBackend):
        if not isinstance(anchor_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", anchor_id
        ):
            raise LedgerAnchorError("Remote anchor_id is malformed.")
        if not isinstance(backend, MonotonicAnchorBackend):
            raise LedgerAnchorError("A backend implementing the monotonic CAS contract is required.")
        self.anchor_id = anchor_id
        self.backend = backend

    def _read(self) -> dict:
        try:
            state = self.backend.read_checkpoint(self.anchor_id)
        except Exception as error:
            raise LedgerAnchorError("Remote monotonic anchor is unavailable.") from error
        if not isinstance(state, dict) or set(state) != {
            "anchor_id", "version", "checkpoint_sequence",
            "ledger_sequence", "ledger_hash", "operation_id",
        }:
            raise LedgerAnchorError("Remote checkpoint schema is invalid.")
        if state["anchor_id"] != self.anchor_id:
            raise LedgerAnchorError("Remote checkpoint belongs to another anchor.")
        for field in ("version", "checkpoint_sequence", "ledger_sequence"):
            if isinstance(state[field], bool) or not isinstance(state[field], int) or state[field] < 0:
                raise LedgerAnchorError("Remote checkpoint counters are invalid.")
        if not isinstance(state["ledger_hash"], str) or not re.fullmatch(
            r"[0-9a-f]{64}", state["ledger_hash"]
        ):
            raise LedgerAnchorError("Remote checkpoint hash is invalid.")
        if state["checkpoint_sequence"] == 0:
            if (state["version"] != 0 or state["ledger_sequence"] != 0
                    or state["ledger_hash"] != _GENESIS or state["operation_id"] is not None):
                raise LedgerAnchorError("Remote anchor genesis state is invalid.")
        elif (state["version"] < 1
              or state["version"] != state["checkpoint_sequence"]
              or state["checkpoint_sequence"] < 1
              or state["ledger_sequence"] < 1
              or not isinstance(state["operation_id"], str)
              or not state["operation_id"]):
            raise LedgerAnchorError("Remote checkpoint state is incomplete.")
        return dict(state)

    def verify_matches(self, sequence: int, ledger_hash: str) -> dict:
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
            raise LedgerAnchorError("Local ledger sequence is invalid.")
        if not isinstance(ledger_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", ledger_hash):
            raise LedgerAnchorError("Local ledger hash is invalid.")
        state = self._read()
        if state["ledger_sequence"] != sequence or state["ledger_hash"] != ledger_hash:
            raise LedgerAnchorError("Local SQLite ledger and remote monotonic anchor disagree.")
        anchor_hash = (
            _GENESIS if state["checkpoint_sequence"] == 0
            else hashlib.sha256(json.dumps(
                state, sort_keys=True, ensure_ascii=False,
                separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")).hexdigest()
        )
        return {
            "valid": True, "sequence": sequence, "anchor_hash": anchor_hash,
            "anchor_version": state["version"],
            "checkpoint_sequence": state["checkpoint_sequence"],
            "anchor_id": self.anchor_id,
        }

    def append(
        self, sequence: int, ledger_hash: str, operation_id: str | None = None,
    ) -> dict:
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            raise LedgerAnchorError("Remote ledger sequence is invalid.")
        if not isinstance(ledger_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", ledger_hash):
            raise LedgerAnchorError("Remote ledger hash is invalid.")
        if not isinstance(operation_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", operation_id
        ):
            raise LedgerAnchorError("A valid operation_id is required for remote idempotency.")

        current = self._read()
        desired = {
            "anchor_id": self.anchor_id,
            "checkpoint_sequence": current["checkpoint_sequence"] + 1,
            "ledger_sequence": sequence,
            "ledger_hash": ledger_hash,
            "operation_id": operation_id,
        }
        if (current["ledger_sequence"] == sequence
                and current["ledger_hash"] == ledger_hash
                and current["operation_id"] == operation_id):
            return {
                "sequence": current["checkpoint_sequence"],
                "ledger_sequence": sequence, "idempotent": True,
            }
        if sequence <= current["ledger_sequence"]:
            raise LedgerAnchorError("Remote anchor refuses a stale or non-monotonic ledger sequence.")

        try:
            committed = self.backend.compare_and_swap(
                self.anchor_id,
                expected_version=current["version"],
                expected_sequence=current["ledger_sequence"],
                expected_hash=current["ledger_hash"],
                new_checkpoint=desired,
            )
        except Exception as error:
            # A lost acknowledgement is distinguishable from an uncommitted
            # request only if a subsequent authoritative read succeeds.
            try:
                observed = self._read()
            except LedgerAnchorError:
                raise LedgerAnchorError(
                    "Remote CAS outcome is unknown; operation denied pending reconciliation."
                ) from error
            if (observed["ledger_sequence"] == sequence
                    and observed["ledger_hash"] == ledger_hash
                    and observed["operation_id"] == operation_id):
                return {
                    "sequence": observed["checkpoint_sequence"],
                    "ledger_sequence": sequence, "idempotent": True,
                }
            raise LedgerAnchorError("Remote CAS failed; operation denied.") from error

        try:
            observed = self._read()
        except LedgerAnchorError as error:
            raise LedgerAnchorError(
                "Remote CAS acknowledgement cannot be verified; operation denied."
            ) from error
        committed_state = (
            observed["ledger_sequence"] == sequence
            and observed["ledger_hash"] == ledger_hash
            and observed["operation_id"] == operation_id
            and observed["checkpoint_sequence"] == desired["checkpoint_sequence"]
        )
        if not committed_state:
            raise LedgerAnchorError("Remote CAS was rejected or superseded; operation denied.")
        return {
            "sequence": observed["checkpoint_sequence"],
            "ledger_sequence": sequence, "idempotent": False,
        }


__all__ = ["MonotonicAnchorBackend", "RemoteMonotonicLedgerAnchor"]
