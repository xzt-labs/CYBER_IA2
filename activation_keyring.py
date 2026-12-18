"""Threshold-signed, versioned activation-keyring snapshots.

Three independently administered authority keys are pinned by deployment.
Two signatures are required to publish or revoke Skill-promotion keys.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from trusted_time import TrustedTimeClock

SCHEMA = "cyber-ia2-activation-keyring-v1"
DOMAIN = b"CYBER_IA2_ACTIVATION_KEYRING_V1\x00"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_MAX_BYTES = 65536
_MAX_KEYS = 128
_MAX_TTL_SECONDS = 300
_QUORUM = 2


class ActivationKeyringError(ValueError):
    """Activation trust bundle is malformed, stale, revoked or rolled back."""


def _canonical(value: Any) -> bytes:
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise ActivationKeyringError("Keyring snapshot must be finite canonical JSON.") from error
    if len(raw) > _MAX_BYTES:
        raise ActivationKeyringError("Keyring snapshot exceeds 64 KiB.")
    return raw


def activation_keyring_snapshot_bytes(snapshot: Mapping[str, Any]) -> bytes:
    required = {"schema", "revision", "issued_at", "expires_at", "keys", "revoked_key_ids"}
    if not isinstance(snapshot, Mapping) or set(snapshot) != required:
        raise ActivationKeyringError("Keyring snapshot fields are malformed.")
    return DOMAIN + _canonical(dict(snapshot))


def _parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ActivationKeyringError("Keyring timestamp is malformed.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ActivationKeyringError("Keyring timestamp is malformed.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ActivationKeyringError("Keyring timestamp must include timezone.")
    return parsed.astimezone(timezone.utc)


class AuthenticatedActivationKeyringProvider:
    """Verify 2-of-3 authority signatures and a durable monotonic checkpoint."""

    def __init__(self, provider, *, authority_public_keys, checkpoint_store, revocation_store, clock):
        if not callable(provider):
            raise ActivationKeyringError("Snapshot provider must be callable.")
        if (not isinstance(authority_public_keys, Mapping) or len(authority_public_keys) != 3
                or any(not isinstance(k, str) or not _ID.fullmatch(k) for k in authority_public_keys)):
            raise ActivationKeyringError("Exactly three named authority public keys are required.")
        if any(not isinstance(v, bytes) or len(v) != 32 for v in authority_public_keys.values()):
            raise ActivationKeyringError("Every authority key must be 32 raw Ed25519 bytes.")
        if len(set(authority_public_keys.values())) != 3:
            raise ActivationKeyringError("Authority public keys must be cryptographically distinct.")
        if not isinstance(clock, TrustedTimeClock):
            raise ActivationKeyringError("A TrustedTimeClock is required.")
        if not callable(getattr(checkpoint_store, "read", None)) or not callable(
            getattr(checkpoint_store, "compare_and_set", None)
        ):
            raise ActivationKeyringError("A durable monotonic checkpoint store is required.")
        if not callable(getattr(revocation_store, "read", None)) or not callable(
            getattr(revocation_store, "compare_and_set", None)
        ) or revocation_store is checkpoint_store:
            raise ActivationKeyringError("A separate durable revocation tombstone store is required.")
        self._provider = provider
        self._authorities = {
            key_id: Ed25519PublicKey.from_public_bytes(raw)
            for key_id, raw in authority_public_keys.items()
        }
        self._checkpoint = checkpoint_store
        self._revocations = revocation_store
        self._clock = clock

    def __call__(self) -> dict[str, Any]:
        try:
            envelope = self._provider()
            if not isinstance(envelope, Mapping) or set(envelope) != {"snapshot", "signatures"}:
                raise ActivationKeyringError("Keyring envelope is malformed.")
            snapshot_source = envelope["snapshot"]
            signed = activation_keyring_snapshot_bytes(snapshot_source)
            # Parse the exact canonical bytes that were signed. Never validate or
            # return fields through the provider's mutable object reference.
            snapshot = json.loads(signed[len(DOMAIN):].decode("utf-8"))
            signatures = envelope["signatures"]
            if not isinstance(signatures, list) or len(signatures) < _QUORUM or len(signatures) > 3:
                raise ActivationKeyringError("At least two authority signatures are required.")
            valid_signers = set()
            for item in signatures:
                if not isinstance(item, Mapping) or set(item) != {"authority_id", "signature"}:
                    raise ActivationKeyringError("Authority signature entry is malformed.")
                authority_id, encoded = item["authority_id"], item["signature"]
                if (not isinstance(authority_id, str) or authority_id not in self._authorities
                        or authority_id in valid_signers or not isinstance(encoded, str) or len(encoded) > 128):
                    raise ActivationKeyringError("Unknown, duplicate or malformed authority signature.")
                try:
                    signature = base64.b64decode(encoded, validate=True)
                    if len(signature) != 64:
                        raise ValueError("signature length")
                    self._authorities[authority_id].verify(signature, signed)
                except (ValueError, TypeError, binascii.Error, InvalidSignature) as error:
                    raise ActivationKeyringError("Authority signature is invalid.") from error
                valid_signers.add(authority_id)
            if len(valid_signers) < _QUORUM:
                raise ActivationKeyringError("Authority signature quorum not met.")

            if snapshot["schema"] != SCHEMA:
                raise ActivationKeyringError("Unsupported activation keyring schema.")
            revision = snapshot["revision"]
            if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
                raise ActivationKeyringError("Keyring revision is invalid.")
            issued, expires = _parse_time(snapshot["issued_at"]), _parse_time(snapshot["expires_at"])
            now = self._clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
                raise ActivationKeyringError("Trusted clock returned an invalid timestamp.")
            now = now.astimezone(timezone.utc)
            if (expires <= issued or (expires - issued).total_seconds() > _MAX_TTL_SECONDS
                    or issued > now or expires <= now):
                raise ActivationKeyringError("Keyring snapshot is expired or outside its freshness window.")

            keys = snapshot["keys"]
            revoked = snapshot["revoked_key_ids"]
            if not isinstance(keys, Mapping) or len(keys) > _MAX_KEYS or not isinstance(revoked, list):
                raise ActivationKeyringError("Keyring entries are malformed.")
            parsed_keys = {}
            for key_id, encoded in keys.items():
                if not isinstance(key_id, str) or not _ID.fullmatch(key_id) or not isinstance(encoded, str) or len(encoded) > 64:
                    raise ActivationKeyringError("Promotion key entry is malformed.")
                try:
                    raw = base64.b64decode(encoded, validate=True)
                except (ValueError, binascii.Error) as error:
                    raise ActivationKeyringError("Promotion key encoding is invalid.") from error
                if len(raw) != 32:
                    raise ActivationKeyringError("Promotion key must be 32 raw bytes.")
                parsed_keys[key_id] = raw
            if (len(revoked) != len(set(revoked))
                    or any(not isinstance(key_id, str) or not _ID.fullmatch(key_id) for key_id in revoked)
                    or set(parsed_keys) & set(revoked)):
                raise ActivationKeyringError("Revocation list is malformed or trusts a revoked key.")

            revocation_state = self._revocations.read()
            if (not isinstance(revocation_state, Mapping)
                    or set(revocation_state) != {"revision", "revoked_key_ids", "fingerprint"}):
                raise ActivationKeyringError("Revocation tombstone checkpoint is absent or malformed.")
            old_rev, old_revoked, old_rev_fp = (
                revocation_state["revision"], revocation_state["revoked_key_ids"],
                revocation_state["fingerprint"],
            )
            if (isinstance(old_rev, bool) or not isinstance(old_rev, int) or old_rev < 1
                    or not isinstance(old_revoked, list)
                    or len(old_revoked) != len(set(old_revoked))
                    or any(not isinstance(x, str) or not _ID.fullmatch(x) for x in old_revoked)
                    or not isinstance(old_rev_fp, str) or not _SHA.fullmatch(old_rev_fp)
                    or old_rev_fp != hashlib.sha256(_canonical(sorted(old_revoked))).hexdigest()):
                raise ActivationKeyringError("Revocation tombstone checkpoint values are malformed.")
            if revision < old_rev or not set(old_revoked).issubset(set(revoked)):
                raise ActivationKeyringError("Revocation history rollback or omission detected.")
            revocation_fingerprint = hashlib.sha256(_canonical(sorted(revoked))).hexdigest()
            if revision == old_rev:
                if set(revoked) != set(old_revoked) or revocation_fingerprint != old_rev_fp:
                    raise ActivationKeyringError("Revocations changed without a revision increment.")
            else:
                if self._revocations.compare_and_set(
                    old_rev, revision, sorted(revoked), revocation_fingerprint
                ) is not True:
                    raise ActivationKeyringError("Revocation tombstone CAS failed or was ambiguous.")
                revocation_done = self._revocations.read()
                if (not isinstance(revocation_done, Mapping)
                        or set(revocation_done) != {"revision", "revoked_key_ids", "fingerprint"}
                        or type(revocation_done.get("revision")) is not int
                        or revocation_done.get("revision") != revision
                        or revocation_done.get("revoked_key_ids") != sorted(revoked)
                        or revocation_done.get("fingerprint") != revocation_fingerprint):
                    raise ActivationKeyringError("Revocation tombstone read-after-write mismatch.")
            fingerprint = hashlib.sha256(signed).hexdigest()
            checkpoint = self._checkpoint.read()
            if not isinstance(checkpoint, Mapping) or set(checkpoint) != {"revision", "fingerprint"}:
                raise ActivationKeyringError("Keyring checkpoint is absent or malformed.")
            old_revision, old_fingerprint = checkpoint["revision"], checkpoint["fingerprint"]
            if (isinstance(old_revision, bool) or not isinstance(old_revision, int) or old_revision < 1
                    or not isinstance(old_fingerprint, str) or not _SHA.fullmatch(old_fingerprint)):
                raise ActivationKeyringError("Keyring checkpoint values are malformed.")
            if revision < old_revision:
                raise ActivationKeyringError("Keyring rollback detected.")
            if revision == old_revision:
                if fingerprint != old_fingerprint:
                    raise ActivationKeyringError("Keyring changed without revision increment.")
            else:
                if self._checkpoint.compare_and_set(old_revision, revision, fingerprint) is not True:
                    raise ActivationKeyringError("Keyring checkpoint CAS failed or was ambiguous.")
                committed = self._checkpoint.read()
                if (not isinstance(committed, Mapping) or set(committed) != {"revision", "fingerprint"}
                        or type(committed.get("revision")) is not int
                        or committed.get("revision") != revision
                        or committed.get("fingerprint") != fingerprint):
                    raise ActivationKeyringError("Keyring checkpoint read-after-write mismatch.")
            end = self._clock()
            if (not isinstance(end, datetime) or end.tzinfo is None or end.utcoffset() is None
                    or expires <= end.astimezone(timezone.utc)):
                raise ActivationKeyringError("Keyring expired during checkpoint I/O.")
            return {
                "schema": SCHEMA,
                "revision": revision,
                "fingerprint": fingerprint,
                "trusted_public_keys": parsed_keys,
                "revoked_key_ids": frozenset(revoked),
            }
        except ActivationKeyringError:
            raise
        except Exception as error:
            raise ActivationKeyringError("Activation keyring provider failed closed.") from error


__all__ = [
    "SCHEMA", "ActivationKeyringError", "AuthenticatedActivationKeyringProvider",
    "activation_keyring_snapshot_bytes",
]
