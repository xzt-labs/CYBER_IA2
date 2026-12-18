"""Bridge supervised task outcomes into the append-only experience history."""
from __future__ import annotations

from experience_recorder import record_task_event


def record_iteration_experience(*, ledger, task, steps, result, iteration: int) -> int:
    """Append one structured experience event per planned step.

    Only steps that passed deterministic acceptance and independent evidence
    verification are recorded as completed. This records history; it does not
    mutate a skill, train a model, or promote a playbook.
    """
    if ledger is None:
        return 0
    results = result.get("results", {})
    if not isinstance(results, dict):
        raise ValueError("task results must be an object")
    recorded = 0
    for step in steps:
        step_id = step["id"]
        step_result = results.get(step_id, {})
        if not isinstance(step_result, dict):
            step_result = {}
        supervision = step_result.get("supervision", {})
        if not isinstance(supervision, dict):
            supervision = {}
        attempts = supervision.get("attempts", [])
        if not isinstance(attempts, list):
            attempts = []
        verification = supervision.get("verification", {})
        if not isinstance(verification, dict):
            verification = {}
        acceptance = supervision.get("acceptance", {})
        if not isinstance(acceptance, dict):
            acceptance = {}
        checks = acceptance.get("checks", [])
        if not isinstance(checks, list):
            checks = []
        passed = (
            supervision.get("status") == "passed"
            and verification.get("status") == "verified"
            and acceptance.get("status") == "passed"
        )
        attempt_records = []
        for attempt in attempts[:100]:
            if not isinstance(attempt, dict):
                continue
            status = attempt.get("executor_status")
            attempt_records.append({
                "step": step_id,
                "status": "completed" if status == "completed"
                          else "failed" if status == "failed" else "skipped",
            })
        if not attempt_records:
            attempt_records = [{"step": step_id, "status": "pending"}]
        evidence_refs = step_result.get("evidence_refs", [])
        if not isinstance(evidence_refs, list):
            evidence_refs = []
        tools_used = sorted({
            item["tool"] for item in evidence_refs
            if isinstance(item, dict) and isinstance(item.get("tool"), str)
        })
        reason = step_result.get("reason") or result.get("status")
        skill_ids = step.get("skill_ids", [])
        playbook_id = skill_ids[0] if isinstance(skill_ids, list) and skill_ids else "autonomous-plan"
        experience = {
            "task_id": f"{task['task_id']}.experience.{step_id}",
            "task_type": str(step.get("agent_role") or "unassigned"),
            "playbook_id": str(playbook_id),
            "playbook_version": 1,
            "goal": str(step.get("objective") or task["objective"]),
            "steps_attempted": attempt_records,
            "tools_used": tools_used[:100],
            "evidence_refs": evidence_refs[:100],
            "recovery_attempts": attempt_records[1:100],
            "limitations": [str(reason)] if reason else [],
            "acceptance_results": [
                {"passed": check.get("passed") is True, "check": check}
                for check in checks if isinstance(check, dict)
            ],
            "acceptance_status": acceptance.get("status"),
            "verification_status": verification.get("status"),
            "verifier_id": verification.get("verifier_id"),
            "verification_report_sha256": verification.get("report_sha256"),
            "failure_class": str(reason or "not_verified"),
            "iteration": iteration,
        }
        record_task_event(
            namespace="cyber_ia2.experience.autonomous",
            task=task["objective"],
            status="completed" if passed else "failed",
            tool="autonomous_controller.step_experience",
            experience=experience,
            evidence={
                "step_id": step_id,
                "supervision_status": supervision.get("status"),
                "verification_status": verification.get("status"),
                "acceptance_status": acceptance.get("status"),
                "verifier_id": verification.get("verifier_id"),
                "verification_report_sha256": verification.get("report_sha256"),
            },
            duration_ms=0,
            model=str(step_result.get("model", "unknown")),
            ledger=ledger,
        )
        recorded += 1
    return recorded


__all__ = ["record_iteration_experience"]
