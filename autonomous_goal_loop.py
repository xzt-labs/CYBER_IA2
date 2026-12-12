"""Bounded autonomous goal-pursuit loop with verification and evidence-led investigation.

A model response is never proof of success. The injected verifier must independently
confirm the success criteria before the controller creates a successful final report.
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from typing import Any, Callable

from execution_ledger import ExecutionLedger
from recovery_checkpoint import (
    RecoveryCheckpointError,
    load_recovery_checkpoint,
    save_recovery_checkpoint,
)

SCHEMA = "cyber-ia2-goal-loop-v1"
TERMINAL = {"succeeded", "blocked", "exhausted"}


class GoalLoopError(RuntimeError):
    """Invalid goal-loop input, callback result, or persisted state."""


def _json_safe(value: Any) -> Any:
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))
    except (TypeError, ValueError) as error:
        raise GoalLoopError("El estado del ciclo contiene datos no serializables.") from error


def _plan_fingerprint(plan: list[dict[str, Any]]) -> str:
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class AutonomousGoalLoop:
    """Plan, act, independently verify, investigate failures, and adapt.

    Required callbacks:
      planner(state, investigation) -> {"plan": [...], "success_criteria": ...}
      executor(state, step) -> {"status": "completed"|"failed"|"blocked", ...}
      verifier(state, success_criteria) -> {"verified": bool, "evidence": ...}
      investigator(state, failed_iteration) -> {"findings": ..., "plan": [...]}

    The verifier must use evidence independent of the planner/executor's claim.
    All limits are hard stops; the controller never runs forever or repeats an
    identical plan indefinitely.
    """

    def __init__(
        self,
        *,
        planner: Callable,
        executor: Callable,
        verifier: Callable,
        investigator: Callable,
        reporter: Callable | None = None,
        ledger: ExecutionLedger | None = None,
        checkpoint_root=None,
        max_iterations: int = 5,
        max_actions: int = 30,
        max_wall_seconds: float = 1800,
    ):
        for name, callback in (
            ("planner", planner), ("executor", executor),
            ("verifier", verifier), ("investigator", investigator),
        ):
            if not callable(callback):
                raise GoalLoopError(f"{name} debe ser una función invocable.")
        if reporter is not None and not callable(reporter):
            raise GoalLoopError("reporter debe ser invocable.")
        if isinstance(max_iterations, bool) or not isinstance(max_iterations, int) or max_iterations < 1:
            raise GoalLoopError("max_iterations debe ser un entero positivo.")
        if isinstance(max_actions, bool) or not isinstance(max_actions, int) or max_actions < 1:
            raise GoalLoopError("max_actions debe ser un entero positivo.")
        if isinstance(max_wall_seconds, bool) or not isinstance(max_wall_seconds, (int, float)) or max_wall_seconds <= 0:
            raise GoalLoopError("max_wall_seconds debe ser positivo.")
        self.planner = planner
        self.executor = executor
        self.verifier = verifier
        self.investigator = investigator
        self.reporter = reporter
        self.ledger = ledger
        self.checkpoint_root = checkpoint_root
        self.max_iterations = max_iterations
        self.max_actions = max_actions
        self.max_wall_seconds = float(max_wall_seconds)

    def start(self, task_id: str, objective: str, *, success_criteria: Any,
              scope=None, constraints=None, context=None) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip():
            raise GoalLoopError("task_id es obligatorio.")
        if not isinstance(objective, str) or not objective.strip():
            raise GoalLoopError("objective es obligatorio.")
        if success_criteria is None or success_criteria == "" or success_criteria == [] or success_criteria == {}:
            raise GoalLoopError("success_criteria debe definir cómo se demuestra el éxito.")
        state = {
            "schema": SCHEMA, "task_id": task_id, "objective": objective.strip(),
            "success_criteria": _json_safe(success_criteria),
            "scope": _json_safe(scope or {}), "constraints": _json_safe(constraints or []),
            "context": _json_safe(context or {}), "status": "running",
            "phase": "planning", "iteration": 0, "action_count": 0,
            "plan": [], "plan_fingerprints": [], "iterations": [],
            "investigations": [], "verification": None, "final_report": None,
            "stop_reason": None, "started_monotonic": time.monotonic(),
        }
        self._checkpoint(state)
        return self._run(state)

    def resume(self, task_id: str) -> dict[str, Any]:
        try:
            restored = load_recovery_checkpoint(task_id, root=self.checkpoint_root)
        except RecoveryCheckpointError as error:
            raise GoalLoopError(f"No se puede reanudar {task_id}: checkpoint inválido o ausente.") from error
        state = restored["payload"].get("context", {}).get("goal_loop")
        if not isinstance(state, dict) or state.get("schema") != SCHEMA:
            raise GoalLoopError("El checkpoint no contiene un ciclo de objetivos compatible.")
        state = copy.deepcopy(state)
        if state.get("status") in TERMINAL:
            if state.get("status") == "blocked" and state.get("inflight_step"):
                return state
            raise GoalLoopError("El ciclo ya alcanzó un estado terminal.")
        # A process crash during an action leaves its result uncertain. Never replay it.
        if state.get("inflight_step"):
            state["status"] = "blocked"
            state["phase"] = "reconciliation_required"
            state["stop_reason"] = "inflight_action_requires_reconciliation"
            self._record(state, "blocked", "goal_loop.resume", {
                "reason": state["stop_reason"], "step": state.get("inflight_step"),
            })
            self._checkpoint(state)
            return state
        state["started_monotonic"] = time.monotonic()
        return self._run(state)

    def _checkpoint(self, state):
        safe = {key: value for key, value in state.items() if key != "started_monotonic"}
        payload = {
            "task_id": state["task_id"], "objective": state["objective"],
            "context": {"goal_loop": _json_safe(safe)},
            "messages": [], "plan": {"items": state.get("plan", [])},
            "decisions": {"items": state.get("investigations", [])},
            "files": [], "results": {
                "iterations": state.get("iterations", []),
                "verification": state.get("verification"),
                "final_report": state.get("final_report"),
            },
            "pending": [state.get("phase", "unknown")] if state.get("status") == "running" else [],
            "metadata": {"schema": SCHEMA, "status": state.get("status"),
                         "iteration": state.get("iteration"),
                         "action_count": state.get("action_count")},
        }
        return save_recovery_checkpoint(state["task_id"], payload, root=self.checkpoint_root)

    def _record(self, state, status, tool, evidence):
        if self.ledger is None:
            return
        # The ledger stores execution lifecycle states, while the goal loop has
        # richer terminal states. Preserve the latter as metadata instead of
        # passing unsupported values into the ledger's strict status contract.
        if status in {"blocked", "exhausted"}:
            ledger_status = (
                "timeout"
                if status == "exhausted" and state.get("stop_reason") == "wall_time_limit"
                else "failed"
            )
        else:
            ledger_status = status
        self.ledger.append(
            namespace="cyber_ia2.goal_loop", task=state["objective"],
            status=ledger_status, tool=tool, evidence=_json_safe(evidence),
            duration_ms=0, model="goal-loop-controller",
            metadata={"task_id": state["task_id"], "iteration": state["iteration"],
                      "phase": state["phase"], "goal_status": status,
                      "stop_reason": state.get("stop_reason")},
        )

    def _expired(self, state):
        return time.monotonic() - state["started_monotonic"] >= self.max_wall_seconds

    def _stop(self, state, status, reason):
        state["status"] = status
        state["stop_reason"] = reason
        state["phase"] = "stopped"
        self._record(state, status, "goal_loop.stop", {"reason": reason})
        self._checkpoint(state)
        return state

    def _run(self, state):
        while state["status"] == "running":
            if self._expired(state):
                return self._stop(state, "exhausted", "wall_time_limit")
            if not state["plan"]:
                if state["iteration"] >= self.max_iterations:
                    return self._stop(state, "exhausted", "iteration_limit")
                state["phase"] = "planning"
                self._checkpoint(state)
                try:
                    proposal = self.planner(copy.deepcopy(state), copy.deepcopy(
                        state["investigations"][-1] if state["investigations"] else None
                    ))
                    if not isinstance(proposal, dict) or not isinstance(proposal.get("plan"), list) or not proposal["plan"]:
                        raise GoalLoopError("El planificador no produjo un plan ejecutable.")
                    plan = _json_safe(proposal["plan"])
                    if any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                           or not item["id"].strip() for item in plan):
                        raise GoalLoopError("Cada paso del plan debe tener un id no vacío.")
                    ids = [item["id"] for item in plan]
                    if len(ids) != len(set(ids)):
                        raise GoalLoopError("El plan contiene IDs duplicados.")
                    fingerprint = _plan_fingerprint(plan)
                    if fingerprint in state["plan_fingerprints"]:
                        return self._stop(state, "exhausted", "investigation_repeated_identical_plan")
                    state["plan"] = plan
                    state["plan_fingerprints"].append(fingerprint)
                    if proposal.get("success_criteria") is not None:
                        state["success_criteria"] = _json_safe(proposal["success_criteria"])
                    state["iteration"] += 1
                    state["iterations"].append({
                        "iteration": state["iteration"], "plan": plan,
                        "actions": [], "verification": None,
                    })
                    self._record(state, "started", "goal_loop.plan", {
                        "plan": plan, "plan_sha256": fingerprint,
                    })
                    self._checkpoint(state)
                except Exception as error:
                    return self._stop(state, "blocked", f"planning_failed:{type(error).__name__}")

            iteration = state["iterations"][-1]
            for step in state["plan"]:
                if any(item.get("step_id") == step["id"] for item in iteration["actions"]):
                    continue
                if state["action_count"] >= self.max_actions:
                    return self._stop(state, "exhausted", "action_limit")
                if self._expired(state):
                    return self._stop(state, "exhausted", "wall_time_limit")
                state["phase"] = "action_inflight"
                state["inflight_step"] = step["id"]
                self._checkpoint(state)
                try:
                    result = self.executor(copy.deepcopy(state), copy.deepcopy(step))
                    if not isinstance(result, dict) or result.get("status") not in {"completed", "failed", "blocked"}:
                        raise GoalLoopError("El ejecutor debe devolver completed, failed o blocked.")
                    result = _json_safe(result)
                except Exception as error:
                    result = {"status": "failed", "error_type": type(error).__name__,
                              "error": str(error)}
                state["action_count"] += 1
                state.pop("inflight_step", None)
                action = {"step_id": step["id"], "result": result}
                iteration["actions"].append(action)
                self._record(state, result["status"], "goal_loop.execute", action)
                self._checkpoint(state)
                if result["status"] == "blocked":
                    return self._stop(state, "blocked", result.get("reason", "action_blocked"))

            state["phase"] = "verification"
            self._checkpoint(state)
            try:
                verdict = self.verifier(copy.deepcopy(state), copy.deepcopy(state["success_criteria"]))
            except Exception as error:
                verdict = {"verified": False, "reason": f"verifier_error:{type(error).__name__}",
                           "evidence": {"error": str(error)}}
            if not isinstance(verdict, dict) or not isinstance(verdict.get("verified"), bool):
                return self._stop(state, "blocked", "verifier_returned_invalid_result")
            if not isinstance(verdict.get("verifier_id"), str) or not verdict["verifier_id"].strip():
                return self._stop(state, "blocked", "verifier_identity_missing")
            if not verdict.get("evidence"):
                return self._stop(state, "blocked", "verifier_did_not_supply_evidence")
            iteration["verification"] = _json_safe(verdict)
            state["verification"] = _json_safe(verdict)
            self._record(state, "completed" if verdict["verified"] else "failed",
                         "goal_loop.verify", verdict)
            self._checkpoint(state)

            if verdict["verified"]:
                state["phase"] = "reporting"
                report_context = {
                    "objective": state["objective"],
                    "success_criteria": state["success_criteria"],
                    "verification": state["verification"],
                    "iterations": state["iterations"],
                    "investigations": state["investigations"],
                    "action_count": state["action_count"],
                }
                if self.reporter is not None:
                    try:
                        report = self.reporter(copy.deepcopy(report_context))
                        if not isinstance(report, (str, dict)) or not report:
                            raise GoalLoopError("El generador de informe devolvió un resultado vacío.")
                        state["final_report"] = _json_safe(report)
                    except Exception as error:
                        state["final_report"] = {
                            "objective": state["objective"],
                            "verified": True, "verification": state["verification"],
                            "report_generation_error": type(error).__name__,
                            "evidence": state["iterations"],
                        }
                else:
                    state["final_report"] = {
                        "objective": state["objective"], "verified": True,
                        "success_criteria": state["success_criteria"],
                        "verification": state["verification"],
                        "iterations": state["iterations"],
                        "investigations": state["investigations"],
                        "action_count": state["action_count"],
                    }
                state["status"] = "succeeded"
                state["phase"] = "finished"
                state["stop_reason"] = "independently_verified"
                self._record(state, "completed", "goal_loop.final_report", {
                    "report_sha256": hashlib.sha256(
                        json.dumps(state["final_report"], sort_keys=True, default=str).encode()
                    ).hexdigest(),
                })
                self._checkpoint(state)
                return state

            state["phase"] = "investigation"
            self._checkpoint(state)
            failed_iteration = copy.deepcopy(iteration)
            try:
                investigation = self.investigator(copy.deepcopy(state), failed_iteration)
            except Exception as error:
                return self._stop(state, "blocked", f"investigation_failed:{type(error).__name__}")
            if not isinstance(investigation, dict) or not investigation.get("findings"):
                return self._stop(state, "blocked", "investigation_produced_no_findings")
            investigation = _json_safe(investigation)
            state["investigations"].append(investigation)
            proposed = investigation.get("plan")
            if not isinstance(proposed, list) or not proposed:
                return self._stop(state, "blocked", "investigation_did_not_propose_next_plan")
            if state["iteration"] >= self.max_iterations:
                return self._stop(state, "exhausted", "iteration_limit")
            proposed = _json_safe(proposed)
            if any(not isinstance(item, dict) or not isinstance(item.get("id"), str)
                   or not item["id"].strip() for item in proposed):
                return self._stop(state, "blocked", "investigation_proposed_invalid_plan")
            proposed_ids = [item["id"] for item in proposed]
            if len(proposed_ids) != len(set(proposed_ids)):
                return self._stop(state, "blocked", "investigation_proposed_duplicate_step_ids")
            fingerprint = _plan_fingerprint(proposed)
            if fingerprint in state["plan_fingerprints"]:
                return self._stop(state, "exhausted", "investigation_repeated_identical_plan")
            state["plan_fingerprints"].append(fingerprint)
            state["iteration"] += 1
            state["plan"] = proposed
            state["iterations"].append({
                "iteration": state["iteration"], "plan": proposed,
                "actions": [], "verification": None,
            })
            self._record(state, "started", "goal_loop.investigate", {
                "investigation": investigation, "next_plan": proposed,
                "plan_sha256": fingerprint,
            })
            self._checkpoint(state)

        return state


__all__ = ["AutonomousGoalLoop", "GoalLoopError"]
