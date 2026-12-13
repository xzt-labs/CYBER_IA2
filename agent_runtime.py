"""Composition root for Ollama agents and explicitly configured evidence verification."""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Any

from agent_executor import ToolEnabledAgentExecutor
from evidence_sources import EvidenceSourceAdapter, EvidenceSourceRegistry
from execution_ledger import ExecutionLedger
from independent_verifier import IndependentEvidenceVerifier
from network_diagnostics import register_network_diagnostic_tools
from ollama_gateway import OllamaGateway
from task_supervisor import SupervisedStepExecutor
from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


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
    """Build an agent with bounded workspace/Git tools and opt-in network tools."""
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("agent_id is required.")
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
    gateway = OllamaGateway(model, base_url=base_url, timeout=timeout)
    return ToolEnabledAgentExecutor(
        agent_id, gateway, runtime, max_model_turns=max_model_turns,
        max_tool_calls=max_tool_calls, system_prompt=system_prompt,
        ledger=ledger if ledger is not None else ExecutionLedger(ledger_path),
    )


def build_independent_evidence_verifier(
    adapters: Iterable[EvidenceSourceAdapter],
    *,
    min_independent_sources: int = 2,
    claim_assessor: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]] | None = None,
) -> tuple[EvidenceSourceRegistry, IndependentEvidenceVerifier]:
    """Build verification from administrator-configured sources and assessor.

    The model cannot register sources or choose the registry. No semantic assessor
    is installed by default, so a verification-required task stays indeterminate.
    """
    configured = tuple(adapters)
    if not configured:
        raise ValueError("At least one administrator-configured evidence source is required.")
    sources = EvidenceSourceRegistry(configured)
    verifier = IndependentEvidenceVerifier(
        sources.authenticate,
        min_independent_sources=min_independent_sources,
        claim_assessor=claim_assessor,
    )
    return sources, verifier


def build_supervised_ollama_workspace_agent(
    agent_id: str,
    model: str,
    workspace: str | Path,
    *,
    evidence_source_adapters: Iterable[EvidenceSourceAdapter],
    claim_assessor: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]] | None = None,
    min_independent_sources: int = 2,
    max_attempts: int = 3,
    **agent_options,
) -> SupervisedStepExecutor:
    """Compose Ollama execution with mandatory acceptance and evidence supervision.

    Semantic verification remains fail-closed unless an operator supplies a
    separate claim_assessor. Evidence sources are never model-selectable tools.
    """
    sources, verifier = build_independent_evidence_verifier(
        evidence_source_adapters,
        min_independent_sources=min_independent_sources,
        claim_assessor=claim_assessor,
    )
    try:
        agent = build_ollama_workspace_agent(agent_id, model, workspace, **agent_options)
        supervised = SupervisedStepExecutor(
            agent, max_attempts=max_attempts, require_acceptance=True,
            evidence_verifier=verifier,
        )
    except Exception:
        sources.close()
        raise
    supervised.evidence_sources = sources
    supervised.evidence_verifier = verifier
    supervised.agent_executor = agent
    return supervised


__all__ = [
    "build_ollama_workspace_agent",
    "build_independent_evidence_verifier",
    "build_supervised_ollama_workspace_agent",
]
