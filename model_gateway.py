"""Provider-neutral model gateway contract and normalized responses."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ModelResponse:
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    provider: str = "unknown"
    model: str = "unknown"
    raw_metadata: dict[str, Any] = field(default_factory=dict)


class ModelGateway(Protocol):
    provider: str
    model: str

    def generate(self, messages: list[dict[str, Any]], *,
                 tools: list[dict[str, Any]] | None = None,
                 options: dict[str, Any] | None = None) -> ModelResponse:
        """Generate one assistant response; never executes returned tool calls."""
        ...


__all__ = ["ToolCall", "ModelResponse", "ModelGateway"]
