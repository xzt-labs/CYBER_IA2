"""Authenticated, short-lived attestor trust snapshots with monotonic anti-rollback.

The checkpoint is an external trust anchor and must be provisioned out of band.
In-memory fixtures do not establish production durability or linearizability.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from trusted_time import TrustedTimeClock

ATTESTOR_TRUST_SNAPSHOT_SCHEMA = "cyber-ia2-attestor-trust-snapshot-v1"
_DOMAIN = b"CYBER_IA2_ATTESTOR_TRUST_SNAPSHOT_V1\\x00"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_BYTES = 256 * 1024
_MAX_ATTESTORS = 4096
_MAX_AGE = 60


class AttestorTrustError(ValueError):
    """An attestor trust snapshot or its checkpoint was rejected."""


def _canonical(value: Any) -> bytes:
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise AttestorTrustError("Attestor trust snapshot must be finite JSON.") from error
    if len(raw) > _MAX_BYTES:
        raise AttestorTrustError("Attestor trust snapshot exceeds 256 KiB.")
    return raw


def attestor_trust_snapshot_bytes(snapshot: Any) -> bytes:
    required = {"schema", "revision", "issued_at", "expires_at", "attestors", "revoked_attestor_ids"}
    if type(snapshot) is not dict or set(snapshot) != required:
        raise AttestorTrustError("Attestor trust snapshot fields are incomplete or unknown.")
    if type(snapshot["attestors"]) is not dict or len(snapshot["attestors"]) > _MAX_ATTESTORS:
        raise AttestorTrustError("Attestor map is malformed or exceeds its limit.")
    if type(snapshot["revoked_attestor_ids"]) is not list:
        raise AttestorTrustError("Attestor revocation list must be an array.")
    return _DOMAIN + _canonical(snapshot)


def sign_attestor_trust_snapshot(snapshot: Any, *, private_key_bytes: bytes) -> dict[str, str]:
    if not isinstance(private_key_bytes, bytes) or len(private_key_bytes) != 32:
        raise AttestorTrustError("Trust-root Ed25519 private key must be 32 raw bytes.")
    try:
        signature = Ed25519PrivateKey.from_private_bytes(private_key_bytes).sign(attestor_trust_snapshot_bytes(snapshot))
    except (TypeError, ValueError) as error:
        raise AttestorTrustError("Could not sign attestor trust snapshot.") from error
    return {"algorithm": "Ed25519", "signature": base64.b64encode(signature).decode("ascii")}


def _time(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise AttestorTrustError(f"Attestor trust {field} is malformed.")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise AttestorTrustError(f"Attestor trust {field} is malformed.") from error
    if result.tzinfo is None or result.utcoffset() is None:
        raise AttestorTrustError(f"Attestor trust {field} must include a timezone.")
    return result.astimezone(timezone.utc)


class AuthenticatedAttestorTrustProvider:
    """Verify root-signed trust state and advance a durable monotonic checkpoint.

    checkpoint_store: read() -> {revision, fingerprint}; compare_and_set(old, new, fingerprint) -> literal True.
    Missing checkpoints are rejected. CAS must be atomic, durable, linearizable,
    authenticated, and resistant to rollback across restart/failover.
    """
    def __init__(self, snapshot_provider: Callable[[], Mapping[str, Any]], *,
                 trusted_key_id: str, trusted_public_key: bytes, checkpoint_store: Any,
                 clock: Callable[[], datetime], max_snapshot_age_seconds: int = 60):
        if not callable(snapshot_provider):
            raise AttestorTrustError("A trust snapshot provider is required.")
        if not isinstance(trusted_key_id, str) or not _ID.fullmatch(trusted_key_id):
            raise AttestorTrustError("Trust-root key ID is invalid.")
        if not isinstance(trusted_public_key, bytes) or len(trusted_public_key) != 32:
            raise AttestorTrustError("Trust-root Ed25519 public key must be 32 bytes.")
        if not callable(getattr(checkpoint_store, "read", None)) or not callable(getattr(checkpoint_store, "compare_and_set", None)):
            raise AttestorTrustError("A durable monotonic checkpoint store is required.")
        if isinstance(max_snapshot_age_seconds, bool) or not isinstance(max_snapshot_age_seconds, int) or not 1 <= max_snapshot_age_seconds <= _MAX_AGE:
            raise AttestorTrustError("Snapshot age must be between 1 and 60 seconds.")
        self._provider = snapshot_provider
        self._key_id = trusted_key_id
        self._public = Ed25519PublicKey.from_public_bytes(trusted_public_key)
        self._checkpoint = checkpoint_store
        if not isinstance(clock, TrustedTimeClock):
            raise AttestorTrustError(
                "A TrustedTimeClock is required; arbitrary or host-local clocks are forbidden."
            )
        self._clock = clock
        self._max_age = max_snapshot_age_seconds

    def __call__(self) -> Mapping[str, Any]:
        try:
            envelope = self._provider()
            if not isinstance(envelope, Mapping) or set(envelope) != {"snapshot", "key_id", "algorithm", "signature"}:
                raise AttestorTrustError("Trust snapshot envelope is malformed.")
            key_id, algorithm, encoded = envelope["key_id"], envelope["algorithm"], envelope["signature"]
            if key_id != self._key_id or algorithm != "Ed25519":
                raise AttestorTrustError("Trust-root identity or algorithm is not trusted.")
            signed = attestor_trust_snapshot_bytes(envelope["snapshot"])
            snapshot = json.loads(signed[len(_DOMAIN):].decode("utf-8"))
            if not isinstance(encoded, str) or len(encoded) > 128:
                raise AttestorTrustError("Trust snapshot signature encoding is malformed.")
            try:
                signature = base64.b64decode(encoded, validate=True)
                if len(signature) != 64:
                    raise ValueError("signature length")
                self._public.verify(signature, signed)
            except (ValueError, TypeError, binascii.Error, InvalidSignature) as error:
                raise AttestorTrustError("Trust snapshot signature is invalid.") from error

            revision = snapshot["revision"]
            if snapshot["schema"] != ATTESTOR_TRUST_SNAPSHOT_SCHEMA or isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                raise AttestorTrustError("Trust snapshot schema or revision is invalid.")
            issued, expires = _time(snapshot["issued_at"], "issued_at"), _time(snapshot["expires_at"], "expires_at")
            now = self._clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
                raise AttestorTrustError("Trust verifier clock must be timezone-aware.")
            now = now.astimezone(timezone.utc)
            if expires <= issued or (expires-issued).total_seconds() > self._max_age or issued > now or expires <= now:
                raise AttestorTrustError("Trust snapshot is expired or outside its freshness window.")

            keys = {}
            for attestor_id, entry in snapshot["attestors"].items():
                if not isinstance(attestor_id, str) or not _ID.fullmatch(attestor_id) or type(entry) is not dict or set(entry) != {"public_key"}:
                    raise AttestorTrustError("Attestor key entry is malformed.")
                raw = entry["public_key"]
                if not isinstance(raw, str) or len(raw) > 64:
                    raise AttestorTrustError("Attestor public key encoding is malformed.")
                try:
                    key = base64.b64decode(raw, validate=True)
                except (ValueError, binascii.Error) as error:
                    raise AttestorTrustError("Attestor public key encoding is invalid.") from error
                if len(key) != 32:
                    raise AttestorTrustError("Attestor public key must be 32 bytes.")
                keys[attestor_id] = key
            revoked = snapshot["revoked_attestor_ids"]
            if len(revoked) > _MAX_ATTESTORS or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in revoked) or len(revoked) != len(set(revoked)):
                raise AttestorTrustError("Attestor revocation list is malformed.")
            if set(keys).intersection(revoked):
                raise AttestorTrustError("A revoked attestor cannot remain in the trusted key map.")

            fingerprint = hashlib.sha256(signed).hexdigest()
            checkpoint = self._checkpoint.read()
            if checkpoint is None:
                raise AttestorTrustError("Attestor trust checkpoint is uninitialized; provision it out of band.")
            if not isinstance(checkpoint, Mapping) or set(checkpoint) != {"revision", "fingerprint"}:
                raise AttestorTrustError("Attestor trust checkpoint is malformed.")
            old = checkpoint["revision"]
            old_fp = checkpoint["fingerprint"]
            if isinstance(old, bool) or not isinstance(old, int) or old < 1 or not isinstance(old_fp, str) or not _SHA256.fullmatch(old_fp):
                raise AttestorTrustError("Attestor trust checkpoint values are invalid.")
            if revision < old:
                raise AttestorTrustError("Attestor trust revision rollback detected.")
            if revision == old:
                if fingerprint != old_fp:
                    raise AttestorTrustError("Attestor trust content changed without a revision increment.")
            else:
                if self._checkpoint.compare_and_set(old, revision, fingerprint) is not True:
                    raise AttestorTrustError("Attestor trust checkpoint CAS failed or returned an ambiguous result.")
                committed = self._checkpoint.read()
                if (not isinstance(committed, Mapping) or set(committed) != {"revision", "fingerprint"}
                    or type(committed.get("revision")) is not int or committed.get("revision") != revision
                    or committed.get("fingerprint") != fingerprint):
                    raise AttestorTrustError("Attestor trust checkpoint read-after-write mismatch.")

            final_now = self._clock()
            if not isinstance(final_now, datetime) or final_now.tzinfo is None or final_now.utcoffset() is None or expires <= final_now.astimezone(timezone.utc):
                raise AttestorTrustError("Attestor trust snapshot expired during checkpoint verification.")
            return {"trusted_public_keys": keys, "revoked_attestor_ids": frozenset(revoked),
                    "revision": revision, "fingerprint": fingerprint}
        except AttestorTrustError:
            raise
        except Exception as error:
            raise AttestorTrustError("Attestor trust provider failed closed.") from error


__all__ = ["ATTESTOR_TRUST_SNAPSHOT_SCHEMA", "AttestorTrustError",
           "AuthenticatedAttestorTrustProvider", "attestor_trust_snapshot_bytes",
           "sign_attestor_trust_snapshot"]
