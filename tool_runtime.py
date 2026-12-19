"""Governed tool registry and execution runtime for designated agents.

Only explicitly registered handlers can execute. This module never evaluates
code, invokes a shell, or grants ambient filesystem/network access.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import inspect
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_.-]{1,127}$")


class ToolError(RuntimeError):
    """Base class for tool discovery and execution errors."""


class ToolNotFoundError(ToolError):
    pass


class ToolPermissionError(ToolError):
    pass


class ToolApprovalRequired(ToolError):
    def __init__(self, tool_name: str, reason: str):
        self.tool_name = tool_name
        self.reason = reason
        super().__init__(f"Approval required for {tool_name}: {reason}")


class ToolInputError(ToolError):
    pass


class ToolExecutionError(ToolError):
    pass


class ToolExecutionCancelled(ToolExecutionError):
    """Cooperative cancellation; handler must check its execution context."""

    def __init__(self, reason: str = "tool execution cancelled", *,
                 handler_started: bool = False):
        self.reason = reason
        self.handler_started = handler_started
        super().__init__(reason)


class ToolExecutionContext:
    """Cooperative deadline/cancellation signal passed only to opted-in handlers."""

    def __init__(self, *, deadline: float | None = None,
                 cancellation_event: threading.Event | None = None):
        if deadline is not None and (
            isinstance(deadline, bool) or not isinstance(deadline, (int, float))
            or not math.isfinite(deadline)
        ):
            raise ValueError("deadline must be a monotonic timestamp.")
        if cancellation_event is not None and not isinstance(cancellation_event, threading.Event):
            raise ValueError("cancellation_event must be a threading.Event.")
        self.deadline = float(deadline) if deadline is not None else None
        self.cancellation_event = cancellation_event
        self.handler_started = False

    def mark_handler_started(self) -> None:
        self.handler_started = True

    def check_cancelled(self) -> None:
        if self.cancellation_event is not None and self.cancellation_event.is_set():
            raise ToolExecutionCancelled(
                "tool execution cancelled by caller",
                handler_started=self.handler_started,
            )
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ToolExecutionCancelled(
                "tool execution deadline exceeded",
                handler_started=self.handler_started,
            )


@dataclass(frozen=True)
class ToolApprovalGrant:
    """One-use, argument-bound approval issued by a trusted operator service."""
    grant_id: str
    issuer_id: str
    agent_id: str
    tool_name: str
    arguments_sha256: str
    expires_at: str
    signature: str

    def __post_init__(self):
        for name in ("grant_id", "issuer_id", "agent_id", "tool_name", "signature"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} is required on an approval grant.")
        if (not isinstance(self.arguments_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", self.arguments_sha256)):
            raise ValueError("Approval grant arguments_sha256 must be lowercase SHA-256.")
        if not isinstance(self.expires_at, str):
            raise ValueError("Approval grant expires_at must be an aware ISO timestamp.")
        try:
            expires = datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("Approval grant expires_at must be an aware ISO timestamp.") from error
        if expires.tzinfo is None or expires.utcoffset() is None:
            raise ValueError("Approval grant expires_at must include a timezone.")
        if expires <= datetime.now(timezone.utc):
            raise ValueError("Approval grant is expired.")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any] = field(repr=False, compare=False)
    output_schema: dict[str, Any] | None = None
    allowed_agents: frozenset[str] = frozenset()
    enabled: bool = True
    approval_required: bool = False
    approval_reason: str = ""
    risk: str = "low"
    source: str = "builtin"
    supports_cancellation: bool = False

    def __post_init__(self):
        if not isinstance(self.name, str) or not _TOOL_NAME.fullmatch(self.name):
            raise ValueError("Tool name must be a safe lowercase identifier.")
        if not isinstance(self.description, str) or not self.description.strip():
            raise ValueError("Tool description is required.")
        if not callable(self.handler):
            raise ValueError("Tool handler must be callable.")
        if not isinstance(self.supports_cancellation, bool):
            raise ValueError("supports_cancellation must be a boolean.")
        if self.supports_cancellation:
            try:
                inspect.signature(self.handler).bind({}, context=object())
            except (TypeError, ValueError) as error:
                raise ValueError(
                    "A cancellation-aware handler must accept (arguments, *, context)."
                ) from error
        if self.risk not in {"low", "medium", "high", "critical"}:
            raise ValueError("Unsupported risk level.")
        if not isinstance(self.input_schema, dict) or self.input_schema.get("type") != "object":
            raise ValueError("input_schema must be an object schema.")
        if self.output_schema is not None and not isinstance(self.output_schema, dict):
            raise ValueError("output_schema must be an object schema.")
        if not isinstance(self.allowed_agents, (set, frozenset, tuple, list)):
            raise ValueError("allowed_agents must be a collection of agent IDs.")
        if any(not isinstance(agent, str) or not agent.strip() for agent in self.allowed_agents):
            raise ValueError("allowed_agents must contain non-empty agent IDs.")
        if (not isinstance(self.enabled, bool) or not isinstance(self.approval_required, bool)
                or not isinstance(self.supports_cancellation, bool)):
            raise ValueError("enabled, approval_required and supports_cancellation must be booleans.")
        if not isinstance(self.approval_reason, str) or not isinstance(self.source, str):
            raise ValueError("approval_reason and source must be strings.")


def _matches_type(value: Any, expected: str) -> bool:
    return {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }.get(expected, lambda _: False)(value)


def validate_json_schema(value: Any, schema: dict[str, Any], path: str = "$") -> None:
    """Validate a deliberately small, deterministic JSON Schema subset."""
    if not isinstance(schema, dict):
        raise ToolInputError(f"Invalid schema at {path}.")
    expected = schema.get("type")
    if expected and not _matches_type(value, expected):
        raise ToolInputError(f"{path} must be {expected}.")
    if isinstance(value, dict):
        required = schema.get("required", [])
        if not isinstance(required, list) or any(not isinstance(k, str) for k in required):
            raise ToolInputError(f"Invalid required list at {path}.")
        missing = [key for key in required if key not in value]
        if missing:
            raise ToolInputError(f"{path} missing required fields: {', '.join(missing)}.")
        properties = schema.get("properties", {})
        if not isinstance(properties, dict):
            raise ToolInputError(f"Invalid properties at {path}.")
        if schema.get("additionalProperties", True) is False:
            extra = set(value) - set(properties)
            if extra:
                raise ToolInputError(f"{path} has unexpected fields: {', '.join(sorted(extra))}.")
        for key, child in value.items():
            if key in properties:
                validate_json_schema(child, properties[key], f"{path}.{key}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ToolInputError(f"{path} has too few items.")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ToolInputError(f"{path} has too many items.")
        item_schema = schema.get("items")
        if item_schema:
            for index, child in enumerate(value):
                validate_json_schema(child, item_schema, f"{path}[{index}]")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise ToolInputError(f"{path} is too short.")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ToolInputError(f"{path} is too long.")
        if "enum" in schema and value not in schema["enum"]:
            raise ToolInputError(f"{path} is not an allowed value.")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolInputError(f"{path} is below minimum.")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolInputError(f"{path} exceeds maximum.")


class ToolRegistry:
    """In-memory, explicit allowlist of tool specifications."""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    @staticmethod
    def _snapshot(spec: ToolSpec) -> ToolSpec:
        # Registry owns a detached policy snapshot; callers cannot mutate the
        # live schema/agent set through their original ToolSpec or get().
        return ToolSpec(
            name=spec.name, description=spec.description,
            input_schema=copy.deepcopy(spec.input_schema),
            output_schema=copy.deepcopy(spec.output_schema),
            handler=spec.handler,
            allowed_agents=frozenset(spec.allowed_agents),
            enabled=spec.enabled, approval_required=spec.approval_required,
            approval_reason=spec.approval_reason, risk=spec.risk, source=spec.source,
            supports_cancellation=spec.supports_cancellation,
        )

    def register(self, spec: ToolSpec) -> None:
        if not isinstance(spec, ToolSpec):
            raise ValueError("Only validated ToolSpec instances may be registered.")
        if spec.name in self._tools:
            raise ValueError(f"Tool already registered: {spec.name}")
        self._tools[spec.name] = self._snapshot(spec)

    def get(self, name: str) -> ToolSpec:
        try:
            return self._snapshot(self._tools[name])
        except KeyError as error:
            raise ToolNotFoundError(f"Tool is not registered: {name}") from error

    def discover(self, agent_id: str) -> list[dict[str, Any]]:
        """Return only enabled tools authorized for this agent."""
        found = []
        for spec in self._tools.values():
            if spec.enabled and (not spec.allowed_agents or agent_id in spec.allowed_agents):
                found.append({
                    "name": spec.name,
                    "description": spec.description,
                    "input_schema": copy.deepcopy(spec.input_schema),
                    "risk": spec.risk,
                    "approval_required": spec.approval_required,
                    "source": spec.source,
                })
        return found


class ToolRuntime:
    """Policy enforcement and handler dispatch for a single tool registry."""

    def __init__(self, registry: ToolRegistry, *, max_result_bytes: int = 1_000_000,
                 approval_verifier: Callable[[ToolApprovalGrant], bool] | None = None):
        if (isinstance(max_result_bytes, bool) or not isinstance(max_result_bytes, int)
                or max_result_bytes < 1):
            raise ValueError("max_result_bytes must be a positive integer.")
        if approval_verifier is not None and not callable(approval_verifier):
            raise ValueError("approval_verifier must be callable.")
        self.registry = registry
        self.max_result_bytes = max_result_bytes
        self.approval_verifier = approval_verifier
        self._used_approval_grants: set[str] = set()
        self._approval_lock = threading.Lock()

    def invoke(self, agent_id: str, name: str, arguments: dict[str, Any], *,
               approval_grant: ToolApprovalGrant | None = None,
               deadline: float | None = None,
               cancellation_event: threading.Event | None = None) -> Any:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ToolPermissionError("A designated agent_id is required.")
        spec = self.registry.get(name)
        if not spec.enabled:
            raise ToolPermissionError(f"Tool is disabled: {name}")
        if spec.allowed_agents and agent_id not in spec.allowed_agents:
            raise ToolPermissionError(f"Agent {agent_id} is not authorized for {name}.")
        if spec.approval_required:
            if not isinstance(approval_grant, ToolApprovalGrant):
                raise ToolApprovalRequired(name, spec.approval_reason or "signed operator approval required")
            try:
                canonical_arguments = json.dumps(
                    arguments, sort_keys=True, ensure_ascii=False,
                    separators=(",", ":"), allow_nan=False,
                ).encode("utf-8")
            except (TypeError, ValueError) as error:
                raise ToolInputError("Tool arguments must be finite JSON data.") from error
            expected_hash = hashlib.sha256(canonical_arguments).hexdigest()
            if (approval_grant.agent_id != agent_id
                    or approval_grant.tool_name != name
                    or approval_grant.arguments_sha256 != expected_hash):
                raise ToolPermissionError("Approval grant is not bound to this agent, tool and arguments.")
            expires = datetime.fromisoformat(approval_grant.expires_at.replace("Z", "+00:00"))
            if expires <= datetime.now(timezone.utc):
                raise ToolPermissionError("Approval grant expired before execution.")
            if self.approval_verifier is None:
                raise ToolApprovalRequired(name, "no trusted approval verifier is configured")
            with self._approval_lock:
                if approval_grant.grant_id in self._used_approval_grants:
                    raise ToolPermissionError("Approval grant has already been consumed in this runtime.")
                try:
                    verified = self.approval_verifier(approval_grant)
                except Exception as error:
                    raise ToolPermissionError("Approval grant verification failed.") from error
                if verified is not True:
                    raise ToolPermissionError("Approval grant signature, expiry, revocation or replay check failed.")
                self._used_approval_grants.add(approval_grant.grant_id)
        elif approval_grant is not None:
            raise ToolPermissionError("An approval grant was supplied for a tool that does not require it.")
        validate_json_schema(arguments, spec.input_schema)
        context = ToolExecutionContext(deadline=deadline, cancellation_event=cancellation_event)
        context.check_cancelled()
        try:
            context.mark_handler_started()
            if spec.supports_cancellation:
                result = spec.handler(copy.deepcopy(arguments), context=context)
            else:
                result = spec.handler(copy.deepcopy(arguments))
            context.check_cancelled()
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(encoded) > self.max_result_bytes:
                raise ToolExecutionError("Tool result exceeds configured size limit.")
            if spec.output_schema is not None:
                validate_json_schema(result, spec.output_schema)
            return json.loads(encoded.decode("utf-8"))
        except ToolError:
            raise
        except Exception as error:
            raise ToolExecutionError(f"Tool {name} failed: {type(error).__name__}") from error


__all__ = [
    "ToolSpec", "ToolRegistry", "ToolRuntime", "ToolError", "ToolNotFoundError",
    "ToolPermissionError", "ToolApprovalRequired", "ToolApprovalGrant", "ToolInputError",
    "ToolExecutionError", "ToolExecutionCancelled", "ToolExecutionContext",
    "validate_json_schema",
]
