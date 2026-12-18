"""Per-operation operator authority and independently signed lab attestation.

This module verifies signed statements from out-of-band trust providers. It does
not itself measure isolation or establish the legal authority of an operator:
those facts must come from the configured authoritative registry/attestor.
"""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import math
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from cryptography.exceptions import InvalidSignature
from trusted_time import TrustedTimeClock

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)

from lab_authorization_contract import authorization_digest, snapshot_authorization, validate_authorization

AUTHORITY_REGISTRY_SCHEMA = "cyber-ia2-operator-registry-v1"
ENVIRONMENT_ATTESTATION_SCHEMA = "cyber-ia2-environment-attestation-v1"
_ATTESTATION_DOMAIN = b"CYBER_IA2_ENVIRONMENT_ATTESTATION_V1\x00"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_MAX_ATTESTATION_SECONDS = 3600


class LabAuthorizationTrustError(ValueError):
    """Operator authority or independent environment attestation was rejected."""


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise LabAuthorizationTrustError("Trust statement must be finite JSON data.") from error


def environment_attestation_bytes(attestation: Any) -> bytes:
    """Canonical, domain-separated bytes covered by an attestor signature."""
    required = {
        "schema", "attestation_id", "attestor_id", "environment_id",
        "authorization_digest", "challenge", "asset_ids", "isolation", "issued_at",
        "expires_at", "measurement_digest", "measurement_profile",
    }
    if not isinstance(attestation, dict) or set(attestation) != required:
        raise LabAuthorizationTrustError("Environment attestation fields are incomplete or unknown.")
    return _ATTESTATION_DOMAIN + _canonical_bytes(attestation)


def sign_environment_attestation(
    attestation: Any, *, private_key_bytes: bytes,
) -> dict[str, str]:
    """Test/operator helper: sign an attestation using an externally held raw key."""
    if not isinstance(private_key_bytes, bytes) or len(private_key_bytes) != 32:
        raise LabAuthorizationTrustError("Attestor Ed25519 private key must be 32 raw bytes.")
    try:
        key = Ed25519PrivateKey.from_private_bytes(private_key_bytes)
        signature = key.sign(environment_attestation_bytes(attestation))
    except (TypeError, ValueError) as error:
        raise LabAuthorizationTrustError("Could not sign environment attestation.") from error
    return {"algorithm": "Ed25519", "signature": base64.b64encode(signature).decode("ascii")}


class LabAuthorizationTrustVerifier:
    """Compose issuer signature, live operator registry and attestation checks.

    Providers are called on every verification, not cached. Registry and
    attestor trust snapshots must be fetched from authoritative out-of-band
    sources; provider errors or stale/malformed data deny authorization.
    """

    def __init__(
        self,
        authorization_signature_verifier: Callable[[dict[str, Any]], bool],
        operator_registry_provider: Callable[[], Mapping[str, Any]],
        environment_attestation_provider: Callable[[str, str, str], Mapping[str, Any]],
        attestor_trust_provider: Callable[[], Mapping[str, Any]],
        *,
        clock: Callable[[], datetime],
        monotonic: Callable[[], float] = time.monotonic,
        max_provider_elapsed_seconds: float = 5.0,
    ):
        if not all(callable(item) for item in (
            authorization_signature_verifier, operator_registry_provider,
            environment_attestation_provider, attestor_trust_provider,
        )):
            raise LabAuthorizationTrustError("All external trust verifiers/providers are required.")
        self._signature_verifier = authorization_signature_verifier
        self._registry_provider = operator_registry_provider
        self._attestation_provider = environment_attestation_provider
        self._attestor_trust_provider = attestor_trust_provider
        if (isinstance(max_provider_elapsed_seconds, bool)
                or not isinstance(max_provider_elapsed_seconds, (int, float))
                or not 0 < max_provider_elapsed_seconds <= 60
                or not callable(monotonic)):
            raise LabAuthorizationTrustError("Provider time budget must be between 0 and 60 seconds.")
        if not isinstance(clock, TrustedTimeClock):
            raise LabAuthorizationTrustError(
                "A TrustedTimeClock is required; arbitrary or host-local clocks are forbidden."
            )
        self._clock = clock
        self._monotonic = monotonic
        self._max_provider_elapsed_seconds = float(max_provider_elapsed_seconds)

    def __call__(self, authorization: dict[str, Any]) -> bool:
        try:
            started = self._monotonic()
            now = self._clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
                raise LabAuthorizationTrustError("Trust verifier clock must return timezone-aware time.")
            now = now.astimezone(timezone.utc)
            # Capture and validate one bounded canonical snapshot before calling
            # any external verifier. Give the signature verifier its own copy so
            # even a buggy callback cannot mutate the policy used below.
            authorization = snapshot_authorization(authorization, now=now)
            if self._signature_verifier(copy.deepcopy(authorization)) is not True:
                raise LabAuthorizationTrustError("Authorization issuer signature was not verified.")
            registry_expires = self._verify_operator_authority(authorization, now)
            attestation_expires = self._verify_environment_attestation(authorization, now)
            final_now = self._clock()
            if (not isinstance(final_now, datetime) or final_now.tzinfo is None
                    or final_now.utcoffset() is None):
                raise LabAuthorizationTrustError("Final trust clock must return timezone-aware time.")
            final_now = final_now.astimezone(timezone.utc)
            # Revalidate both independent validity windows after every provider call.
            validate_authorization(authorization, now=final_now)
            if registry_expires <= final_now:
                raise LabAuthorizationTrustError("Operator registry snapshot expired during trust verification.")
            if attestation_expires <= final_now:
                raise LabAuthorizationTrustError("Environment attestation expired during trust verification.")
            elapsed = self._monotonic() - started
            if (not isinstance(elapsed, (int, float)) or not math.isfinite(elapsed)
                    or elapsed < 0 or elapsed > self._max_provider_elapsed_seconds):
                raise LabAuthorizationTrustError("External trust providers exceeded the verification time budget.")
            return True
        except LabAuthorizationTrustError:
            raise
        except Exception as error:
            raise LabAuthorizationTrustError("External authorization trust check failed closed.") from error

    def _verify_operator_authority(
        self, authorization: dict[str, Any], now: datetime,
    ) -> datetime:
        registry = self._registry_provider()
        if not isinstance(registry, Mapping) or set(registry) != {
            "schema", "revision", "issued_at", "expires_at", "operators",
        }:
            raise LabAuthorizationTrustError("Operator registry is malformed.")
        revision = registry["revision"]
        if (registry["schema"] != AUTHORITY_REGISTRY_SCHEMA
                or isinstance(revision, bool) or not isinstance(revision, int) or revision < 1
                or not isinstance(registry["operators"], Mapping)):
            raise LabAuthorizationTrustError("Operator registry schema or revision is invalid.")

        try:
            issued = datetime.fromisoformat(registry["issued_at"].replace("Z", "+00:00"))
            expires = datetime.fromisoformat(registry["expires_at"].replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError) as error:
            raise LabAuthorizationTrustError("Operator registry timestamps are malformed.") from error
        if (issued.tzinfo is None or expires.tzinfo is None
                or issued.utcoffset() is None or expires.utcoffset() is None):
            raise LabAuthorizationTrustError("Operator registry timestamps must include a timezone.")
        issued, expires = issued.astimezone(timezone.utc), expires.astimezone(timezone.utc)
        if (expires <= issued or (expires - issued).total_seconds() > 60
                or issued > now or expires <= now):
            raise LabAuthorizationTrustError("Operator registry snapshot is expired or outside its freshness window.")

        operator_id = authorization.get("authorized_by")
        operator = registry["operators"].get(operator_id)
        required = {"active", "issuer_ids", "environment_ids", "asset_ids", "techniques"}
        if not isinstance(operator, Mapping) or set(operator) != required:
            raise LabAuthorizationTrustError("Authorizing operator is absent from trusted registry.")
        if operator["active"] is not True:
            raise LabAuthorizationTrustError("Authorizing operator is inactive or revoked.")

        for field in ("issuer_ids", "environment_ids", "asset_ids", "techniques"):
            values = operator[field]
            if (not isinstance(values, list) or not values
                    or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in values)
                    or len(values) != len(set(values))):
                raise LabAuthorizationTrustError(f"Operator registry field {field} is malformed.")

        if authorization.get("issuer_id") not in operator["issuer_ids"]:
            raise LabAuthorizationTrustError("Operator is not authorized for this issuer key.")
        if authorization.get("environment_id") not in operator["environment_ids"]:
            raise LabAuthorizationTrustError("Operator is not authorized for this environment.")
        if not set(authorization.get("assets", ())).issubset(set(operator["asset_ids"])):
            raise LabAuthorizationTrustError("Operator is not authorized for every requested asset.")
        if not set(authorization.get("techniques", ())).issubset(set(operator["techniques"])):
            raise LabAuthorizationTrustError("Operator is not authorized for every requested technique.")
        return expires

    def _verify_environment_attestation(
        self, authorization: dict[str, Any], now: datetime,
    ) -> datetime:
        digest = authorization_digest(authorization)
        challenge = secrets.token_hex(32)
        envelope = self._attestation_provider(
            authorization["environment_id"], digest, challenge,
        )
        if not isinstance(envelope, Mapping) or set(envelope) != {
            "attestation", "attestor_id", "algorithm", "signature",
        }:
            raise LabAuthorizationTrustError("Environment attestation envelope is malformed.")
        # Capture the exact signed bytes once, then validate only a detached
        # JSON snapshot reconstructed from those bytes. The provider may retain
        # and mutate its original object concurrently after returning it.
        attestation_bytes = environment_attestation_bytes(envelope["attestation"])
        try:
            attestation = json.loads(
                attestation_bytes[len(_ATTESTATION_DOMAIN):].decode("utf-8")
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise LabAuthorizationTrustError(
                "Environment attestation is not canonical UTF-8 JSON."
            ) from error

        # Snapshot envelope scalars before calling another untrusted provider.
        envelope_attestor_id = envelope["attestor_id"]
        envelope_algorithm = envelope["algorithm"]
        envelope_signature = envelope["signature"]

        trust = self._attestor_trust_provider()
        if not isinstance(trust, Mapping) or set(trust) != {
            "trusted_public_keys", "revoked_attestor_ids", "revision", "fingerprint",
        }:
            raise LabAuthorizationTrustError("Attestor trust provider returned malformed state.")
        revision = trust["revision"]
        fingerprint = trust["fingerprint"]
        if (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1
                or not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint)):
            raise LabAuthorizationTrustError("Attestor trust revision or fingerprint is malformed.")
        keys = trust["trusted_public_keys"]
        revoked = trust["revoked_attestor_ids"]
        if not isinstance(keys, Mapping) or not isinstance(revoked, (set, frozenset, list, tuple)):
            raise LabAuthorizationTrustError("Attestor trust state is malformed.")

        attestor_id = envelope_attestor_id
        if (not isinstance(attestor_id, str) or not _ID.fullmatch(attestor_id)
                or attestation.get("attestor_id") != attestor_id):
            raise LabAuthorizationTrustError("Attestor identity does not match the signed statement.")
        if attestor_id in revoked:
            raise LabAuthorizationTrustError("Environment attestor is revoked.")
        public_bytes = keys.get(attestor_id)
        if not isinstance(public_bytes, bytes) or len(public_bytes) != 32:
            raise LabAuthorizationTrustError("Environment attestor is not trusted.")
        if envelope_algorithm != "Ed25519":
            raise LabAuthorizationTrustError("Unsupported environment attestation algorithm.")
        encoded = envelope_signature
        if not isinstance(encoded, str) or len(encoded) > 128:
            raise LabAuthorizationTrustError("Environment attestation signature is malformed.")
        try:
            signature = base64.b64decode(encoded, validate=True)
            if len(signature) != 64:
                raise ValueError("signature length")
            Ed25519PublicKey.from_public_bytes(public_bytes).verify(
                signature, attestation_bytes,
            )
        except (ValueError, TypeError, binascii.Error, InvalidSignature) as error:
            raise LabAuthorizationTrustError("Environment attestation signature is invalid.") from error

        required = {
            "schema", "attestation_id", "attestor_id", "environment_id",
            "authorization_digest", "challenge", "asset_ids", "isolation", "issued_at",
            "expires_at", "measurement_digest", "measurement_profile",
        }
        if set(attestation) != required or attestation["schema"] != ENVIRONMENT_ATTESTATION_SCHEMA:
            raise LabAuthorizationTrustError("Environment attestation schema is invalid.")
        for field in ("attestation_id", "attestor_id", "environment_id", "measurement_profile"):
            if not isinstance(attestation[field], str) or not _ID.fullmatch(attestation[field]):
                raise LabAuthorizationTrustError(f"Environment attestation {field} is invalid.")
        if attestation["environment_id"] != authorization["environment_id"]:
            raise LabAuthorizationTrustError("Attestation environment does not match authorization.")
        if attestation["authorization_digest"] != digest:
            raise LabAuthorizationTrustError("Attestation is not bound to this authorization digest.")
        if (not isinstance(attestation["challenge"], str)
                or not _SHA256.fullmatch(attestation["challenge"])
                or attestation["challenge"] != challenge):
            raise LabAuthorizationTrustError("Environment attestation challenge is invalid or replayed.")
        if not isinstance(attestation["measurement_digest"], str) or not _SHA256.fullmatch(
            attestation["measurement_digest"]
        ):
            raise LabAuthorizationTrustError("Attestation measurement digest is invalid.")

        asset_ids = attestation["asset_ids"]
        if (not isinstance(asset_ids, list) or not asset_ids
                or any(not isinstance(item, str) or not _ID.fullmatch(item) for item in asset_ids)
                or len(asset_ids) != len(set(asset_ids))
                or set(asset_ids) != set(authorization["assets"])):
            raise LabAuthorizationTrustError("Attestation asset scope must exactly match authorized assets.")

        expected_isolation = {
            "isolated_environment", "synthetic_data_only", "outbound_network_disabled",
        }
        if (not isinstance(attestation["isolation"], Mapping)
                or set(attestation["isolation"]) != expected_isolation
                or any(attestation["isolation"][key] is not True for key in expected_isolation)):
            raise LabAuthorizationTrustError("Attestation does not confirm every isolation property.")

        try:
            issued = datetime.fromisoformat(attestation["issued_at"].replace("Z", "+00:00"))
            expires = datetime.fromisoformat(attestation["expires_at"].replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError) as error:
            raise LabAuthorizationTrustError("Attestation timestamps are malformed.") from error
        if (issued.tzinfo is None or expires.tzinfo is None
                or issued.utcoffset() is None or expires.utcoffset() is None):
            raise LabAuthorizationTrustError("Attestation timestamps must include a timezone.")
        issued, expires = issued.astimezone(timezone.utc), expires.astimezone(timezone.utc)
        if (expires <= issued or (expires - issued).total_seconds() > _MAX_ATTESTATION_SECONDS
                or issued > now or expires <= now):
            raise LabAuthorizationTrustError("Environment attestation is expired or outside its validity window.")
        return expires


__all__ = [
    "AUTHORITY_REGISTRY_SCHEMA", "ENVIRONMENT_ATTESTATION_SCHEMA",
    "LabAuthorizationTrustError", "LabAuthorizationTrustVerifier",
    "environment_attestation_bytes", "sign_environment_attestation",
]
