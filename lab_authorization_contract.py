"""Strict, fail-closed authorization contracts for isolated lab exercises.

The contract is policy data, not proof of authorization. A separately trusted
authorization_verifier must authenticate the issuer and the complete contract.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any, Callable

AUTHORIZATION_SCHEMA = "cyber-ia2-lab-authorization-v1"
TECHNIQUES = frozenset({"fixture_review", "synthetic_validation", "read_only_inventory"})
_REQUIRED_STOP_CONDITIONS = frozenset({
    "scope_mismatch", "unexpected_effect", "budget_exhausted", "authorization_expired",
})
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_AUTHORIZATION_BYTES = 16 * 1024
_MAX_AUTHORIZATION_DEPTH = 16
_MAX_AUTHORIZATION_NODES = 2048
_MAX_STOP_CONDITIONS = 32


def _bounded_authorization_bytes(value: Any) -> bytes:
    """Bound untrusted object complexity before canonical JSON serialization."""
    stack = [(value, 0)]
    nodes = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > _MAX_AUTHORIZATION_NODES:
            raise LabAuthorizationError("Authorization exceeds the maximum structural node count.")
        if depth > _MAX_AUTHORIZATION_DEPTH:
            raise LabAuthorizationError("Authorization exceeds the maximum nesting depth.")
        if item is None or isinstance(item, (bool, int)):
            continue
        if isinstance(item, float):
            if not math.isfinite(item):
                raise LabAuthorizationError("Authorization contains a non-finite number.")
            continue
        if isinstance(item, str):
            if len(item) > 4096:
                raise LabAuthorizationError("Authorization contains an oversized string.")
            continue
        if isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
            continue
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str) or len(key) > 128:
                    raise LabAuthorizationError("Authorization object keys must be bounded strings.")
                stack.append((child, depth + 1))
            continue
        raise LabAuthorizationError("Authorization contains a non-JSON value.")
    try:
        encoded = json.dumps(
            value, sort_keys=True, ensure_ascii=False,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise LabAuthorizationError("Authorization must contain finite JSON data.") from error
    if len(encoded) > _MAX_AUTHORIZATION_BYTES:
        raise LabAuthorizationError("Authorization exceeds the 16 KiB document limit.")
    return encoded


class LabAuthorizationError(ValueError):
    """Authorization is malformed, untrusted, expired or outside policy."""


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise LabAuthorizationError(f"{field} must be non-empty text of at most 256 characters.")
    return value.strip()


def _timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise LabAuthorizationError(f"{field} must be an ISO-8601 timestamp.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise LabAuthorizationError(f"{field} must be an ISO-8601 timestamp.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise LabAuthorizationError(f"{field} must include a timezone.")
    return parsed.astimezone(timezone.utc)


def authorization_digest(authorization: dict[str, Any]) -> str:
    """Return a canonical digest; this is integrity metadata, not a signature."""
    encoded = _bounded_authorization_bytes(authorization)
    return hashlib.sha256(encoded).hexdigest()


def snapshot_authorization(
    authorization: Any, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Capture bounded canonical JSON once and validate the detached snapshot.

    This prevents callers or signature-verifier callbacks from changing the
    policy object between validation, signature verification and attestation.
    """
    encoded = _bounded_authorization_bytes(authorization)
    try:
        detached = json.loads(encoded.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LabAuthorizationError("Authorization snapshot is not canonical UTF-8 JSON.") from error
    return validate_authorization(detached, now=now)


def validate_authorization(
    authorization: Any, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Validate exact scope, time bounds, isolation claims and resource limits."""
    if not isinstance(authorization, dict):
        raise LabAuthorizationError("Authorization must be an object.")
    _bounded_authorization_bytes(authorization)
    required = {
        "schema", "schema_version", "authorization_id", "issuer_id", "authorized_by",
        "issued_at", "expires_at", "environment_id", "assets", "techniques",
        "limits", "stop_conditions", "isolation",
    }
    if set(authorization) != required:
        raise LabAuthorizationError(
            f"Authorization fields invalid; missing={sorted(required - set(authorization))}, "
            f"unknown={sorted(set(authorization) - required)}."
        )
    version = authorization["schema_version"]
    if (authorization["schema"] != AUTHORIZATION_SCHEMA
            or isinstance(version, bool) or not isinstance(version, int) or version != 1):
        raise LabAuthorizationError("Unsupported authorization schema.")
    for field in ("authorization_id", "issuer_id", "authorized_by", "environment_id"):
        value = _text(authorization[field], field)
        if not _ID.fullmatch(value):
            raise LabAuthorizationError(f"{field} has an invalid identifier.")
    issued = _timestamp(authorization["issued_at"], "issued_at")
    expires = _timestamp(authorization["expires_at"], "expires_at")
    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise LabAuthorizationError("now must be timezone-aware.")
    current = current.astimezone(timezone.utc)
    if expires <= issued or (expires - issued).total_seconds() > 86400:
        raise LabAuthorizationError("Authorization validity must be positive and no longer than 24 hours.")
    if issued > current:
        raise LabAuthorizationError("Authorization is not yet valid.")
    if expires <= current:
        raise LabAuthorizationError("Authorization has expired.")

    assets = authorization["assets"]
    if not isinstance(assets, list) or not 1 <= len(assets) <= 64:
        raise LabAuthorizationError("assets must contain 1..64 exact asset identifiers.")
    normalized_assets = [_text(item, "assets[]") for item in assets]
    if any(not _ID.fullmatch(item) for item in normalized_assets):
        raise LabAuthorizationError("assets contains an invalid identifier.")
    if len(normalized_assets) != len(set(normalized_assets)):
        raise LabAuthorizationError("assets must not contain duplicates.")

    techniques = authorization["techniques"]
    if not isinstance(techniques, list) or not techniques:
        raise LabAuthorizationError("At least one permitted technique is required.")
    if any(not isinstance(item, str) or item not in TECHNIQUES for item in techniques):
        raise LabAuthorizationError("Authorization contains an unsupported technique.")
    if len(techniques) != len(set(techniques)):
        raise LabAuthorizationError("techniques must not contain duplicates.")

    limits = authorization["limits"]
    if not isinstance(limits, dict) or set(limits) != {"max_operations", "max_result_bytes"}:
        raise LabAuthorizationError("limits must define only max_operations and max_result_bytes.")
    for key, maximum in (("max_operations", 100), ("max_result_bytes", 65536)):
        value = limits[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
            raise LabAuthorizationError(f"limits.{key} must be between 1 and {maximum}.")

    stop_conditions = authorization["stop_conditions"]
    if (not isinstance(stop_conditions, list) or len(stop_conditions) > _MAX_STOP_CONDITIONS
            or any(not isinstance(item, str) or not item.strip() for item in stop_conditions)
            or not _REQUIRED_STOP_CONDITIONS.issubset(set(stop_conditions))):
        raise LabAuthorizationError("Mandatory stop conditions are missing or malformed.")
    if len(stop_conditions) != len(set(stop_conditions)):
        raise LabAuthorizationError("stop_conditions must not contain duplicates.")

    isolation = authorization["isolation"]
    if (not isinstance(isolation, dict)
            or set(isolation) != {"isolated_environment", "synthetic_data_only", "outbound_network_disabled"}
            or any(isolation[key] is not True for key in isolation)):
        raise LabAuthorizationError("Lab must attest isolation, synthetic data and disabled outbound network.")
    return copy.deepcopy(authorization)


def authenticate_authorization(
    authorization: Any, authorization_verifier: Callable[[dict[str, Any]], bool],
    *, now: datetime | None = None,
) -> dict[str, Any]:
    """Validate policy and require an external trust anchor to authenticate it."""
    checked = validate_authorization(authorization, now=now)
    if not callable(authorization_verifier):
        raise LabAuthorizationError("A trusted authorization_verifier is required.")
    try:
        authenticated = authorization_verifier(copy.deepcopy(checked))
    except Exception as error:
        raise LabAuthorizationError("Authorization authentication failed closed.") from error
    if authenticated is not True:
        raise LabAuthorizationError("Authorization issuer/signature was not authenticated.")
    return checked


__all__ = [
    "AUTHORIZATION_SCHEMA", "TECHNIQUES", "LabAuthorizationError",
    "authorization_digest", "snapshot_authorization", "validate_authorization", "authenticate_authorization",
]
