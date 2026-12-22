"""Composition roots for provider-neutral workspace agents and Ollama agents."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

from agent_executor import ToolEnabledAgentExecutor
from execution_ledger import ExecutionLedger
from model_gateway import ModelGateway
from network_diagnostics import register_network_diagnostic_tools
from ollama_gateway import OllamaGateway
from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


def build_workspace_agent(
    agent_id: str,
    gateway: ModelGateway,
    workspace: str | Path,
    *,
    allowed_tool_agents: Iterable[str] | None = None,
    include_network_diagnostics: bool = False,
    include_external_network_probes: bool = False,
    max_model_turns: int = 6,
    max_tool_calls: int = 12,
    system_prompt: str = "You are a task execution agent. Use only the supplied tools.",
    ledger: ExecutionLedger | None = None,
    ledger_path: str | Path | None = None,
) -> ToolEnabledAgentExecutor:
    """Build a provider-neutral agent with bounded local tools.

    The gateway only supplies model responses. All tool execution remains
    governed by the same per-agent ToolRuntime and registry policy.
    """
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("agent_id is required.")
    if not callable(getattr(gateway, "generate", None)):
        raise ValueError("gateway must implement generate().")
    if not isinstance(getattr(gateway, "provider", None), str) or not gateway.provider.strip():
        raise ValueError("gateway.provider is required.")
    if not isinstance(getattr(gateway, "model", None), str) or not gateway.model.strip():
        raise ValueError("gateway.model is required.")

    authorized = set(allowed_tool_agents or {agent_id})
    if agent_id not in authorized:
        raise ValueError("The designated agent must be included in allowed_tool_agents.")
    registry = ToolRegistry()
    register_workspace_tools(registry, workspace, authorized)
    if include_network_diagnostics or include_external_network_probes:
        register_network_diagnostic_tools(
            registry, authorized,
            include_external_probes=include_external_network_probes,
        )
    runtime = ToolRuntime(registry)
    return ToolEnabledAgentExecutor(
        agent_id, gateway, runtime, max_model_turns=max_model_turns,
        max_tool_calls=max_tool_calls, system_prompt=system_prompt,
        ledger=ledger if ledger is not None else ExecutionLedger(ledger_path),
    )


def build_ollama_workspace_agent(
    agent_id: str,
    model: str,
    workspace: str | Path,
    *,
    allowed_tool_agents: Iterable[str] | None = None,
    include_network_diagnostics: bool = False,
    include_external_network_probes: bool = False,
    base_url: str = "http://127.0.0.1:11434",
    timeout: float = 120.0,
    max_model_turns: int = 6,
    max_tool_calls: int = 12,
    system_prompt: str = "You are a task execution agent. Use only the supplied tools.",
    ledger: ExecutionLedger | None = None,
    ledger_path: str | Path | None = None,
) -> ToolEnabledAgentExecutor:
    """Build an Ollama-backed agent, preserving the original public interface."""
    gateway = OllamaGateway(model, base_url=base_url, timeout=timeout)
    return build_workspace_agent(
        agent_id, gateway, workspace,
        allowed_tool_agents=allowed_tool_agents,
        include_network_diagnostics=include_network_diagnostics,
        include_external_network_probes=include_external_network_probes,
        max_model_turns=max_model_turns,
        max_tool_calls=max_tool_calls,
        system_prompt=system_prompt,
        ledger=ledger,
        ledger_path=ledger_path,
    )


__all__ = ["build_workspace_agent", "build_ollama_workspace_agent"]
