"""Ed25519 signing and trust-key verification for lab authorizations.

Private keys are supplied by the operator and are never stored by this module.
Trusted public keys and revocations are provisioned out of band.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import threading
from datetime import datetime
from typing import Any, Callable, Mapping

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey, Ed25519PublicKey,
    )
except ImportError as error:  # pragma: no cover - exercised in dependency-missing deployments
    raise RuntimeError(
        "Ed25519 authorization requires the 'cryptography' package; refusing fallback."
    ) from error

from lab_authorization_contract import (
    LabAuthorizationError, validate_authorization,
)

_SIGNATURE_DOMAIN = b"CYBER_IA2_LAB_AUTHORIZATION_V1\x00"
_KEY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_KEYRING_SCHEMA = "cyber-ia2-issuer-keyring-v1"


class AuthorizationSignatureError(LabAuthorizationError):
    """Authorization signature, trust key or revocation check failed."""


def canonical_authorization_bytes(authorization: Any) -> bytes:
    """Return domain-separated canonical JSON bytes for the entire contract."""
    if not isinstance(authorization, dict) or not isinstance(authorization.get("issued_at"), str):
        raise AuthorizationSignatureError("Authorization must include a valid issued_at timestamp.")
    try:
        issued_at = datetime.fromisoformat(authorization["issued_at"].replace("Z", "+00:00"))
        checked = validate_authorization(authorization, now=issued_at)
        payload = json.dumps(
            checked, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise AuthorizationSignatureError("Authorization is not canonical JSON data.") from error
    return _SIGNATURE_DOMAIN + payload


def generate_ed25519_keypair() -> tuple[bytes, bytes]:
    """Generate raw 32-byte private/public keys; caller must protect the private key."""
    private_key = Ed25519PrivateKey.generate()
    private_bytes = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return private_bytes, public_bytes


def sign_authorization(
    authorization: Any, *, key_id: str, private_key_bytes: bytes,
    now: datetime | None = None,
) -> dict[str, str]:
    """Sign an active, validated authorization using a raw Ed25519 private key."""
    if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
        raise AuthorizationSignatureError("key_id is invalid.")
    checked = validate_authorization(authorization, now=now)
    if checked["issuer_id"] != key_id:
        raise AuthorizationSignatureError("Signing key ID must match authorization issuer_id.")
    if not isinstance(private_key_bytes, bytes) or len(private_key_bytes) != 32:
        raise AuthorizationSignatureError("Ed25519 private key must be exactly 32 raw bytes.")
    try:
        private_key = Ed25519PrivateKey.from_private_bytes(private_key_bytes)
        signature = private_key.sign(canonical_authorization_bytes(checked))
    except (TypeError, ValueError) as error:
        raise AuthorizationSignatureError("Could not sign authorization.") from error
    return {
        "algorithm": "Ed25519",
        "key_id": key_id,
        "signature": base64.b64encode(signature).decode("ascii"),
    }


class Ed25519KeyringVerifier:
    """Verify signed authorizations against a static out-of-band public-key map."""

    def __init__(
        self, trusted_public_keys: Mapping[str, bytes],
        *, revoked_key_ids: set[str] | frozenset[str] = frozenset(),
    ):
        if not isinstance(trusted_public_keys, Mapping) or not trusted_public_keys:
            raise AuthorizationSignatureError("An out-of-band trusted public-key map is required.")
        keys: dict[str, Ed25519PublicKey] = {}
        for key_id, public_bytes in trusted_public_keys.items():
            if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
                raise AuthorizationSignatureError("Trusted key map contains an invalid key ID.")
            if not isinstance(public_bytes, bytes) or len(public_bytes) != 32:
                raise AuthorizationSignatureError("Each trusted Ed25519 public key must be 32 raw bytes.")
            try:
                keys[key_id] = Ed25519PublicKey.from_public_bytes(public_bytes)
            except (TypeError, ValueError) as error:
                raise AuthorizationSignatureError("Trusted public key is malformed.") from error
        if not isinstance(revoked_key_ids, (set, frozenset)) or any(
            not isinstance(item, str) or not _KEY_ID.fullmatch(item)
            for item in revoked_key_ids
        ):
            raise AuthorizationSignatureError("Revocation set contains an invalid key ID.")
        self._keys = keys
        self._revoked = frozenset(revoked_key_ids)

    def verifier_for(self, signature_envelope: Any):
        """Return the callable expected by authenticate_authorization for one signature."""
        if isinstance(signature_envelope, dict):
            signature_envelope = dict(signature_envelope)

        def verify(authorization: dict[str, Any]) -> bool:
            if not isinstance(signature_envelope, dict) or set(signature_envelope) != {
                "algorithm", "key_id", "signature",
            }:
                raise AuthorizationSignatureError("Signature envelope has missing or unknown fields.")
            algorithm = signature_envelope["algorithm"]
            key_id = signature_envelope["key_id"]
            encoded = signature_envelope["signature"]
            if algorithm != "Ed25519":
                raise AuthorizationSignatureError("Unsupported authorization signature algorithm.")
            if not isinstance(key_id, str) or not _KEY_ID.fullmatch(key_id):
                raise AuthorizationSignatureError("Signature key ID is malformed.")
            if key_id != authorization.get("issuer_id"):
                raise AuthorizationSignatureError("Signature key does not match authorization issuer.")
            if key_id in self._revoked:
                raise AuthorizationSignatureError("Signing key has been revoked.")
            public_key = self._keys.get(key_id)
            if public_key is None:
                raise AuthorizationSignatureError("Signature key is not in the trusted keyring.")
            if not isinstance(encoded, str) or len(encoded) > 128:
                raise AuthorizationSignatureError("Signature encoding is malformed.")
            try:
                signature_bytes = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError) as error:
                raise AuthorizationSignatureError("Signature is not valid base64.") from error
            if len(signature_bytes) != 64:
                raise AuthorizationSignatureError("Ed25519 signature must be exactly 64 bytes.")
            try:
                public_key.verify(signature_bytes, canonical_authorization_bytes(authorization))
            except InvalidSignature as error:
                raise AuthorizationSignatureError("Authorization signature verification failed.") from error
            return True
        return verify


class LiveEd25519KeyringVerifier:
    """Verify against a fresh, revisioned issuer-key snapshot on every operation.

    The provider must authenticate its response and guarantee authoritative,
    non-rollback state across process restarts. This class additionally rejects
    revision rollback and same-revision content changes within this process.
    """

    def __init__(self, trust_provider: Callable[[], Mapping[str, Any]]):
        if not callable(trust_provider):
            raise AuthorizationSignatureError("A live issuer-key trust provider is required.")
        self._trust_provider = trust_provider
        self._lock = threading.Lock()
        self._last_revision = 0
        self._last_fingerprint: str | None = None

    @property
    def trust_provider(self) -> Callable[[], Mapping[str, Any]]:
        """Expose provider identity for fail-closed authorization composition checks."""
        return self._trust_provider

    def _current_verifier(self) -> Ed25519KeyringVerifier:
        try:
            state = self._trust_provider()
        except Exception as error:
            raise AuthorizationSignatureError("Issuer-key trust provider is unavailable.") from error
        if not isinstance(state, Mapping) or set(state) != {
            "schema", "revision", "trusted_public_keys", "revoked_key_ids",
        }:
            raise AuthorizationSignatureError("Issuer-key trust snapshot is malformed.")
        revision = state["revision"]
        if (state["schema"] != _KEYRING_SCHEMA
                or isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
            raise AuthorizationSignatureError("Issuer-key trust schema or revision is invalid.")
        keys = state["trusted_public_keys"]
        revoked = state["revoked_key_ids"]
        if (not isinstance(keys, Mapping)
                or not isinstance(revoked, (set, frozenset, list, tuple))
                or any(not isinstance(item, str) for item in revoked)
                or len(revoked) != len(set(revoked))):
            raise AuthorizationSignatureError("Issuer-key trust data is malformed.")

        verifier = Ed25519KeyringVerifier(keys, revoked_key_ids=frozenset(revoked))
        fingerprint_payload = {
            "keys": {key: value.hex() for key, value in sorted(keys.items())},
            "revoked": sorted(revoked),
        }
        fingerprint = hashlib.sha256(json.dumps(
            fingerprint_payload, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        if revision < self._last_revision:
            raise AuthorizationSignatureError("Issuer-key trust revision rollback detected.")
        if revision == self._last_revision and self._last_fingerprint != fingerprint:
            raise AuthorizationSignatureError("Issuer-key trust changed without a revision increment.")
        if revision > self._last_revision:
            self._last_revision = revision
            self._last_fingerprint = fingerprint
        return verifier

    def verifier_for(self, signature_envelope: Any):
        """Return a verifier that refreshes issuer trust for every authorization."""
        if isinstance(signature_envelope, dict):
            signature_envelope = dict(signature_envelope)

        def verify(authorization: dict[str, Any]) -> bool:
            # Serialize refresh and signature verification so a concurrent call
            # cannot advance the revision while this call uses an older snapshot.
            with self._lock:
                verifier = self._current_verifier()
                return verifier.verifier_for(signature_envelope)(authorization)
        return verify


__all__ = [
    "AuthorizationSignatureError", "Ed25519KeyringVerifier",
    "LiveEd25519KeyringVerifier", "canonical_authorization_bytes",
    "generate_ed25519_keypair", "sign_authorization",
]
