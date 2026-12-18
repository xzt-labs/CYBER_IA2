"""Read-only, in-memory adapter for explicitly authorized synthetic lab fixtures.

This adapter has no network, shell, filesystem, scanner or exploit capability.
Every successful operation consumes a durable, atomic ledger budget entry.
"""
from __future__ import annotations

import copy
import json
import math
from datetime import datetime
from typing import Any, Callable

from lab_authorization_contract import (
    LabAuthorizationError, authenticate_authorization, authorization_digest,
)
from lab_authorization_ledger import (
    AuthorizationConsumptionError, AuthorizationConsumptionLedger,
)


class LabAdapterError(RuntimeError):
    """A lab operation is outside the adapter's fixed safe interface."""


MAX_ARGUMENT_BYTES = 65536


_OPERATION_POLICY = {
    "fixture.read": ("fixture_review", {"record_id"}),
    "fixture.compare": ("synthetic_validation", {"record_id", "expected"}),
    "fixture.inventory": ("read_only_inventory", set()),
}


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise LabAdapterError("Value must be finite JSON data.") from error

def _bounded_canonical(value: Any) -> str:
    """Serialize finite JSON input while stopping once its size exceeds policy."""
    pending = [(value, 0)]
    estimated_characters = 0
    while pending:
        item, depth = pending.pop()
        if depth > 64:
            raise LabAdapterError("Operation arguments exceed the maximum JSON nesting depth.")
        if isinstance(item, str):
            estimated_characters += len(item)
        elif isinstance(item, dict):
            estimated_characters += 2 + (2 * len(item))
            if estimated_characters > MAX_ARGUMENT_BYTES:
                raise LabAdapterError(
                    f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
                )
            for key, child in item.items():
                if not isinstance(key, str):
                    raise LabAdapterError("Operation argument object keys must be strings.")
                estimated_characters += len(key)
                pending.append((child, depth + 1))
        elif isinstance(item, (list, tuple)):
            estimated_characters += 2 + len(item)
            if estimated_characters > MAX_ARGUMENT_BYTES:
                raise LabAdapterError(
                    f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
                )
            pending.extend((child, depth + 1) for child in item)
        elif item is None:
            estimated_characters += 4
        elif isinstance(item, bool):
            estimated_characters += 5
        elif isinstance(item, int):
            if item.bit_length() > MAX_ARGUMENT_BYTES * 4:
                raise LabAdapterError(
                    f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
                )
            estimated_characters += int(item.bit_length() * 0.30103) + 1
            if item < 0:
                estimated_characters += 1
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise LabAdapterError("Operation arguments must be finite JSON data.")
            estimated_characters += len(repr(item))
        else:
            raise LabAdapterError("Operation arguments must be finite JSON data.")
        if estimated_characters > MAX_ARGUMENT_BYTES:
            raise LabAdapterError(
                f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
            )

    encoder = json.JSONEncoder(
        ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    )
    character_count = 0
    try:
        for chunk in encoder.iterencode(value):
            character_count += len(chunk)
            if character_count > MAX_ARGUMENT_BYTES:
                raise LabAdapterError(
                    f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
                )
    except (TypeError, ValueError, RecursionError) as error:
        raise LabAdapterError("Operation arguments must be finite JSON data.") from error
    encoded = _canonical(value)
    if len(encoded.encode("utf-8")) > MAX_ARGUMENT_BYTES:
        raise LabAdapterError(
            f"Operation arguments exceed the {MAX_ARGUMENT_BYTES}-byte safety limit."
        )
    return encoded


class SyntheticFixtureAdapter:
    """Test-only fixture adapter accepting an injected verifier.

    fixtures is an operator-supplied mapping:
      {asset_id: {record_id: JSON-compatible record}}
    The adapter never interprets asset IDs as hosts, URLs or paths.
    """

    def __init__(
        self, fixtures: dict[str, dict[str, Any]],
        authorization_verifier: Callable[[dict[str, Any]], bool],
        consumption_ledger: AuthorizationConsumptionLedger,
    ):
        if not isinstance(fixtures, dict) or not fixtures:
            raise LabAdapterError("At least one in-memory fixture asset is required.")
        try:
            encoded = json.dumps(fixtures, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as error:
            raise LabAdapterError("Fixtures must be finite JSON data.") from error
        if len(encoded) > 1_000_000:
            raise LabAdapterError("Fixture store exceeds the 1 MB safety limit.")
        normalized = {}
        for asset_id, records in fixtures.items():
            if (not isinstance(asset_id, str) or not asset_id.strip()
                    or not isinstance(records, dict) or not records):
                raise LabAdapterError("Each fixture asset needs an ID and non-empty record mapping.")
            if any(not isinstance(key, str) or not key.strip() for key in records):
                raise LabAdapterError("Fixture record IDs must be non-empty text.")
            normalized[asset_id] = copy.deepcopy(records)
        if not callable(authorization_verifier):
            raise LabAdapterError("A trusted authorization verifier is required.")
        if not isinstance(consumption_ledger, AuthorizationConsumptionLedger):
            raise LabAdapterError("A durable authorization consumption ledger is required.")
        self._fixtures = normalized
        self._authorization_verifier = authorization_verifier
        self._consumption_ledger = consumption_ledger

    def execute(
        self, authorization: dict[str, Any], *, asset_id: str, operation: str,
        arguments: dict[str, Any], operation_id: str, now: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute one bounded read-only fixture operation or fail closed."""
        try:
            checked = authenticate_authorization(
                authorization, self._authorization_verifier, now=now,
            )
        except LabAuthorizationError as error:
            raise LabAdapterError(str(error)) from error

        if not isinstance(asset_id, str) or asset_id not in checked["assets"]:
            raise LabAdapterError("Asset is not explicitly included in the authorization.")
        if asset_id not in self._fixtures:
            raise LabAdapterError("Authorized asset has no preloaded synthetic fixture.")
        if not isinstance(operation, str) or operation not in _OPERATION_POLICY:
            raise LabAdapterError("Operation is not part of the fixed read-only adapter.")
        technique, required_arguments = _OPERATION_POLICY[operation]
        if technique not in checked["techniques"]:
            raise LabAdapterError("Technique is not explicitly authorized.")
        if not isinstance(arguments, dict) or set(arguments) != required_arguments:
            raise LabAdapterError("Operation arguments do not match the exact operation contract.")
        _bounded_canonical(arguments)

        records = self._fixtures[asset_id]
        if operation == "fixture.inventory":
            result = {"asset_id": asset_id, "record_ids": sorted(records)}
        else:
            record_id = arguments["record_id"]
            if not isinstance(record_id, str) or record_id not in records:
                raise LabAdapterError("Fixture record is not present in the authorized asset.")
            record = copy.deepcopy(records[record_id])
            if operation == "fixture.read":
                result = {"asset_id": asset_id, "record_id": record_id, "record": record}
            else:
                expected = arguments["expected"]
                _canonical(expected)
                result = {
                    "asset_id": asset_id, "record_id": record_id,
                    "matches": _canonical(record) == _canonical(expected),
                }

        result_size = len(_canonical(result).encode("utf-8"))
        if result_size > checked["limits"]["max_result_bytes"]:
            raise LabAdapterError("Adapter result exceeds the authorized result-size limit.")

        try:
            self._consumption_ledger.consume_authorization_operation(
                authorization_id=checked["authorization_id"],
                authorization_digest=authorization_digest(checked),
                max_operations=checked["limits"]["max_operations"],
                operation_id=operation_id,
                asset_id=asset_id,
                operation=operation,
            )
        except AuthorizationConsumptionError as error:
            raise LabAdapterError(str(error)) from error
        except Exception as error:
            raise LabAdapterError(
                "Durable authorization ledger unavailable; operation denied."
            ) from error
        return result


class SyntheticLabAdapter(SyntheticFixtureAdapter):
    """Protected adapter requiring the sealed trusted-time composition result."""

    def __init__(self, fixtures, authorization_verifier, consumption_ledger):
        from lab_authorization_trust import LabAuthorizationTrustVerifier

        if (type(authorization_verifier) is not LabAuthorizationTrustVerifier
                or getattr(authorization_verifier, "_trusted_composition_seal", None)
                is not _TRUSTED_COMPOSITION_SEAL):
            raise LabAdapterError(
                "SyntheticLabAdapter requires the verifier returned by the trusted-time composition root."
            )
        super().__init__(fixtures, authorization_verifier, consumption_ledger)


_TRUSTED_COMPOSITION_SEAL = object()


__all__ = ["LabAdapterError", "SyntheticLabAdapter", "SyntheticFixtureAdapter"]
