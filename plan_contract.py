"""Validated planning contract for proposed multi-agent task DAGs."""
from __future__ import annotations
from collections import defaultdict, deque
from typing import Any
from result_comparator import ResultComparisonError, validate_acceptance

PLAN_SCHEMA = "cyber-ia2-plan-v1"
_RISKS = {"low", "medium", "high", "critical"}
_MODES = {"deterministic", "independent", "multi_source", "human"}

class PlanContractError(ValueError):
    """Invalid or unsafe planner output."""

def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlanContractError(f"{field} must be non-empty text.")
    return value.strip()

def _strings(value: Any, field: str, empty: bool = False) -> list[str]:
    if not isinstance(value, list) or (not empty and not value):
        raise PlanContractError(f"{field} must be a {'possibly empty' if empty else 'non-empty'} list.")
    if any(not isinstance(x, str) or not x.strip() for x in value):
        raise PlanContractError(f"{field} must contain non-empty strings.")
    if len(value) != len(set(value)):
        raise PlanContractError(f"{field} must not contain duplicates.")
    return value

def _inventory(items: Any, field: str) -> set[str]:
    if not isinstance(items, list):
        raise PlanContractError(f"{field} inventory must be a list.")
    found = set()
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise PlanContractError(f"{field}[{i}] must be an object.")
        identifier = _text(item.get("id"), f"{field}[{i}].id")
        if identifier in found:
            raise PlanContractError(f"Duplicate {field} id: {identifier}.")
        found.add(identifier)
        if field == "capabilities":
            refs = item.get("evidence_refs")
            if not isinstance(refs, list) or not refs or any(not isinstance(x, str) or not x.strip() for x in refs):
                raise PlanContractError(f"Capability {identifier} requires evidence_refs.")
    return found

def _validate_dag(tasks: list[dict[str, Any]]) -> None:
    ids = [t["id"] for t in tasks]
    if len(ids) != len(set(ids)):
        raise PlanContractError("Task ids must be unique.")
    known = set(ids)
    indegree = {x: 0 for x in ids}
    children: dict[str, list[str]] = defaultdict(list)
    for task in tasks:
        deps = _strings(task.get("depends_on"), f"{task['id']}.depends_on", True)
        if task["id"] in deps:
            raise PlanContractError(f"Task {task['id']} cannot depend on itself.")
        unknown = set(deps) - known
        if unknown:
            raise PlanContractError(f"Unknown dependencies for {task['id']}: {sorted(unknown)}.")
        indegree[task["id"]] = len(deps)
        for dep in deps:
            children[dep].append(task["id"])
    ready = deque(x for x, n in indegree.items() if n == 0)
    visited = 0
    while ready:
        node = ready.popleft()
        visited += 1
        for child in children[node]:
            indegree[child] -= 1
            if indegree[child] == 0:
                ready.append(child)
    if visited != len(tasks):
        raise PlanContractError("Task dependencies contain a cycle.")

def validate_plan(plan: Any, *, expected_objective: str,
                  available_capabilities: list[dict[str, Any]] | None = None,
                  available_skills: list[dict[str, Any]] | None = None,
                  available_tools: list[str] | None = None) -> dict[str, Any]:
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise PlanContractError("Invalid plan object or schema.")
    if _text(plan.get("objective"), "objective") != _text(expected_objective, "expected_objective"):
        raise PlanContractError("Planner changed the requested objective.")
    capabilities = available_capabilities or []
    skills = available_skills or []
    tools = available_tools or []
    capability_ids = _inventory(capabilities, "capabilities")
    _inventory(skills, "skills")
    if not isinstance(tools, list) or any(not isinstance(x, str) or not x.strip() for x in tools):
        raise PlanContractError("available_tools must contain non-empty names.")
    if len(tools) != len(set(tools)):
        raise PlanContractError("available_tools contains duplicates.")
    validated_skills = {x["id"] for x in skills if x.get("status") == "validated"}

    assessment = plan.get("capability_assessment")
    if not isinstance(assessment, dict):
        raise PlanContractError("capability_assessment must be an object.")
    status = assessment.get("status")
    if status not in {"sufficient", "partial", "insufficient"}:
        raise PlanContractError("Invalid capability assessment status.")
    known = _strings(assessment.get("known_capabilities"), "known_capabilities", True)
    gaps = _strings(assessment.get("knowledge_gaps"), "knowledge_gaps", True)
    selected = _strings(assessment.get("selected_skills"), "selected_skills", True)
    questions = _strings(assessment.get("research_questions"), "research_questions", True)
    if set(known) - capability_ids:
        raise PlanContractError("Planner referenced capabilities absent from trusted inventory.")
    if set(selected) - validated_skills:
        raise PlanContractError("Planner selected a Skill that is not validated.")
    research = assessment.get("research_required")
    if not isinstance(research, bool):
        raise PlanContractError("research_required must be boolean.")
    if gaps and not research:
        raise PlanContractError("Knowledge gaps require research_required=true.")
    if research and not questions:
        raise PlanContractError("Research-required plans need research_questions.")
    if not research and questions:
        raise PlanContractError("research_questions supplied while research_required=false.")
    if status == "sufficient" and (not known or gaps or research):
        raise PlanContractError("Sufficient requires evidenced capabilities and no open gaps.")
    if status == "partial" and not gaps:
        raise PlanContractError("Partial assessment must identify knowledge gaps.")
    if status == "insufficient" and not research:
        raise PlanContractError("Insufficient assessment must activate research.")
    _text(assessment.get("rationale"), "capability_assessment.rationale")

    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise PlanContractError("tasks must be a non-empty list.")
    for i, task in enumerate(tasks):
        p = f"tasks[{i}]"
        if not isinstance(task, dict):
            raise PlanContractError(f"{p} must be an object.")
        _text(task.get("id"), f"{p}.id")
        _text(task.get("objective"), f"{p}.objective")
        _strings(task.get("depends_on"), f"{p}.depends_on", True)
        if not isinstance(task.get("scope"), dict):
            raise PlanContractError(f"{p}.scope must be an object.")
        _strings(task.get("constraints"), f"{p}.constraints", True)
        allowed = _strings(task.get("allowed_tools"), f"{p}.allowed_tools", True)
        if set(allowed) - set(tools):
            raise PlanContractError(f"{p} requests tools outside the supplied allowlist.")
        try:
            validate_acceptance(task.get("acceptance"))
        except ResultComparisonError as error:
            raise PlanContractError(f"{p}.acceptance invalid: {error}") from error
        _strings(task.get("evidence_requirements"), f"{p}.evidence_requirements")
        _strings(task.get("stop_conditions"), f"{p}.stop_conditions")
        attempts, timeout = task.get("max_attempts"), task.get("timeout_seconds")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or not 1 <= attempts <= 10:
            raise PlanContractError(f"{p}.max_attempts must be 1..10.")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 86400:
            raise PlanContractError(f"{p}.timeout_seconds must be 1..86400.")
        if task.get("risk") not in _RISKS:
            raise PlanContractError(f"{p}.risk invalid.")
        verification = task.get("verification")
        if not isinstance(verification, dict) or verification.get("mode") not in _MODES:
            raise PlanContractError(f"{p}.verification is invalid.")
        methods = _strings(verification.get("methods"), f"{p}.verification.methods")
        if verification.get("independent") is not True or len(methods) < 2:
            raise PlanContractError(f"{p} requires two independent verification methods.")
    _validate_dag(tasks)
    return plan

__all__ = ["PLAN_SCHEMA", "PlanContractError", "validate_plan"]
