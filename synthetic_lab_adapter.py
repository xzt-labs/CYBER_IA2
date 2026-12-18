"""Read-only, in-memory adapter for explicitly authorized synthetic lab fixtures.

This adapter has no network, shell, filesystem, scanner or exploit capability.
It accepts only preloaded fixture identifiers and a trusted authorization verifier.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Any, Callable

from lab_authorization_contract import (
    LabAuthorizationError, authenticate_authorization, authorization_digest,
)


class LabAdapterError(RuntimeError):
    """A lab operation is outside the adapter's fixed safe interface."""


_OPERATION_POLICY = {
    "fixture.read": ("fixture_review", {"record_id"}),
    "fixture.compare": ("synthetic_validation", {"record_id", "expected"}),
    "fixture.inventory": ("read_only_inventory", set()),
}


class SyntheticLabAdapter:
    """Serve immutable in-memory fixture records under a verified authorization.

    fixtures is an operator-supplied mapping:
      {asset_id: {record_id: JSON-compatible record}}
    The adapter never interprets asset IDs as hosts, URLs or paths.
    """

    def __init__(
        self, fixtures: dict[str, dict[str, Any]],
        authorization_verifier: Callable[[dict[str, Any]], bool],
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
        self._fixtures = normalized
        self._authorization_verifier = authorization_verifier
        self._usage: dict[str, int] = {}

    def execute(
        self, authorization: dict[str, Any], *, asset_id: str, operation: str,
        arguments: dict[str, Any], now: datetime | None = None,
    ) -> dict[str, Any]:
        """Execute one bounded read-only fixture operation or raise a fail-closed error."""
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
        if operation not in _OPERATION_POLICY:
            raise LabAdapterError("Operation is not part of the fixed read-only adapter.")
        technique, required_arguments = _OPERATION_POLICY[operation]
        if technique not in checked["techniques"]:
            raise LabAdapterError("Technique is not explicitly authorized.")
        if not isinstance(arguments, dict) or set(arguments) != required_arguments:
            raise LabAdapterError("Operation arguments do not match the exact operation contract.")

        digest = authorization_digest(checked)
        used = self._usage.get(digest, 0)
        if used >= checked["limits"]["max_operations"]:
            raise LabAdapterError("Authorization operation budget exhausted.")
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
                try:
                    json.dumps(expected, ensure_ascii=False, allow_nan=False)
                except (TypeError, ValueError) as error:
                    raise LabAdapterError("Expected value must be finite JSON data.") from error
                result = {
                    "asset_id": asset_id, "record_id": record_id,
                    "matches": record == expected,
                }

        try:
            result_size = len(json.dumps(
                result, ensure_ascii=False, allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8"))
        except (TypeError, ValueError) as error:
            raise LabAdapterError("Adapter result is not finite JSON data.") from error
        if result_size > checked["limits"]["max_result_bytes"]:
            raise LabAdapterError("Adapter result exceeds the authorized result-size limit.")
        self._usage[digest] = used + 1
        return result


__all__ = ["LabAdapterError", "SyntheticLabAdapter"]
