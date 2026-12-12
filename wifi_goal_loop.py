"""Read-only Wi-Fi diagnostic goal loop and its local Ollama composition."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from agent_executor import ToolEnabledAgentExecutor
from execution_ledger import ExecutionLedger
from goal_loop_runtime import build_agent_goal_loop
from ollama_gateway import OllamaGateway
from report_contracts import validate_wifi_diagnostic_report
from tool_runtime import ToolRegistry, ToolRuntime
from wifi_tools import collect_wifi_snapshot, register_wifi_tools


WIFI_READ_ONLY_TOOLS = (
    "wifi.scan", "wifi.interfaces", "wifi.current_link",
    "network.addresses", "network.routes", "network.dns",
)

WIFI_SUCCESS_CRITERIA = {
    "required_observations": [
        "wireless_interfaces", "current_link", "ip_addresses",
        "routes", "dns_configuration",
    ],
    "verification": (
        "Un sondeo independiente debe obtener cada observación del host real "
        "durante esta ejecución y adjuntar evidencia de origen. Los datos "
        "ausentes deben permanecer explícitamente desconocidos."
    ),
    "diagnostic_standard": (
        "El informe debe distinguir hechos observados, hallazgos, hipótesis, "
        "incertidumbres y recomendaciones. No inferir Internet a partir del "
        "estado del enlace, IP, rutas o DNS por sí solos."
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
    """Compose role-separated agents around a mandatory independent verifier."""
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
        planning_agent=planning_agent, action_agent=action_agent,
        investigation_agent=investigation_agent, verifier=verifier,
        reporting_agent=reporting_agent, ledger=ledger,
        checkpoint_root=checkpoint_root, max_iterations=max_iterations,
        max_actions=max_actions, max_wall_seconds=max_wall_seconds,
    )


def _ollama_role_agent(
    agent_id: str, model: str, *, base_url: str, timeout: float,
    ledger: ExecutionLedger, with_wifi_tools: bool, reporting: bool = False,
):
    registry = ToolRegistry()
    if with_wifi_tools:
        register_wifi_tools(registry, agent_id)
    prompt = (
        "Eres un componente especializado de CYBER_IA2. Responde en español. "
        "Usa exclusivamente las herramientas suministradas y respeta el alcance "
        "de solo lectura. No afirmes observaciones que no estén en sus resultados."
    )
    if reporting:
        prompt += (
            " Redacta un informe técnico completo, separando hechos, hallazgos, "
            "incertidumbres y recomendaciones. No inventes mediciones."
        )
    return ToolEnabledAgentExecutor(
        agent_id, OllamaGateway(model, base_url=base_url, timeout=timeout),
        ToolRuntime(registry), max_model_turns=5, max_tool_calls=12,
        system_prompt=prompt, ledger=ledger,
        final_response_validator=validate_wifi_diagnostic_report if reporting else None,
    )


def build_ollama_wifi_goal_loop(
    model: str,
    *,
    base_url: str = "http://127.0.0.1:11434",
    timeout: float = 180,
    interface: str | None = None,
    ledger_path: str | Path | None = None,
    checkpoint_root: str | Path | None = None,
    max_iterations: int = 4,
    max_actions: int = 18,
    max_wall_seconds: float = 900,
):
    """Build four real Ollama roles and a direct, non-LLM host-state verifier.

    Planner and reporter receive no tools. Executor and investigator receive
    only the six fixed, read-only Wi-Fi/network observation tools. All roles
    use the same model name so small local systems do not need four models
    resident in memory simultaneously.
    """
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Debes indicar el modelo Ollama.")
    if interface is not None and (
        not isinstance(interface, str) or not interface or len(interface) > 15
        or not all(char.isalnum() or char in "_.:-" for char in interface)
    ):
        raise ValueError("Nombre de interfaz Wi-Fi inválido.")
    ledger = ExecutionLedger(ledger_path)
    planner = _ollama_role_agent(
        "wifi-planner", model, base_url=base_url, timeout=timeout,
        ledger=ledger, with_wifi_tools=False,
    )
    executor = _ollama_role_agent(
        "wifi-reader", model, base_url=base_url, timeout=timeout,
        ledger=ledger, with_wifi_tools=True,
    )
    investigator = _ollama_role_agent(
        "wifi-investigator", model, base_url=base_url, timeout=timeout,
        ledger=ledger, with_wifi_tools=True,
    )
    reporter = _ollama_role_agent(
        "wifi-reporter", model, base_url=base_url, timeout=timeout,
        ledger=ledger, with_wifi_tools=False, reporting=True,
    )

    def independent_verifier(state, success_criteria):
        snapshot = collect_wifi_snapshot(interface=state.get("scope", {}).get("interface", interface))
        required = success_criteria.get("required_observations", [])
        observed = snapshot.get("observations", {})
        complete = (
            snapshot.get("verified") is True
            and isinstance(required, list)
            and all(key in observed for key in required)
        )
        snapshot["verified"] = complete
        snapshot["evidence"]["required_observations"] = required
        snapshot["evidence"]["complete"] = complete
        return snapshot

    return build_wifi_diagnostic_goal_loop(
        planning_agent=planner, action_agent=executor,
        investigation_agent=investigator, reporting_agent=reporter,
        verifier=independent_verifier, ledger=ledger,
        checkpoint_root=checkpoint_root, max_iterations=max_iterations,
        max_actions=max_actions, max_wall_seconds=max_wall_seconds,
    )


def start_wifi_diagnostic(
    loop, task_id: str, *, objective: str = "Diagnosticar la red Wi-Fi local",
    interface: str | None = None,
):
    """Start a bounded read-only diagnostic; never changes network configuration."""
    scope = {
        "domain": "local_wifi_diagnostics", "interface": interface,
        "allowed_tools": list(WIFI_READ_ONLY_TOOLS), "mode": "read_only",
    }
    constraints = [
        "Solo inspección y diagnóstico; no cambiar configuración ni estado de red.",
        "No desconectar, reconectar, reiniciar interfaces ni modificar rutas o DNS.",
        "No capturar, descifrar ni inspeccionar tráfico o credenciales.",
        "No escanear redes ajenas ni ejecutar acciones contra otros dispositivos.",
        "wifi.scan solo consulta la caché de NetworkManager; no fuerza un nuevo escaneo.",
        "No inferir conectividad a Internet a partir de una asociación Wi-Fi activa.",
        "Si falta evidencia, declararla desconocida y proponer una comprobación segura.",
        "Respetar los permisos reales de ToolRuntime; el prompt no concede permisos.",
    ]
    return loop.start(
        task_id, objective, success_criteria=WIFI_SUCCESS_CRITERIA,
        scope=scope, constraints=constraints,
    )


__all__ = [
    "WIFI_READ_ONLY_TOOLS", "WIFI_SUCCESS_CRITERIA",
    "build_wifi_diagnostic_goal_loop", "build_ollama_wifi_goal_loop",
    "start_wifi_diagnostic",
]
