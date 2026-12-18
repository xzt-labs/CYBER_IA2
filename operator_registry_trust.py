"""Authenticated, short-lived operator-registry snapshots with durable anti-rollback.

The checkpoint store is an external trust anchor. A local in-memory or SQLite
store that can be restored independently of the registry is not sufficient for
production unless rollback is otherwise prevented.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from cryptography.exceptions import InvalidSignature
from trusted_time import TrustedTimeClock

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)

OPERATOR_REGISTRY_SNAPSHOT_SCHEMA = "cyber-ia2-operator-registry-snapshot-v1"
_REGISTRY_DOMAIN = b"CYBER_IA2_OPERATOR_REGISTRY_SNAPSHOT_V1\x00"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_SNAPSHOT_AGE_SECONDS = 60
_MAX_SNAPSHOT_BYTES = 256 * 1024
_MAX_JSON_DEPTH = 32
_MAX_JSON_NODES = 20000
_MAX_OPERATORS = 4096


class OperatorRegistryTrustError(ValueError):
    """An operator-registry snapshot or its monotonic checkpoint was rejected."""


def _validate_json_value(value: Any, *, depth: int, budget: list[int]) -> None:
    budget[0] += 1
    if budget[0] > _MAX_JSON_NODES or depth > _MAX_JSON_DEPTH:
        raise OperatorRegistryTrustError("Registry snapshot exceeds structural limits.")
    if value is None or type(value) is bool:
        return
    if type(value) is int:
        if value.bit_length() > 4096:
            raise OperatorRegistryTrustError("Registry snapshot integer exceeds size limits.")
        return
    if type(value) is float:
        if not math.isfinite(value):
            raise OperatorRegistryTrustError("Registry snapshot numbers must be finite.")
        return
    if type(value) is str:
        try:
            budget[1] += len(value.encode("utf-8"))
        except UnicodeError as error:
            raise OperatorRegistryTrustError("Registry snapshot contains invalid Unicode.") from error
        if budget[1] > _MAX_SNAPSHOT_BYTES:
            raise OperatorRegistryTrustError("Registry snapshot exceeds the 256 KiB size limit.")
        return
    if type(value) is list:
        for item in value:
            _validate_json_value(item, depth=depth + 1, budget=budget)
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise OperatorRegistryTrustError("Registry snapshot object keys must be strings.")
            _validate_json_value(key, depth=depth + 1, budget=budget)
            _validate_json_value(item, depth=depth + 1, budget=budget)
        return
    raise OperatorRegistryTrustError("Registry snapshot must contain only plain JSON values.")


def _canonical_bytes(value: Any) -> bytes:
    _validate_json_value(value, depth=0, budget=[0, 0])
    try:
        encoded = json.dumps(
            value, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise OperatorRegistryTrustError("Registry snapshot must be finite JSON data.") from error
    if len(encoded) > _MAX_SNAPSHOT_BYTES:
        raise OperatorRegistryTrustError("Registry snapshot exceeds the 256 KiB size limit.")
    return encoded


def operator_registry_snapshot_bytes(snapshot: Any) -> bytes:
    required = {"schema", "revision", "issued_at", "expires_at", "operators"}
    if type(snapshot) is not dict or set(snapshot) != required:
        raise OperatorRegistryTrustError("Operator-registry snapshot fields are incomplete or unknown.")
    if type(snapshot["operators"]) is not dict or len(snapshot["operators"]) > _MAX_OPERATORS:
        raise OperatorRegistryTrustError("Operator registry must be a bounded plain object.")
    return _REGISTRY_DOMAIN + _canonical_bytes(snapshot)


def sign_operator_registry_snapshot(
    snapshot: Any, *, private_key_bytes: bytes,
) -> dict[str, str]:
    """Test/issuer helper. Production signing keys must remain outside CYBER_IA2."""
    if not isinstance(private_key_bytes, bytes) or len(private_key_bytes) != 32:
        raise OperatorRegistryTrustError("Registry signing key must be 32 raw Ed25519 bytes.")
    try:
        signature = Ed25519PrivateKey.from_private_bytes(private_key_bytes).sign(
            operator_registry_snapshot_bytes(snapshot)
        )
    except (TypeError, ValueError) as error:
        raise OperatorRegistryTrustError("Could not sign operator-registry snapshot.") from error
    return {"algorithm": "Ed25519", "signature": base64.b64encode(signature).decode("ascii")}


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise OperatorRegistryTrustError(f"Registry {field} timestamp is malformed.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise OperatorRegistryTrustError(f"Registry {field} timestamp is malformed.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise OperatorRegistryTrustError(f"Registry {field} timestamp must include a timezone.")
    return parsed.astimezone(timezone.utc)


class AuthenticatedOperatorRegistryProvider:
    """Verify each signed registry snapshot and advance an external monotonic checkpoint.

    checkpoint_store must implement:
      read() -> {"revision": int, "fingerprint": str}
      compare_and_set(expected_revision: int, new_revision: int, fingerprint: str) -> bool

    The checkpoint MUST be provisioned out of band before this verifier is enabled;
    None is always rejected and never treated as a fresh installation. compare_and_set
    must be atomic/linearizable and durable across process and host restarts.
    Only literal True confirms CAS; False or an exception is ambiguous/fail-closed.
    read-after-write must return the exact committed checkpoint. A retry after an
    ambiguous commit safely reconciles by reading the already-committed revision.
    """

    def __init__(
        self,
        snapshot_provider: Callable[[], Mapping[str, Any]],
        *,
        trusted_key_id: str,
        trusted_public_key: bytes,
        checkpoint_store: Any,
        clock: Callable[[], datetime],
        max_snapshot_age_seconds: int = 60,
    ):
        if not callable(snapshot_provider):
            raise OperatorRegistryTrustError("A registry snapshot provider is required.")
        if (not isinstance(trusted_key_id, str) or not trusted_key_id
                or len(trusted_key_id) > 128):
            raise OperatorRegistryTrustError("Trusted registry key ID is invalid.")
        if not isinstance(trusted_public_key, bytes) or len(trusted_public_key) != 32:
            raise OperatorRegistryTrustError("Trusted registry Ed25519 public key must be 32 bytes.")
        if not callable(getattr(checkpoint_store, "read", None)) or not callable(
            getattr(checkpoint_store, "compare_and_set", None)
        ):
            raise OperatorRegistryTrustError("A durable monotonic checkpoint store is required.")
        if (isinstance(max_snapshot_age_seconds, bool)
                or not isinstance(max_snapshot_age_seconds, int)
                or not 1 <= max_snapshot_age_seconds <= _MAX_SNAPSHOT_AGE_SECONDS):
            raise OperatorRegistryTrustError("Registry snapshot age must be between 1 and 60 seconds.")
        self._provider = snapshot_provider
        self._key_id = trusted_key_id
        self._public_key = Ed25519PublicKey.from_public_bytes(trusted_public_key)
        self._checkpoint = checkpoint_store
        if not isinstance(clock, TrustedTimeClock):
            raise OperatorRegistryTrustError(
                "A TrustedTimeClock is required; arbitrary or host-local clocks are forbidden."
            )
        self._clock = clock
        self._max_age = max_snapshot_age_seconds

    def __call__(self) -> Mapping[str, Any]:
        try:
            envelope = self._provider()
            if not isinstance(envelope, Mapping) or set(envelope) != {
                "snapshot", "key_id", "algorithm", "signature",
            }:
                raise OperatorRegistryTrustError("Registry signature envelope is malformed.")
            if envelope["key_id"] != self._key_id or envelope["algorithm"] != "Ed25519":
                raise OperatorRegistryTrustError("Registry signing identity or algorithm is not trusted.")
            snapshot = envelope["snapshot"]
            signed_bytes = operator_registry_snapshot_bytes(snapshot)
            # Detach all subsequent checks/returns from provider-owned mutable objects.
            snapshot = json.loads(signed_bytes[len(_REGISTRY_DOMAIN):].decode("utf-8"))
            encoded = envelope["signature"]
            if not isinstance(encoded, str) or len(encoded) > 128:
                raise OperatorRegistryTrustError("Registry signature encoding is malformed.")
            try:
                signature = base64.b64decode(encoded, validate=True)
                if len(signature) != 64:
                    raise ValueError("signature length")
                self._public_key.verify(signature, signed_bytes)
            except (ValueError, TypeError, binascii.Error, InvalidSignature) as error:
                raise OperatorRegistryTrustError("Registry snapshot signature is invalid.") from error

            revision = snapshot["revision"]
            if (snapshot["schema"] != OPERATOR_REGISTRY_SNAPSHOT_SCHEMA
                    or isinstance(revision, bool) or not isinstance(revision, int)
                    or revision < 1 or not isinstance(snapshot["operators"], Mapping)):
                raise OperatorRegistryTrustError("Registry snapshot schema or revision is invalid.")
            issued = _timestamp(snapshot["issued_at"], "issued_at")
            expires = _timestamp(snapshot["expires_at"], "expires_at")
            now = self._clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
                raise OperatorRegistryTrustError("Registry verifier clock must be timezone-aware.")
            now = now.astimezone(timezone.utc)
            if (expires <= issued or (expires - issued).total_seconds() > self._max_age
                    or issued > now or expires <= now):
                raise OperatorRegistryTrustError("Registry snapshot is expired or outside its freshness window.")

            fingerprint = hashlib.sha256(signed_bytes).hexdigest()
            checkpoint = self._checkpoint.read()
            if checkpoint is None:
                raise OperatorRegistryTrustError(
                    "Operator registry checkpoint is uninitialized; provision it out of band."
                )
            if not isinstance(checkpoint, Mapping) or set(checkpoint) != {"revision", "fingerprint"}:
                raise OperatorRegistryTrustError("Monotonic registry checkpoint is malformed.")
            checkpoint_revision = checkpoint["revision"]
            checkpoint_fingerprint = checkpoint["fingerprint"]
            if (isinstance(checkpoint_revision, bool) or not isinstance(checkpoint_revision, int)
                    or checkpoint_revision < 1 or not isinstance(checkpoint_fingerprint, str)
                    or not _SHA256.fullmatch(checkpoint_fingerprint)):
                raise OperatorRegistryTrustError("Monotonic registry checkpoint values are invalid.")

            if revision < checkpoint_revision:
                raise OperatorRegistryTrustError("Operator registry revision rollback detected.")
            if revision == checkpoint_revision:
                if fingerprint != checkpoint_fingerprint:
                    raise OperatorRegistryTrustError("Registry content changed without a revision increment.")
            else:
                if self._checkpoint.compare_and_set(
                    checkpoint_revision, revision, fingerprint,
                ) is not True:
                    raise OperatorRegistryTrustError("Registry monotonic checkpoint CAS failed or returned an ambiguous result.")
                committed = self._checkpoint.read()
                if (not isinstance(committed, Mapping)
                        or set(committed) != {"revision", "fingerprint"}
                        or isinstance(committed.get("revision"), bool)
                        or not isinstance(committed.get("revision"), int)
                        or committed.get("revision") != revision
                        or not isinstance(committed.get("fingerprint"), str)
                        or committed.get("fingerprint") != fingerprint):
                    raise OperatorRegistryTrustError("Registry checkpoint read-after-write mismatch.")

            # Recheck freshness after checkpoint I/O, which is outside our process.
            final_now = self._clock()
            if (not isinstance(final_now, datetime) or final_now.tzinfo is None
                    or final_now.utcoffset() is None
                    or expires <= final_now.astimezone(timezone.utc)):
                raise OperatorRegistryTrustError("Registry snapshot expired during checkpoint verification.")
            return {
                "schema": "cyber-ia2-operator-registry-v1",
                "revision": revision,
                "issued_at": snapshot["issued_at"],
                "expires_at": snapshot["expires_at"],
                "operators": dict(snapshot["operators"]),
            }
        except OperatorRegistryTrustError:
            raise
        except Exception as error:
            raise OperatorRegistryTrustError("Operator registry trust provider failed closed.") from error


__all__ = [
    "AuthenticatedOperatorRegistryProvider", "OPERATOR_REGISTRY_SNAPSHOT_SCHEMA",
    "OperatorRegistryTrustError", "operator_registry_snapshot_bytes",
    "sign_operator_registry_snapshot",
]
