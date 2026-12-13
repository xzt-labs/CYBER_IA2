"""Deterministic, model-free comparison of executor results against task acceptance checks."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class ResultComparisonError(ValueError):
    """Invalid acceptance contract; never silently treat it as a pass."""


_OPERATORS = {"equals", "not_equals", "contains", "exists", "non_empty", "min", "max"}


def _resolve_path(value: Any, path: str) -> tuple[bool, Any]:
    current = value
    for part in path.split("."):
        if not part or not isinstance(current, Mapping) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _check(actual: Any, exists: bool, check: dict[str, Any]) -> tuple[bool, str]:
    operator = check["operator"]
    expected = check.get("value")
    if operator == "exists":
        wanted = check.get("value", True)
        return exists is wanted, f"expected existence={wanted}, found={exists}"
    if not exists:
        return False, "path does not exist in executor result"
    if operator == "equals":
        passed = type(actual) is type(expected) and actual == expected
        return passed, f"expected exact value {expected!r}, found {actual!r}"
    if operator == "not_equals":
        passed = not (type(actual) is type(expected) and actual == expected)
        return passed, f"expected value different from {expected!r}, found {actual!r}"
    if operator == "contains":
        if isinstance(actual, (str, list, tuple, dict)):
            try:
                passed = expected in actual
            except TypeError:
                passed = False
        else:
            passed = False
        return passed, f"expected {actual!r} to contain {expected!r}"
    if operator == "non_empty":
        passed = actual is not None and actual != "" and actual != [] and actual != {}
        return passed, "expected a non-empty value"
    if operator in {"min", "max"}:
        numeric = (
            isinstance(actual, (int, float)) and not isinstance(actual, bool)
            and isinstance(expected, (int, float)) and not isinstance(expected, bool)
        )
        passed = numeric and (actual >= expected if operator == "min" else actual <= expected)
        return passed, f"expected {operator} {expected!r}, found {actual!r}"
    raise ResultComparisonError(f"Unsupported comparison operator: {operator}")


def validate_acceptance(acceptance: Any) -> dict[str, Any]:
    if not isinstance(acceptance, dict):
        raise ResultComparisonError("acceptance must be an object.")
    checks = acceptance.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ResultComparisonError("acceptance.checks must be a non-empty list.")
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            raise ResultComparisonError(f"acceptance check {index} must be an object.")
        path = check.get("path")
        operator = check.get("operator")
        if not isinstance(path, str) or not path.strip() or any(not p for p in path.split(".")):
            raise ResultComparisonError(f"acceptance check {index} has an invalid path.")
        if operator not in _OPERATORS:
            raise ResultComparisonError(f"acceptance check {index} has an unsupported operator.")
        if operator not in {"exists", "non_empty"} and "value" not in check:
            raise ResultComparisonError(f"acceptance check {index} requires value.")
        if operator == "exists" and "value" in check and not isinstance(check["value"], bool):
            raise ResultComparisonError(f"acceptance check {index} exists.value must be boolean.")
    return acceptance


def compare_result(actual: Any, acceptance: Any) -> dict[str, Any]:
    """Return passed/failed/indeterminate with a per-check explanation.

    An absent acceptance contract is indeterminate, never an implicit pass.
    """
    if acceptance is None:
        return {"status": "indeterminate", "checks": [], "reason": "acceptance_not_defined"}
    contract = validate_acceptance(acceptance)
    if not isinstance(actual, Mapping):
        return {
            "status": "failed",
            "checks": [{"index": 0, "passed": False, "detail": "executor result must be an object"}],
        }
    outcomes = []
    for index, check in enumerate(contract["checks"]):
        exists, value = _resolve_path(actual, check["path"])
        passed, detail = _check(value, exists, check)
        outcomes.append({
            "index": index, "path": check["path"], "operator": check["operator"],
            "passed": bool(passed), "detail": detail,
        })
    return {
        "status": "passed" if all(item["passed"] for item in outcomes) else "failed",
        "checks": outcomes,
    }


__all__ = ["ResultComparisonError", "validate_acceptance", "compare_result"]
