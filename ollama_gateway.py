"""Ollama /api/chat adapter. Tool calls are returned, never executed here."""
from __future__ import annotations

import json
import math
import urllib.error
import urllib.request
from typing import Any, Callable

from model_gateway import ModelResponse, ToolCall


class ModelGatewayError(RuntimeError):
    pass


class OllamaGateway:
    provider = "ollama"

    def __init__(self, model: str, *, base_url: str = "http://127.0.0.1:11434",
                 timeout: float = 120.0, opener=None):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("An Ollama model name is required.")
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be an HTTP(S) URL.")
        if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                or not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout must be a positive finite number.")
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def generate(self, messages: list[dict[str, Any]], *,
                 tools: list[dict[str, Any]] | None = None,
                 options: dict[str, Any] | None = None) -> ModelResponse:
        return self.generate_with_timeout(
            messages, tools=tools, options=options, timeout_seconds=self.timeout,
        )

    def generate_with_timeout(self, messages: list[dict[str, Any]], *,
                              tools: list[dict[str, Any]] | None = None,
                              options: dict[str, Any] | None = None,
                              timeout_seconds: float,
                              on_first_token: Callable[[], None] | None = None,
                              on_chunk: Callable[[str, str], None] | None = None) -> ModelResponse:
        """Generate a response; observer fires on first non-empty thinking or content fragment.

        Thinking is only an activity signal and is never exposed as response content.
        Normal callers retain the existing non-streaming request/response behavior.
        """
        if (isinstance(timeout_seconds, bool)
                or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be a positive finite number.")
        if on_first_token is not None and not callable(on_first_token):
            raise ValueError("on_first_token must be callable.")
        if on_chunk is not None and not callable(on_chunk):
            raise ValueError("on_chunk must be callable.")
        effective_timeout = min(self.timeout, float(timeout_seconds))
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list.")
        payload = {"model": self.model, "messages": messages, "stream": on_first_token is not None or on_chunk is not None}
        if tools:
            payload["tools"] = tools
        if options:
            payload["options"] = options
        request = urllib.request.Request(
            self.base_url + "/api/chat",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener(request, timeout=effective_timeout) as response:
                if on_first_token is None and on_chunk is None:
                    body = response.read(8_000_001)
                    if len(body) > 8_000_000:
                        raise ModelGatewayError("Ollama response exceeds the 8 MB limit.")
                    data = json.loads(body.decode("utf-8"))
                    return self._normalize_response(data)
                return self._read_stream(response, on_first_token, on_chunk)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ModelGatewayError(f"Ollama request failed: {type(error).__name__}") from error
        except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ModelGatewayError("Ollama returned an invalid chat response.") from error

    def _read_stream(self, response, on_first_token: Callable[[], None] | None,
                     on_chunk: Callable[[str, str], None] | None = None) -> ModelResponse:
        total_bytes = 0
        content_parts = []
        tool_calls = []
        metadata = {}
        observed_fragment = False
        while True:
            line = response.readline(8_000_001)
            if not line:
                break
            total_bytes += len(line)
            if total_bytes > 8_000_000:
                raise ModelGatewayError("Ollama response exceeds the 8 MB limit.")
            if not line.strip():
                continue
            chunk = json.loads(line.decode("utf-8"))
            message = chunk.get("message", {})
            content = message.get("content", "")
            if not isinstance(content, str):
                raise ValueError("content is not text")
            thinking = message.get("thinking", "")
            if not isinstance(thinking, str):
                raise ValueError("thinking is not text")
            if content:
                content_parts.append(content)
            if (content or thinking) and not observed_fragment:
                observed_fragment = True
                if on_first_token is not None:
                    on_first_token()
            if on_chunk is not None and (thinking or content):
                on_chunk(thinking, content)
            chunk_calls = message.get("tool_calls", [])
            if chunk_calls:
                tool_calls.extend(chunk_calls)
            for key in ("done", "total_duration", "eval_count", "prompt_eval_count"):
                if key in chunk:
                    metadata[key] = chunk[key]
            if chunk.get("error"):
                raise ValueError("provider returned an error")
            if chunk.get("done") is True:
                break
        if not observed_fragment:
            raise ValueError("stream ended without generated thinking or content")
        if metadata.get("done") is not True:
            raise ValueError("stream ended before Ollama marked generation complete")
        normalized = {"message": {"content": "".join(content_parts), "tool_calls": tool_calls},
                      **metadata}
        return self._normalize_response(normalized)

    def _normalize_response(self, data: dict[str, Any]) -> ModelResponse:
        message = data["message"]
        content = message.get("content", "")
        if not isinstance(content, str):
            raise ValueError("content is not text")
        calls = []
        for index, item in enumerate(message.get("tool_calls", [])):
            function = item["function"]
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ValueError("tool arguments are not an object")
            calls.append(ToolCall(
                id=str(item.get("id", f"call-{index}")),
                name=function["name"],
                arguments=arguments,
            ))
        return ModelResponse(
            content=content, tool_calls=tuple(calls), provider=self.provider,
            model=self.model,
            raw_metadata={k: data[k] for k in ("done", "total_duration", "eval_count", "prompt_eval_count") if k in data},
        )


__all__ = ["OllamaGateway", "ModelGatewayError"]
