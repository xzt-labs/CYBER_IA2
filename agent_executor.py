"""Agent StepExecutor joining a model gateway to policy-governed tools."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from execution_ledger import ExecutionLedger

from model_gateway import ModelGateway
from task_orchestrator import StepExecutor
from tool_runtime import ToolApprovalRequired, ToolError, ToolRuntime


class AgentExecutorError(RuntimeError):
    pass


class ToolEnabledAgentExecutor(StepExecutor):
    """Run one task step, exposing only tools authorized for the configured agent."""

    def __init__(self, agent_id: str, gateway: ModelGateway, runtime: ToolRuntime, *,
                 max_model_turns: int = 6, max_tool_calls: int = 12,
                 system_prompt: str = "You are a task execution agent. Use only the supplied tools.",
                 ledger: ExecutionLedger | None = None,
                 final_response_validator: Callable | None = None):
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError("agent_id is required.")
        if max_model_turns < 1 or max_tool_calls < 0:
            raise ValueError("Execution limits are invalid.")
        self.agent_id = agent_id
        self.gateway = gateway
        self.runtime = runtime
        self.max_model_turns = max_model_turns
        self.max_tool_calls = max_tool_calls
        self.system_prompt = system_prompt
        self.ledger = ledger
        if final_response_validator is not None and not callable(final_response_validator):
            raise ValueError("final_response_validator must be callable.")
        self.final_response_validator = final_response_validator
        self.provider = gateway.provider
        self.model = gateway.model

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        description = step if isinstance(step, str) else step.get("description", step.get("title", step.get("id", "Execute step")))
        tools = []
        for item in self.runtime.registry.discover(self.agent_id):
            tools.append({
                "type": "function",
                "function": {
                    "name": item["name"],
                    "description": item["description"],
                    "parameters": item["input_schema"],
                },
            })
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": (
                f"Task objective: {task['objective']}\n"
                f"Step: {description}\n"
                f"Scope: {json.dumps(task.get('scope', {}), ensure_ascii=False)}\n"
                f"Constraints: {json.dumps(task.get('constraints', []), ensure_ascii=False)}"
            )},
        ]
        calls_used = 0
        evidence = []
        pending_recovery = []
        task_id = task.get("task_id", "direct-execution")
        step_id = step.get("id", "direct-step") if isinstance(step, dict) else "direct-step"
        finalization_only = False
        finalization_start = None
        finalization_reason = None
        for model_turn in range(1, self.max_model_turns + 1):
            response = self.gateway.generate(
                messages, tools=None if finalization_only else (tools or None)
            )
            for recovered in pending_recovery:
                event = self._append_ledger_event(
                    task=task, step_id=step_id, status="completed",
                    tool=recovered["tool"], duration_ms=0,
                    evidence={"phase": "tool_result_returned_to_model",
                              "call_id": recovered["call_id"],
                              "result_sha256": recovered["result_sha256"]},
                    metadata={"phase": "tool_result_returned_to_model",
                              "call_id": recovered["call_id"],
                              "model_turn": model_turn,
                              "tool_event_id": recovered["tool_event_id"]},
                )
                if event:
                    evidence.append({"type": "tool_result_returned_to_model",
                                     "tool": recovered["tool"],
                                     "call_id": recovered["call_id"],
                                     "success": True, **event})
            pending_recovery = []
            if response.provider != "unknown":
                self.provider = response.provider
            if response.model != "unknown":
                self.model = response.model
            if finalization_only:
                valid_final, validation_reason = self._validate_final_response(response.content, task, step, evidence)
                valid_final = valid_final and not response.tool_calls
                event = self._append_ledger_event(
                    task=task, step_id=step_id,
                    status="completed" if valid_final else "failed",
                    tool="model.final_response", duration_ms=0,
                    evidence={
                        "phase": "final_response_retry_result",
                        "content_sha256": hashlib.sha256(
                            response.content.encode("utf-8")
                        ).hexdigest(),
                        "content_nonempty": bool(response.content.strip()),
                        "tool_call_count": len(response.tool_calls),
                        "validation_reason": validation_reason,
                    },
                    metadata={
                        "phase": "final_response_retry_result",
                        "model_turn": model_turn,
                        "retry_start_event_id": (
                            finalization_start.get("event_id") if finalization_start else None
                        ),
                    },
                )
                if event:
                    evidence.append({
                        "type": "final_response_retry",
                        "success": valid_final, **event,
                    })
                if not valid_final:
                    reason = (
                        "unexpected_tool_call_during_finalization"
                        if response.tool_calls else
                        "empty_model_response" if not response.content.strip() else
                        "invalid_final_response"
                    )
                    return {
                        "status": "blocked", "reason": reason,
                        "validation_reason": validation_reason,
                        "output": "", "evidence_refs": evidence,
                        "provider": self.provider, "model": self.model,
                    }
                return {
                    "status": "completed", "output": response.content,
                    "evidence_refs": evidence,
                    "provider": self.provider, "model": self.model,
                }
            if not response.tool_calls:
                valid_final, validation_reason = self._validate_final_response(response.content, task, step, evidence)
                if valid_final:
                    return {
                        "status": "completed", "output": response.content,
                        "evidence_refs": evidence,
                        "provider": self.provider, "model": self.model,
                    }
                if model_turn < self.max_model_turns:
                    finalization_only = True
                    finalization_reason = validation_reason
                    finalization_start = self._append_ledger_event(
                        task=task, step_id=step_id, status="started",
                        tool="model.final_response", duration_ms=0,
                        evidence={"phase": "final_response_retry_started"},
                        metadata={"phase": "final_response_retry_started",
                                  "model_turn": model_turn + 1},
                    )
                    messages.append({
                        "role": "user",
                        "content": (
                            "Your previous final response did not satisfy the report contract "
                            f"({finalization_reason}). Correct it and provide a substantive final "
                            "report based only on the available evidence. Distinguish facts, "
                            "hypotheses, unknowns, findings, and justified recommendations as "
                            "required by the task. Do not merely list tools. Do not call tools."
                        ),
                    })
                    continue
                event = self._append_ledger_event(
                    task=task, step_id=step_id, status="failed",
                    tool="model.final_response", duration_ms=0,
                    evidence={"phase": "invalid_final_response",
                              "content_sha256": hashlib.sha256(
                                  response.content.encode("utf-8")
                              ).hexdigest(),
                              "validation_reason": validation_reason},
                    metadata={"phase": "invalid_final_response",
                              "model_turn": model_turn},
                )
                if event:
                    evidence.append({"type": "final_response_retry",
                                     "success": False, **event})
                return {
                    "status": "blocked",
                    "reason": "empty_model_response" if not response.content.strip() else "invalid_final_response",
                    "validation_reason": validation_reason,
                    "output": "", "evidence_refs": evidence,
                    "provider": self.provider, "model": self.model,
                }
            assistant_calls = []
            tool_messages = []
            for call in response.tool_calls:
                calls_used += 1
                if calls_used > self.max_tool_calls:
                    return {"status": "blocked", "reason": "tool_call_limit_reached",
                            "provider": self.provider, "model": self.model,
                            "evidence_refs": evidence}
                started_at = time.monotonic()
                start_event = self._append_ledger_event(
                    task=task, step_id=step_id, status="started",
                    tool=call.name, duration_ms=0,
                    evidence={"phase": "model_requested_tool",
                              "call_id": call.id, "arguments": call.arguments},
                    metadata={"phase": "model_requested_tool",
                              "call_id": call.id, "model_turn": model_turn,
                              "task_id": task_id, "step_id": step_id,
                              "arguments": call.arguments},
                )
                try:
                    result = self.runtime.invoke(self.agent_id, call.name, call.arguments)
                except ToolApprovalRequired as error:
                    elapsed = int((time.monotonic() - started_at) * 1000)
                    denied_event = self._append_ledger_event(
                        task=task, step_id=step_id, status="denied",
                        tool=call.name, duration_ms=elapsed,
                        evidence={"phase": "tool_denied", "call_id": call.id,
                                  "reason": error.reason, "arguments": call.arguments},
                        metadata={"phase": "tool_denied", "call_id": call.id,
                                  "model_turn": model_turn, "task_id": task_id,
                                  "step_id": step_id,
                                  "start_event_id": start_event.get("event_id") if start_event else None},
                    )
                    if denied_event:
                        evidence.append({"type": "tool_invocation", "tool": call.name,
                                         "call_id": call.id, "success": False,
                                         "status": "denied", **denied_event})
                    return {
                        "status": "blocked",
                        "reason": "approval_required",
                        "output": str(error),
                        "pending_approval": {"tool": error.tool_name, "reason": error.reason,
                                             "arguments": call.arguments},
                        "provider": self.provider, "model": self.model,
                        "evidence_refs": evidence,
                    }
                except ToolError as error:
                    result = {"error": type(error).__name__, "message": str(error)}
                elapsed = int((time.monotonic() - started_at) * 1000)
                succeeded = not (isinstance(result, dict) and "error" in result)
                terminal_event = self._append_ledger_event(
                    task=task, step_id=step_id,
                    status="completed" if succeeded else "failed",
                    tool=call.name, duration_ms=elapsed,
                    evidence={"phase": "tool_execution_result", "call_id": call.id,
                              "arguments": call.arguments, "result": result},
                    metadata={"phase": "tool_execution_result", "call_id": call.id,
                              "model_turn": model_turn, "task_id": task_id,
                              "step_id": step_id,
                              "start_event_id": start_event.get("event_id") if start_event else None},
                )
                entry = {"type": "tool_invocation", "tool": call.name,
                         "call_id": call.id, "success": succeeded,
                         "status": "completed" if succeeded else "failed"}
                if terminal_event:
                    entry.update(terminal_event)
                evidence.append(entry)
                assistant_calls.append({
                    "function": {"name": call.name, "arguments": call.arguments},
                    "id": call.id, "type": "function",
                })
                tool_content = json.dumps(result, ensure_ascii=False, default=str)
                tool_messages.append({
                    "role": "tool", "tool_name": call.name,
                    "content": tool_content,
                })
                pending_recovery.append({
                    "tool": call.name, "call_id": call.id,
                    "result_sha256": hashlib.sha256(tool_content.encode("utf-8")).hexdigest(),
                    "tool_event_id": terminal_event.get("event_id") if terminal_event else None,
                })
            messages.append({"role": "assistant", "content": response.content,
                             "tool_calls": assistant_calls})
            messages.extend(tool_messages)
        return {"status": "blocked", "reason": "model_turn_limit_reached",
                "provider": self.provider, "model": self.model,
                "evidence_refs": evidence}


    def _validate_final_response(self, content, task, step, evidence):
        if not isinstance(content, str) or not content.strip():
            return False, "empty_response"
        if self.final_response_validator is None:
            return True, "not_configured"
        try:
            verdict = self.final_response_validator(content, task, step, evidence)
            if isinstance(verdict, tuple) and len(verdict) == 2:
                accepted, reason = verdict
            else:
                accepted, reason = verdict, "validator_rejected"
            if not isinstance(accepted, bool):
                return False, "invalid_validator_result"
            if accepted:
                return True, "accepted"
            reason = str(reason).strip() if reason is not None else "validator_rejected"
            return False, reason[:160] or "validator_rejected"
        except Exception:
            return False, "validator_error"

    def _append_ledger_event(self, *, task, step_id, status, tool,
                             duration_ms, evidence, metadata):
        if self.ledger is None:
            return None
        event = self.ledger.append(
            namespace="cyber_ia2.agent_tools",
            task=str(task.get("objective", "direct agent execution")),
            status=status, tool=tool, evidence=evidence,
            duration_ms=duration_ms, model=self.model,
            metadata={**metadata, "agent_id": self.agent_id,
                      "provider": self.provider, "step_id": step_id},
        )
        return {"ledger_sequence": event["sequence"],
                "event_id": event["event_id"],
                "event_hash": event["event_hash"],
                "evidence_sha256": event["evidence_sha256"]}


__all__ = ["ToolEnabledAgentExecutor", "AgentExecutorError"]
