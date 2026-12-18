"""Nonce-bound signed time samples with external anti-rollback sequencing.

This is a provider-neutral verifier contract, not an NTP implementation. The
configured Ed25519 public key identifies the time authority. The provider must
return a fresh signed sample for every unpredictable challenge. A separate
durable sequence store prevents replay/rollback across process restarts.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)

from trust_infrastructure_contracts import TrustedTimeSampleProvider, TrustedTimeSequenceStore

TRUSTED_TIME_SAMPLE_SCHEMA = "cyber-ia2-trusted-time-sample-v1"
_TIME_DOMAIN = b"CYBER_IA2_TRUSTED_TIME_SAMPLE_V1\x00"
_GENESIS_DOMAIN = b"CYBER_IA2_TRUSTED_TIME_GENESIS_V1\x00"
TRUSTED_TIME_GENESIS_FINGERPRINT = hashlib.sha256(_GENESIS_DOMAIN).hexdigest()
_MAX_SAMPLE_VALIDITY_MS = 10_000
_MAX_UNCERTAINTY_MS = 5_000
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class TrustedTimeError(ValueError):
    """A trusted time sample or its anti-rollback checkpoint was rejected."""


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise TrustedTimeError("Trusted time sample must be finite JSON data.") from error


def trusted_time_sample_bytes(sample: Any) -> bytes:
    required = {
        "schema", "source_id", "sequence", "challenge", "utc_time",
        "uncertainty_ms", "valid_for_ms",
    }
    if type(sample) is not dict or set(sample) != required:
        raise TrustedTimeError("Trusted time sample fields are incomplete or unknown.")
    return _TIME_DOMAIN + _canonical_bytes(sample)


def sign_trusted_time_sample(sample: Any, *, private_key_bytes: bytes) -> dict[str, str]:
    """Test/authority helper; production signing keys stay outside this process."""
    if not isinstance(private_key_bytes, bytes) or len(private_key_bytes) != 32:
        raise TrustedTimeError("Trusted time signing key must be 32 raw Ed25519 bytes.")
    try:
        signature = Ed25519PrivateKey.from_private_bytes(private_key_bytes).sign(
            trusted_time_sample_bytes(sample)
        )
    except (TypeError, ValueError) as error:
        raise TrustedTimeError("Could not sign trusted time sample.") from error
    return {"algorithm": "Ed25519", "signature": base64.b64encode(signature).decode("ascii")}


def _parse_utc(value: Any) -> datetime:
    if not isinstance(value, str):
        raise TrustedTimeError("Trusted time UTC value is malformed.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise TrustedTimeError("Trusted time UTC value is malformed.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TrustedTimeError("Trusted time UTC value must include a timezone.")
    return parsed.astimezone(timezone.utc)


class TrustedTimeVerifier:
    """Fetch and verify one fresh signed UTC sample per call.

    sequence_store genesis MUST be provisioned out of band. Its record is
    {"sequence": 0, "utc_time": None, "fingerprint": GENESIS_FINGERPRINT}.
    Only literal True confirms CAS. The returned datetime is a conservative
    upper bound: signed UTC + declared uncertainty + local monotonic fetch time.
    It is not a measurement of hardware clock accuracy; trust rests on the
    independently pinned time-authority key and its operational controls.
    """

    def __init__(
        self,
        sample_provider: TrustedTimeSampleProvider,
        *,
        trusted_source_id: str,
        trusted_public_key: bytes,
        sequence_store: TrustedTimeSequenceStore,
        monotonic: Callable[[], float] = time.monotonic,
        max_provider_elapsed_seconds: float = 2.0,
        max_uncertainty_ms: int = 1_000,
    ):
        if not callable(sample_provider):
            raise TrustedTimeError("A trusted time sample provider is required.")
        if not isinstance(trusted_source_id, str) or not trusted_source_id or len(trusted_source_id) > 128:
            raise TrustedTimeError("Trusted time source ID is invalid.")
        if not isinstance(trusted_public_key, bytes) or len(trusted_public_key) != 32:
            raise TrustedTimeError("Trusted time Ed25519 public key must be 32 bytes.")
        if not callable(getattr(sequence_store, "read", None)) or not callable(
            getattr(sequence_store, "compare_and_set", None)
        ):
            raise TrustedTimeError("A durable trusted-time sequence store is required.")
        if (isinstance(max_provider_elapsed_seconds, bool)
                or not isinstance(max_provider_elapsed_seconds, (int, float))
                or not math.isfinite(max_provider_elapsed_seconds)
                or not 0 < max_provider_elapsed_seconds <= 10):
            raise TrustedTimeError("Trusted time provider budget must be between 0 and 10 seconds.")
        if (isinstance(max_uncertainty_ms, bool) or not isinstance(max_uncertainty_ms, int)
                or not 0 <= max_uncertainty_ms <= _MAX_UNCERTAINTY_MS):
            raise TrustedTimeError("Trusted time uncertainty limit is invalid.")
        if not callable(monotonic):
            raise TrustedTimeError("A monotonic elapsed-time source is required.")
        self._provider = sample_provider
        self._source_id = trusted_source_id
        self._public_key = Ed25519PublicKey.from_public_bytes(trusted_public_key)
        self._store = sequence_store
        self._monotonic = monotonic
        self._max_elapsed = float(max_provider_elapsed_seconds)
        self._max_uncertainty = max_uncertainty_ms

    def now(self) -> datetime:
        try:
            started = self._monotonic()
            if not isinstance(started, (int, float)) or not math.isfinite(started):
                raise TrustedTimeError("Monotonic clock returned an invalid value.")
            challenge = secrets.token_hex(32)
            envelope = self._provider(challenge)
            elapsed_end = self._monotonic()
            if not isinstance(elapsed_end, (int, float)) or not math.isfinite(elapsed_end):
                raise TrustedTimeError("Monotonic clock returned an invalid value.")
            elapsed = elapsed_end - started
            if elapsed < 0 or elapsed > self._max_elapsed:
                raise TrustedTimeError("Trusted time provider exceeded its elapsed-time budget.")
            if not isinstance(envelope, Mapping) or set(envelope) != {
                "sample", "source_id", "algorithm", "signature",
            }:
                raise TrustedTimeError("Trusted time signature envelope is malformed.")
            if envelope["source_id"] != self._source_id or envelope["algorithm"] != "Ed25519":
                raise TrustedTimeError("Trusted time source identity or algorithm is not trusted.")
            sample = envelope["sample"]
            signed = trusted_time_sample_bytes(sample)
            sample = json.loads(signed[len(_TIME_DOMAIN):].decode("utf-8"))
            encoded = envelope["signature"]
            if not isinstance(encoded, str) or len(encoded) > 128:
                raise TrustedTimeError("Trusted time signature encoding is malformed.")
            try:
                signature = base64.b64decode(encoded, validate=True)
                if len(signature) != 64:
                    raise ValueError("signature length")
                self._public_key.verify(signature, signed)
            except (ValueError, TypeError, binascii.Error, InvalidSignature) as error:
                raise TrustedTimeError("Trusted time sample signature is invalid.") from error

            if (sample["schema"] != TRUSTED_TIME_SAMPLE_SCHEMA
                    or sample["source_id"] != self._source_id
                    or sample["challenge"] != challenge):
                raise TrustedTimeError("Trusted time sample schema, source or challenge is invalid.")
            sequence = sample["sequence"]
            uncertainty = sample["uncertainty_ms"]
            valid_for = sample["valid_for_ms"]
            if (isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1
                    or isinstance(uncertainty, bool) or not isinstance(uncertainty, int)
                    or not 0 <= uncertainty <= self._max_uncertainty
                    or isinstance(valid_for, bool) or not isinstance(valid_for, int)
                    or not 1 <= valid_for <= _MAX_SAMPLE_VALIDITY_MS):
                raise TrustedTimeError("Trusted time sequence, uncertainty or validity is invalid.")
            if elapsed * 1000 > valid_for:
                raise TrustedTimeError("Trusted time sample expired during retrieval.")
            utc_time = _parse_utc(sample["utc_time"])

            previous = self._store.read()
            if not isinstance(previous, Mapping) or set(previous) != {
                "sequence", "utc_time", "fingerprint",
            }:
                raise TrustedTimeError("Trusted time sequence checkpoint is absent or malformed.")
            previous_sequence = previous["sequence"]
            previous_fingerprint = previous["fingerprint"]
            previous_time_raw = previous["utc_time"]
            if (isinstance(previous_sequence, bool) or not isinstance(previous_sequence, int)
                    or previous_sequence < 0 or not isinstance(previous_fingerprint, str)
                    or not _SHA256.fullmatch(previous_fingerprint)):
                raise TrustedTimeError("Trusted time sequence checkpoint values are invalid.")
            if previous_sequence == 0:
                if previous_time_raw is not None or previous_fingerprint != TRUSTED_TIME_GENESIS_FINGERPRINT:
                    raise TrustedTimeError("Trusted time genesis checkpoint is invalid.")
                previous_time = None
            else:
                if not isinstance(previous_time_raw, str):
                    raise TrustedTimeError("Trusted time checkpoint UTC value is malformed.")
                previous_time = _parse_utc(previous_time_raw)
            if sequence <= previous_sequence:
                raise TrustedTimeError("Trusted time sequence rollback or replay detected.")
            if previous_time is not None and utc_time < previous_time:
                raise TrustedTimeError("Trusted time UTC rollback detected.")

            fingerprint = hashlib.sha256(signed).hexdigest()
            canonical_time = utc_time.isoformat().replace("+00:00", "Z")
            if self._store.compare_and_set(
                previous_sequence, sequence, canonical_time, fingerprint,
            ) is not True:
                raise TrustedTimeError("Trusted time sequence CAS failed or was ambiguous.")
            committed = self._store.read()
            if (not isinstance(committed, Mapping)
                    or set(committed) != {"sequence", "utc_time", "fingerprint"}
                    or isinstance(committed.get("sequence"), bool)
                    or not isinstance(committed.get("sequence"), int)
                    or committed.get("sequence") != sequence
                    or committed.get("utc_time") != canonical_time
                    or not isinstance(committed.get("fingerprint"), str)
                    or committed.get("fingerprint") != fingerprint):
                raise TrustedTimeError("Trusted time sequence checkpoint read-after-write mismatch.")

            completed = self._monotonic()
            if not isinstance(completed, (int, float)) or not math.isfinite(completed):
                raise TrustedTimeError("Monotonic clock returned an invalid value.")
            total_elapsed = completed - started
            if (total_elapsed < 0 or total_elapsed > self._max_elapsed
                    or total_elapsed * 1000 > valid_for):
                raise TrustedTimeError("Trusted time sample expired during checkpoint verification.")
            # utc_time is defined as the authority's conservative upper bound;
            # uncertainty_ms is a checked bound already incorporated by the authority.
            conservative_now = utc_time + timedelta(milliseconds=total_elapsed * 1000)
            return conservative_now
        except TrustedTimeError:
            raise
        except Exception as error:
            raise TrustedTimeError("Trusted time authority or sequence store failed closed.") from error


class TrustedTimeClock:
    """Callable adapter that obtains and validates a fresh trusted-time sample."""

    def __init__(self, verifier: TrustedTimeVerifier):
        now = getattr(verifier, "now", None)
        if not callable(now):
            raise TrustedTimeError(
                "A TrustedTimeVerifier with a callable now() method is required."
            )
        self._now = now

    def __call__(self) -> datetime:
        value = self._now()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise TrustedTimeError(
                "Trusted time verifier returned a non-aware datetime."
            )
        return value.astimezone(timezone.utc)


__all__ = [
    "TRUSTED_TIME_SAMPLE_SCHEMA",
    "TRUSTED_TIME_GENESIS_FINGERPRINT",
    "TrustedTimeClock",
    "TrustedTimeError",
    "TrustedTimeVerifier",
    "sign_trusted_time_sample",
    "trusted_time_sample_bytes",
]
