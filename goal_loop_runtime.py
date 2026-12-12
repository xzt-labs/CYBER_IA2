"""Adapters connecting the autonomous goal loop to tool-enabled model agents."""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from autonomous_goal_loop import AutonomousGoalLoop, GoalLoopError


def _agent_task(state: dict[str, Any], phase: str) -> dict[str, Any]:
    return {
        "task_id": state["task_id"],
        "objective": state["objective"],
        "scope": state.get("scope", {}),
        "constraints": state.get("constraints", []),
        "context": {
            "goal_loop_phase": phase,
            "success_criteria": state.get("success_criteria"),
            "previous_iterations": state.get("iterations", []),
            "investigations": state.get("investigations", []),
            "latest_verification": state.get("verification"),
        },
    }


def _invoke(agent, state, step_id: str, instruction: str, phase: str) -> dict[str, Any]:
    if agent is None or not callable(getattr(agent, "execute", None)):
        raise GoalLoopError(f"El agente de fase {phase} no implementa execute(task, step).")
    result = agent.execute(
        _agent_task(state, phase),
        {"id": step_id, "description": instruction},
    )
    if not isinstance(result, dict) or result.get("status") != "completed":
        status = result.get("status") if isinstance(result, dict) else "invalid_result"
        raise GoalLoopError(f"El agente de fase {phase} no completó: {status}.")
    output = result.get("output")
    if not isinstance(output, str) or not output.strip():
        raise GoalLoopError(f"El agente de fase {phase} devolvió una respuesta vacía.")
    return result


def _parse_json_output(output: str, phase: str) -> dict[str, Any]:
    text = output.strip()
    if text.startswith("```"):
        text = re.sub(r"^\`\`\`(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*\`\`\`$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise GoalLoopError(f"El agente {phase} no devolvió JSON válido.") from error
    if not isinstance(parsed, dict):
        raise GoalLoopError(f"La respuesta de {phase} debe ser un objeto JSON.")
    return parsed


def build_agent_goal_loop(
    *,
    planning_agent,
    action_agent,
    investigation_agent,
    verifier: Callable,
    reporting_agent=None,
    ledger=None,
    checkpoint_root=None,
    max_iterations: int = 5,
    max_actions: int = 30,
    max_wall_seconds: float = 1800,
) -> AutonomousGoalLoop:
    """Compose role-separated model agents around a mandatory independent verifier.

    Planning and investigation agents may use their authorized read/research tools.
    The action agent may execute only the tools granted by its ToolRuntime policies.
    The verifier is intentionally not an LLM completion: it must inspect the actual
    target state and return independently sourced evidence.
    """
    if not callable(verifier):
        raise GoalLoopError("Se requiere un verificador independiente.")
    for role, agent in (
        ("planning", planning_agent), ("action", action_agent),
        ("investigation", investigation_agent),
    ):
        if not callable(getattr(agent, "execute", None)):
            raise GoalLoopError(f"Falta un agente ejecutor para la fase {role}.")

    def planner(state, previous_investigation):
        instruction = (
            "PREPARACIÓN DEL OBJETIVO. Analiza el objetivo, criterios de éxito, "
            "alcance, restricciones, historial y evidencias. Usa herramientas de "
            "investigación autorizadas si hacen falta. Diseña pasos concretos, "
            "ordenados, observables y ejecutables. Devuelve SOLO JSON con esta forma: "
            '{"plan":[{"id":"paso_unico","description":"acción concreta",'
            '"expected_result":"resultado observable"}],'
            '"success_criteria":<criterios si necesitas precisarlos>}. '
            "No declares que el objetivo ya se consiguió."
        )
        result = _invoke(
            planning_agent, state, f"goal-plan-{state['iteration'] + 1}",
            instruction, "planning",
        )
        proposal = _parse_json_output(result["output"], "planning")
        proposal["planning_evidence_refs"] = result.get("evidence_refs", [])
        return proposal

    def execute(state, step):
        instruction = (
            f"Ejecuta este paso del objetivo: {json.dumps(step, ensure_ascii=False)}. "
            "Usa únicamente herramientas autorizadas y respeta todas las restricciones. "
            "No afirmes éxito sin evidencia. Devuelve un resultado concreto y sus "
            "evidencias; si necesitas aprobación o falta una precondición, bloquea."
        )
        result = action_agent.execute(
            _agent_task(state, "execution"),
            {"id": step["id"], "description": instruction},
        )
        if not isinstance(result, dict):
            return {"status": "failed", "error": "invalid_agent_result"}
        return result

    def investigate(state, failed_iteration):
        instruction = (
            "INVESTIGACIÓN DE FALLO. El intento no alcanzó los criterios de éxito. "
            "Examina resultados de herramientas, errores, evidencias y verificación. "
            "Determina: qué falló, qué no se hizo, qué falta saber, hipótesis, "
            "alternativas y qué investigación adicional se necesita. Usa herramientas "
            "de lectura/investigación autorizadas. Propón un plan distinto y verificable. "
            "Devuelve SOLO JSON con esta forma: "
            '{"findings":[{"type":"failure|unknown|hypothesis|research",'
            '"detail":"explicación", "evidence_refs":[]}],'
            '"plan":[{"id":"nuevo_paso","description":"acción revisada",'
            '"expected_result":"resultado observable"}]}. '
            "No repitas ciegamente el plan anterior."
        )
        result = _invoke(
            investigation_agent, state,
            f"goal-investigate-{state['iteration']}",
            instruction + "\nIntento fallido:\n" +
            json.dumps(failed_iteration, ensure_ascii=False, default=str),
            "investigation",
        )
        findings = _parse_json_output(result["output"], "investigation")
        findings["investigation_evidence_refs"] = result.get("evidence_refs", [])
        return findings

    def report(report_context):
        if reporting_agent is None:
            return report_context
        state = {
            "task_id": "goal-final-report",
            "objective": report_context["objective"],
            "scope": {}, "constraints": [], "success_criteria": report_context["success_criteria"],
            "iterations": report_context["iterations"],
            "investigations": report_context["investigations"],
            "verification": report_context["verification"],
        }
        result = _invoke(
            reporting_agent, state, "goal-final-report",
            "Genera un informe final en Markdown basado exclusivamente en el historial "
            "y la verificación independiente suministrados. Incluye objetivo, criterios, "
            "acciones realizadas, fallos y correcciones, investigación, evidencias, "
            "resultado verificado, limitaciones y recomendaciones. No inventes datos.\n" +
            json.dumps(report_context, ensure_ascii=False, default=str),
            "reporting",
        )
        return result["output"]

    return AutonomousGoalLoop(
        planner=planner, executor=execute, verifier=verifier,
        investigator=investigate, reporter=report if reporting_agent is not None else None,
        ledger=ledger, checkpoint_root=checkpoint_root,
        max_iterations=max_iterations, max_actions=max_actions,
        max_wall_seconds=max_wall_seconds,
    )


__all__ = ["build_agent_goal_loop"]
