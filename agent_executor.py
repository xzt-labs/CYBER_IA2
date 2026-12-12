"""Agent StepExecutor joining a model gateway to policy-governed tools."""
from __future__ import annotations

import json
from typing import Any

from model_gateway import ModelGateway
from task_orchestrator import StepExecutor
from tool_runtime import ToolApprovalRequired, ToolError, ToolRuntime


class AgentExecutorError(RuntimeError):
    pass


class ToolEnabledAgentExecutor(StepExecutor):
    """Run one task step, exposing only tools authorized for the configured agent."""

    def __init__(self, agent_id: str, gateway: ModelGateway, runtime: ToolRuntime, *,
                 max_model_turns: int = 6, max_tool_calls: int = 12,
                 system_prompt: str = "You are a task execution agent. Use only the supplied tools."):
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
                f"Task objective: {task['objective']}\\n"
                f"Step: {description}\\n"
                f"Scope: {json.dumps(task.get('scope', {}), ensure_ascii=False)}\\n"
                f"Constraints: {json.dumps(task.get('constraints', []), ensure_ascii=False)}"
            )},
        ]
        calls_used = 0
        evidence = []
        for _ in range(self.max_model_turns):
            response = self.gateway.generate(messages, tools=tools or None)
            if response.provider != "unknown":
                self.provider = response.provider
            if response.model != "unknown":
                self.model = response.model
            if not response.tool_calls:
                return {
                    "status": "completed", "output": response.content,
                    "evidence_refs": evidence,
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
                try:
                    result = self.runtime.invoke(self.agent_id, call.name, call.arguments)
                except ToolApprovalRequired as error:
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
                evidence.append({"type": "tool_invocation", "tool": call.name,
                                 "call_id": call.id, "success": "error" not in result
                                 if isinstance(result, dict) else True})
                assistant_calls.append({
                    "function": {"name": call.name, "arguments": call.arguments},
                    "id": call.id, "type": "function",
                })
                tool_messages.append({
                    "role": "tool", "tool_name": call.name,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })
            messages.append({"role": "assistant", "content": response.content,
                             "tool_calls": assistant_calls})
            messages.extend(tool_messages)
        return {"status": "blocked", "reason": "model_turn_limit_reached",
                "provider": self.provider, "model": self.model,
                "evidence_refs": evidence}


__all__ = ["ToolEnabledAgentExecutor", "AgentExecutorError"]
