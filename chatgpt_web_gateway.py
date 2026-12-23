"""Provider adapter contract for ChatGPT Web; browser transport is injected.

The adapter deliberately does not automate a browser or execute returned tools.
A concrete transport must correlate each request with exactly one completed
assistant response from the active, authenticated Chrome Bridge session.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from model_gateway import ModelResponse, ToolCall


class ChatGPTWebGatewayError(RuntimeError):
    """ChatGPT Web transport or response violated the provider contract."""


class ChatGPTWebGateway:
    """Synchronous ModelGateway facade over a correlated browser exchange.

    exchange receives a request envelope and must block until a matching
    assistant response is available or raise on timeout/session cancellation.
    It must never return a response belonging to another task/request.
    """

    provider = "chatgpt-web"

    def __init__(
        self,
        exchange: Callable[[dict[str, Any]], Mapping[str, Any]],
        *,
        model: str = "chatgpt-web-session",
    ) -> None:
        if not callable(exchange):
            raise ChatGPTWebGatewayError("exchange must be a callable browser transport.")
        if not isinstance(model, str) or not model.strip():
            raise ChatGPTWebGatewayError("model must be non-empty text.")
        self._exchange = exchange
        self.model = model.strip()

    @staticmethod
    def _validate_messages(messages: Any) -> list[dict[str, Any]]:
        if not isinstance(messages, list) or not messages:
            raise ChatGPTWebGatewayError("messages must be a non-empty list.")
        normalized = []
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise ChatGPTWebGatewayError(f"messages[{index}] must be an object.")
            role, content = message.get("role"), message.get("content")
            if role not in {"system", "user", "assistant", "tool"}:
                raise ChatGPTWebGatewayError(f"messages[{index}].role is unsupported.")
            if not isinstance(content, str):
                raise ChatGPTWebGatewayError(f"messages[{index}].content must be text.")
            normalized.append({"role": role, "content": content})
        return normalized

    def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
    ) -> ModelResponse:
        normalized_messages = self._validate_messages(messages)
        if tools is not None and not isinstance(tools, list):
            raise ChatGPTWebGatewayError("tools must be a list when supplied.")
        if tools:
            raise ChatGPTWebGatewayError("ChatGPT Web adapter is text-only and does not support native tool calling.")
        if options is not None and not isinstance(options, dict):
            raise ChatGPTWebGatewayError("options must be an object when supplied.")
        if options:
            raise ChatGPTWebGatewayError("ChatGPT Web cannot guarantee model sampling options through the browser UI.")

        envelope = {
            "protocol": "CYBER_MODEL_EXCHANGE_V1",
            "provider": self.provider,
            "model": self.model,
            "messages": normalized_messages,
            "tools": tools or [],
            "options": options or {},
        }
        try:
            response = self._exchange(envelope)
        except Exception as error:
            raise ChatGPTWebGatewayError("ChatGPT Web exchange failed or was cancelled.") from error
        if not isinstance(response, Mapping):
            raise ChatGPTWebGatewayError("Browser transport returned a non-object response.")
        if response.get("protocol") != "CYBER_MODEL_RESPONSE_V1":
            raise ChatGPTWebGatewayError("Browser response protocol is missing or unsupported.")
        content = response.get("content")
        if not isinstance(content, str):
            raise ChatGPTWebGatewayError("Browser response content must be text.")
        raw_calls = response.get("tool_calls", [])
        if not isinstance(raw_calls, list):
            raise ChatGPTWebGatewayError("tool_calls must be a list.")
        calls = []
        seen_ids = set()
        for index, item in enumerate(raw_calls):
            if not isinstance(item, dict):
                raise ChatGPTWebGatewayError(f"tool_calls[{index}] must be an object.")
            call_id, name, arguments = item.get("id"), item.get("name"), item.get("arguments")
            if (not isinstance(call_id, str) or not call_id.strip() or call_id in seen_ids
                    or not isinstance(name, str) or not name.strip()
                    or not isinstance(arguments, dict)):
                raise ChatGPTWebGatewayError(f"tool_calls[{index}] violates the tool-call contract.")
            try:
                json.dumps(arguments, allow_nan=False)
            except (TypeError, ValueError) as error:
                raise ChatGPTWebGatewayError(f"tool_calls[{index}] arguments must be finite JSON.") from error
            seen_ids.add(call_id)
            calls.append(ToolCall(id=call_id, name=name, arguments=arguments))

        return ModelResponse(
            content=content,
            tool_calls=tuple(calls),
            provider=self.provider,
            model=self.model,
            raw_metadata={"transport": "chrome-provider-adapter", "protocol": "CYBER_MODEL_RESPONSE_V1"},
        )


__all__ = ["ChatGPTWebGateway", "ChatGPTWebGatewayError"]
