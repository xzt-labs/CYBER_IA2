"""Correlated, one-shot transport between CYBER and the authenticated Chrome Bridge.

This module is deliberately independent of HTTP and browser APIs. The web
server exposes its operations only after authenticating the extension.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Any


class ChatGPTWebTransportError(RuntimeError):
    """A provider exchange was rejected, cancelled, or timed out."""


class ChatGPTWebTransport:
    """Thread-safe request broker with strict task/request correlation."""

    def __init__(self, *, max_pending_per_task: int = 2, max_payload_bytes: int = 96_000):
        if not isinstance(max_pending_per_task, int) or max_pending_per_task < 1:
            raise ValueError("max_pending_per_task must be a positive integer.")
        if not isinstance(max_payload_bytes, int) or max_payload_bytes < 1:
            raise ValueError("max_payload_bytes must be a positive integer.")
        self._max_pending_per_task = max_pending_per_task
        self._max_payload_bytes = max_payload_bytes
        self._condition = threading.Condition()
        self._requests: dict[str, dict[str, Any]] = {}
        self._queues: dict[str, deque[str]] = defaultdict(deque)
        self._cancelled_tasks: set[str] = set()

    @staticmethod
    def _valid_task_id(task_id: Any) -> bool:
        return isinstance(task_id, str) and 1 <= len(task_id) <= 128

    def exchange_for_task(self, task_id: str, *, timeout: float = 120.0):
        """Return a ChatGPTWebGateway-compatible callback bound to one task."""
        if not self._valid_task_id(task_id):
            raise ChatGPTWebTransportError("task_id is invalid.")

        def exchange(envelope: dict[str, Any]) -> dict[str, Any]:
            return self.exchange(task_id, envelope, timeout=timeout)

        return exchange

    def gateway_for_task(self, task_id: str, *, timeout: float = 120.0):
        """Build a provider-neutral gateway bound to this exact task session."""
        from chatgpt_web_gateway import ChatGPTWebGateway

        return ChatGPTWebGateway(self.exchange_for_task(task_id, timeout=timeout))

    def exchange(
        self, task_id: str, envelope: Mapping[str, Any], *, timeout: float = 120.0
    ) -> dict[str, Any]:
        if not self._valid_task_id(task_id):
            raise ChatGPTWebTransportError("task_id is invalid.")
        if not isinstance(envelope, Mapping):
            raise ChatGPTWebTransportError("Provider request must be an object.")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 0 < timeout <= 300:
            raise ChatGPTWebTransportError("timeout must be between 0 and 300 seconds.")
        try:
            encoded = json.dumps(dict(envelope), ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as error:
            raise ChatGPTWebTransportError("Provider request is not finite JSON.") from error
        if len(encoded) > self._max_payload_bytes:
            raise ChatGPTWebTransportError("Provider request exceeds the transport size limit.")

        request_id = uuid.uuid4().hex
        deadline = time.monotonic() + float(timeout)
        with self._condition:
            if task_id in self._cancelled_tasks:
                raise ChatGPTWebTransportError("Task session is cancelled.")
            active = sum(
                1 for item in self._requests.values()
                if item["task_id"] == task_id and item["state"] in {"queued", "delivered"}
            )
            if active >= self._max_pending_per_task:
                raise ChatGPTWebTransportError("Task provider request budget is exhausted.")
            self._requests[request_id] = {
                "task_id": task_id,
                "request_id": request_id,
                "envelope": json.loads(encoded.decode("utf-8")),
                "state": "queued",
                "response": None,
            }
            self._queues[task_id].append(request_id)
            self._condition.notify_all()

            while True:
                item = self._requests[request_id]
                if item["state"] == "completed":
                    response = dict(item["response"])
                    self._requests.pop(request_id, None)
                    return response
                if item["state"] in {"cancelled", "expired"}:
                    self._requests.pop(request_id, None)
                    raise ChatGPTWebTransportError("Provider request was cancelled or expired.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    item["state"] = "expired"
                    self._requests.pop(request_id, None)
                    queue = self._queues.get(task_id)
                    if queue is not None:
                        try:
                            queue.remove(request_id)
                        except ValueError:
                            pass
                        if not queue:
                            self._queues.pop(task_id, None)
                    self._condition.notify_all()
                    raise ChatGPTWebTransportError("ChatGPT Web provider request timed out.")
                self._condition.wait(remaining)

    def poll(self, task_id: str) -> dict[str, Any] | None:
        """Claim at most one queued request for the authenticated task."""
        if not self._valid_task_id(task_id):
            raise ChatGPTWebTransportError("task_id is invalid.")
        with self._condition:
            if task_id in self._cancelled_tasks:
                return None
            queue = self._queues.get(task_id)
            if queue is None:
                return None
            while queue:
                request_id = queue.popleft()
                item = self._requests.get(request_id)
                if item is None or item["state"] != "queued":
                    continue
                item["state"] = "delivered"
                return {
                    "protocol": "CYBER_MODEL_REQUEST_V1",
                    "task_id": task_id,
                    "request_id": request_id,
                    "envelope": dict(item["envelope"]),
                }
            return None

    def respond(self, task_id: str, request_id: str, response: Mapping[str, Any]) -> None:
        """Complete exactly one delivered request; duplicates and cross-task replies fail."""
        if not self._valid_task_id(task_id) or not isinstance(request_id, str) or not request_id:
            raise ChatGPTWebTransportError("Task or request identifier is invalid.")
        if not isinstance(response, Mapping):
            raise ChatGPTWebTransportError("Provider response must be an object.")
        if set(response) != {"protocol", "content"}:
            raise ChatGPTWebTransportError("Provider response fields are outside the contract.")
        content = response.get("content")
        if response.get("protocol") != "CYBER_MODEL_RESPONSE_V1" or not isinstance(content, str):
            raise ChatGPTWebTransportError("Provider response protocol or content is invalid.")
        if len(content) > 20_000:
            raise ChatGPTWebTransportError("Provider response exceeds the content limit.")
        with self._condition:
            item = self._requests.get(request_id)
            if item is None or item["task_id"] != task_id:
                raise ChatGPTWebTransportError("Provider response does not match an active task request.")
            if item["state"] != "delivered":
                raise ChatGPTWebTransportError("Provider request is not awaiting a response.")
            item["response"] = {"protocol": "CYBER_MODEL_RESPONSE_V1", "content": content, "tool_calls": []}
            item["state"] = "completed"
            self._condition.notify_all()

    def cancel_task(self, task_id: str) -> None:
        if not self._valid_task_id(task_id):
            return
        with self._condition:
            self._cancelled_tasks.add(task_id)
            for item in self._requests.values():
                if item["task_id"] == task_id and item["state"] in {"queued", "delivered", "completed"}:
                    item["state"] = "cancelled"
                    item["response"] = None
            self._queues.pop(task_id, None)
            self._condition.notify_all()

    def pending_count(self, task_id: str | None = None) -> int:
        with self._condition:
            return sum(
                1 for item in self._requests.values()
                if item["state"] in {"queued", "delivered"}
                and (task_id is None or item["task_id"] == task_id)
            )


__all__ = ["ChatGPTWebTransport", "ChatGPTWebTransportError"]
