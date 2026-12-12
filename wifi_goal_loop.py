"""Wi-Fi diagnostic composition for the bounded autonomous goal loop.

This module deliberately does not create ambient network access. Callers must
supply role-specific agents with explicitly registered, least-privilege tools
and an independent verifier that queries the live host/network state.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from goal_loop_runtime import build_agent_goal_loop


WIFI_READ_ONLY_TOOLS = (
    "wifi.scan",
    "wifi.interfaces",
    "wifi.current_link",
    "network.addresses",
    "network.routes",
    "network.dns",
)

WIFI_SUCCESS_CRITERIA = {
    "required_observations": [
        "wireless_interfaces",
        "current_link",
        "ip_addresses",
        "routes",
        "dns_configuration",
    ],
    "verification": (
        "An independent verifier must confirm that every required observation "
        "was obtained from the live host during this run and attach source "
        "evidence. Missing observations must remain explicitly unknown."
    ),
    "diagnostic_standard": (
        "The report must distinguish observed facts, findings, hypotheses, "
        "unknowns, and recommendations. Do not infer Internet connectivity "
        "from link state, IP configuration, routes, or DNS configuration alone."
    ),
}


def build_wifi_diagnostic_goal_loop(
    *,
    planning_agent,
    action_agent,
    investigation_agent,
    verifier: Callable,
    reporting_agent=None,
    ledger=None,
    checkpoint_root: str | Path | None = None,
    max_iterations: int = 4,
    max_actions: int = 18,
    max_wall_seconds: float = 900,
):
    """Build a read-only Wi-Fi diagnostic loop from preconfigured role agents.

    The three model agents must have distinct agent IDs when they expose one.
    Their ToolRuntime registries must grant only the read-only Wi-Fi tools listed
    in WIFI_READ_ONLY_TOOLS (plus narrowly scoped read-only research tools).
    The verifier is external to the model agents and must independently inspect
    live state; a model-generated claim is not verification.
    """
    if not callable(verifier):
        raise ValueError("Se requiere un verificador Wi-Fi independiente.")

    agents = {
        "planning": planning_agent,
        "action": action_agent,
        "investigation": investigation_agent,
    }
    identities = []
    for role, agent in agents.items():
        if not callable(getattr(agent, "execute", None)):
            raise ValueError(f"Falta el agente Wi-Fi de la fase {role}.")
        identity = getattr(agent, "agent_id", None)
        if identity is not None:
            identities.append(identity)
    if len(identities) != len(set(identities)):
        raise ValueError(
            "Los agentes de planificación, acción e investigación deben "
            "tener agent_id distintos para separar sus permisos."
        )

    return build_agent_goal_loop(
        planning_agent=planning_agent,
        action_agent=action_agent,
        investigation_agent=investigation_agent,
        verifier=verifier,
        reporting_agent=reporting_agent,
        ledger=ledger,
        checkpoint_root=checkpoint_root,
        max_iterations=max_iterations,
        max_actions=max_actions,
        max_wall_seconds=max_wall_seconds,
    )


def start_wifi_diagnostic(loop, task_id: str, *, objective: str = "Diagnosticar la red Wi-Fi local",
                          interface: str | None = None):
    """Start a bounded read-only diagnostic; never changes network configuration."""
    scope = {
        "domain": "local_wifi_diagnostics",
        "interface": interface,
        "allowed_tools": list(WIFI_READ_ONLY_TOOLS),
        "mode": "read_only",
    }
    constraints = [
        "Solo inspección y diagnóstico; no cambiar configuración ni estado de red.",
        "No desconectar, reconectar, reiniciar interfaces ni modificar rutas o DNS.",
        "No capturar, descifrar ni inspeccionar tráfico o credenciales.",
        "No escanear redes ajenas ni ejecutar acciones contra otros dispositivos.",
        "No inferir conectividad a Internet a partir de una asociación Wi-Fi activa.",
        "Si falta evidencia, declararla desconocida y proponer una comprobación segura.",
        "Respetar los permisos reales de ToolRuntime; el prompt no concede permisos.",
    ]
    return loop.start(
        task_id,
        objective,
        success_criteria=WIFI_SUCCESS_CRITERIA,
        scope=scope,
        constraints=constraints,
    )


__all__ = [
    "WIFI_READ_ONLY_TOOLS",
    "WIFI_SUCCESS_CRITERIA",
    "build_wifi_diagnostic_goal_loop",
    "start_wifi_diagnostic",
]
