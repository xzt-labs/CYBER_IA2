"""OpenAI Responses API adapter for the provider-neutral ModelGateway.

A gateway instance owns one stateless Responses conversation. Instantiate one
per agent execution; do not share it across concurrent tasks.
"""
from __future__ import annotations

import copy
import json
import math
import os
import urllib.error
import urllib.request
from typing import Any, Callable

from model_gateway import ModelResponse, ToolCall


class OpenAIGatewayError(RuntimeError):
    """Safe, non-secret-bearing OpenAI transport or response error."""


class OpenAIGateway:
    provider = "openai"
    MAX_RESPONSE_BYTES = 8_000_000

    def __init__(
        self,
        model: str,
        *,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 120.0,
        max_output_tokens: int = 1200,
        opener: Callable[..., Any] | None = None,
    ):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("An OpenAI model name is required.")
        if base_url != "https://api.openai.com/v1":
            raise ValueError("The OpenAI API endpoint is fixed; custom base URLs are not permitted.")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be a positive finite number.")
        key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("OPENAI_API_KEY is not configured.")
        self.model = model.strip()
        self._api_key = key.strip()
        self.base_url = "https://api.openai.com/v1"
        if (isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int)
                or max_output_tokens < 1 or max_output_tokens > 8192):
            raise ValueError("max_output_tokens must be an integer from 1 to 8192.")
        self.timeout = float(timeout)
        self.max_output_tokens = max_output_tokens
        self._opener = opener or urllib.request.urlopen
        self._conversation_input: list[dict[str, Any]] | None = None
        self._last_messages: list[dict[str, Any]] | None = None

    def generate(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
    ) -> ModelResponse:
        return self.generate_with_timeout(
            messages, tools=tools, options=options,
            timeout_seconds=self.timeout,
        )

    def generate_with_timeout(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
        timeout_seconds: float,
        on_first_token=None,
        on_chunk=None,
    ) -> ModelResponse:
        if (isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be a positive finite number.")
        if on_first_token is not None or on_chunk is not None:
            raise ValueError("Streaming observers are not supported by this gateway.")
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list.")

        input_items = self._prepare_input(messages)
        payload: dict[str, Any] = {
            "model": self.model,
            "input": input_items,
            "store": False,
            "max_output_tokens": self.max_output_tokens,
        }
        if tools:
            payload["tools"] = self._normalize_tools(tools)
        if options is not None:
            if not isinstance(options, dict):
                raise ValueError("options must be an object.")
            allowed = {"max_output_tokens", "temperature", "top_p", "reasoning", "text", "truncation"}
            unknown = set(options) - allowed
            if unknown:
                raise ValueError("Unsupported OpenAI options: " + ", ".join(sorted(unknown)))
            payload.update(copy.deepcopy(options))
            output_limit = payload.get("max_output_tokens")
            if (isinstance(output_limit, bool) or not isinstance(output_limit, int)
                    or output_limit < 1 or output_limit > 8192):
                raise ValueError("max_output_tokens must be an integer from 1 to 8192.")

        request = urllib.request.Request(
            self.base_url + "/responses",
            data=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + self._api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=min(self.timeout, float(timeout_seconds))) as response:
                body = response.read(self.MAX_RESPONSE_BYTES + 1)
            if len(body) > self.MAX_RESPONSE_BYTES:
                raise OpenAIGatewayError("OpenAI response exceeds the 8 MB limit.")
            data = json.loads(body.decode("utf-8"))
            normalized = self._normalize_response(data)
        except urllib.error.HTTPError as error:
            raise OpenAIGatewayError(f"OpenAI request failed with HTTP {error.code}.") from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise OpenAIGatewayError(
                f"OpenAI request failed: {type(error).__name__}."
            ) from error
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            if isinstance(error, OpenAIGatewayError):
                raise
            raise OpenAIGatewayError("OpenAI returned an invalid Responses API payload.") from error

        output_items = data.get("output")
        self._conversation_input.extend(copy.deepcopy(output_items))
        self._last_messages = copy.deepcopy(messages)
        return normalized

    def _prepare_input(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replay complete Responses items, including encrypted reasoning, with store=false."""
        if self._conversation_input is None:
            converted = []
            for message in messages:
                if not isinstance(message, dict):
                    raise ValueError("Each message must be an object.")
                role = message.get("role")
                if role in {"system", "developer"}:
                    converted.append({"role": "developer", "content": message.get("content", "")})
                elif role == "user":
                    converted.append({"role": "user", "content": message.get("content", "")})
                else:
                    raise ValueError("A new Responses conversation must start with system/developer and user messages.")
            if not any(item["role"] == "user" for item in converted):
                raise ValueError("At least one user message is required.")
            self._conversation_input = converted
            self._last_messages = copy.deepcopy(messages)
            return copy.deepcopy(self._conversation_input)

        previous = self._last_messages or []
        is_continuation = (
            len(messages) > len(previous)
            and messages[:len(previous)] == previous
        )
        if not is_continuation:
            self._conversation_input = None
            self._last_messages = None
            return self._prepare_input(messages)

        suffix = messages[len(previous):]
        pending_call_ids: list[str] = []
        for message in suffix:
            if not isinstance(message, dict):
                raise ValueError("Each message must be an object.")
            if message.get("role") == "assistant":
                calls = message.get("tool_calls", [])
                if not isinstance(calls, list):
                    raise ValueError("assistant tool_calls must be a list.")
                for call in calls:
                    call_id = call.get("id") if isinstance(call, dict) else None
                    if not isinstance(call_id, str) or not call_id:
                        raise ValueError("A tool result is missing its call ID.")
                    pending_call_ids.append(call_id)
            elif message.get("role") in {"user", "system", "developer"}:
                role = "developer" if message.get("role") in {"system", "developer"} else "user"
                content = message.get("content", "")
                if not isinstance(content, str):
                    raise ValueError("Message content must be text.")
                self._conversation_input.append({"role": role, "content": content})
            elif message.get("role") == "tool":
                if not pending_call_ids:
                    raise ValueError("A tool result has no matching function call.")
                call_id = pending_call_ids.pop(0)
                content = message.get("content", "")
                if not isinstance(content, str):
                    raise ValueError("Tool result content must be text.")
                self._conversation_input.append({
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": content,
                })
            else:
                raise ValueError("Unsupported message in Responses conversation continuation.")
        if pending_call_ids:
            raise ValueError("Not all requested function calls have returned results.")
        return copy.deepcopy(self._conversation_input)

    @staticmethod
    def _normalize_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        normalized = []
        for item in tools:
            if not isinstance(item, dict) or item.get("type") != "function":
                raise ValueError("Only function tools are supported.")
            function = item.get("function")
            if not isinstance(function, dict):
                raise ValueError("A function tool definition is malformed.")
            name = function.get("name")
            parameters = function.get("parameters")
            if not isinstance(name, str) or not name or not isinstance(parameters, dict):
                raise ValueError("A function tool requires a name and object parameters schema.")
            tool = {
                "type": "function",
                "name": name,
                "parameters": copy.deepcopy(parameters),
                # Existing CYBER schemas allow optional fields; strict mode would
                # require every property to be listed as required.
                "strict": False,
            }
            if isinstance(function.get("description"), str):
                tool["description"] = function["description"]
            normalized.append(tool)
        return normalized

    def _normalize_response(self, data: dict[str, Any]) -> ModelResponse:
        if not isinstance(data, dict):
            raise ValueError("response must be an object")
        if data.get("error"):
            raise OpenAIGatewayError("OpenAI returned an API error.")
        status = data.get("status")
        if status == "incomplete":
            details = data.get("incomplete_details") or {}
            reason = details.get("reason", "unspecified") if isinstance(details, dict) else "unspecified"
            raise OpenAIGatewayError(f"OpenAI response is incomplete ({reason}).")
        if status not in {None, "completed"}:
            raise OpenAIGatewayError(f"OpenAI response ended with status {status}.")
        output = data.get("output")
        if not isinstance(output, list):
            raise ValueError("response output must be a list")

        content_parts: list[str] = []
        calls: list[ToolCall] = []
        for item in output:
            if not isinstance(item, dict):
                raise ValueError("response output item must be an object")
            item_type = item.get("type")
            if item_type == "message":
                parts = item.get("content", [])
                if not isinstance(parts, list):
                    raise ValueError("message content must be a list")
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    if part.get("type") in {"output_text", "refusal"}:
                        value = part.get("text", part.get("refusal", ""))
                        if isinstance(value, str):
                            content_parts.append(value)
            elif item_type == "function_call":
                call_id = item.get("call_id")
                name = item.get("name")
                raw_arguments = item.get("arguments", "{}")
                if not isinstance(call_id, str) or not call_id:
                    raise ValueError("function call has no call_id")
                if not isinstance(name, str) or not name:
                    raise ValueError("function call has no name")
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
                if not isinstance(arguments, dict):
                    raise ValueError("function call arguments must be an object")
                calls.append(ToolCall(call_id, name, arguments))

        usage = data.get("usage", {})
        metadata: dict[str, Any] = {}
        if isinstance(usage, dict):
            metadata["usage"] = usage
            total = usage.get("total_tokens")
            if isinstance(total, int) and not isinstance(total, bool) and total >= 0:
                metadata["total_tokens"] = total
            else:
                input_tokens = usage.get("input_tokens")
                output_tokens = usage.get("output_tokens")
                if all(isinstance(value, int) and not isinstance(value, bool) and value >= 0
                       for value in (input_tokens, output_tokens)):
                    metadata["total_tokens"] = input_tokens + output_tokens
        return ModelResponse(
            content="".join(content_parts),
            tool_calls=tuple(calls),
            provider=self.provider,
            model=data.get("model") if isinstance(data.get("model"), str) else self.model,
            raw_metadata=metadata,
        )


__all__ = ["OpenAIGateway", "OpenAIGatewayError"]
