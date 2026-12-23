"""Narrow, read-only runtime factory for the first Chrome-to-CYBER capability.

This factory deliberately supports only git.status. It uses CYBER ToolRuntime
for the executor observation and a separate ToolRuntime plus Git's read-only
diff/index commands for source authentication. Expanding the allowlist requires
a new authenticator and cold tests; this module fails closed otherwise.
"""
from __future__ import annotations

import json
import subprocess
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from chrome_task_service import ChromeTaskService, ChromeTaskServiceError
from execution_ledger import ExecutionLedger
from independent_verifier import IndependentEvidenceVerifier, evidence_sha256
from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


AGENT_ID = "git_inspector"
CLAIM_ID = "git-status-observation"
CLAIM_STATEMENT = (
    "El estado del repositorio fue observado mediante ToolRuntime y una "
    "inspección Git CLI independiente, ambas de solo lectura."
)
TOOL_SOURCE_ID = "cyber-tool-runtime:git.status"
TOOL_GROUP = "cyber-tool-runtime"
TOOL_METHOD = "ToolRuntime.invoke(git.status)"
CLI_SOURCE_ID = "git-cli:working-tree"
CLI_GROUP = "git-cli-working-tree"
CLI_METHOD = "git diff and git ls-files read-only snapshot"


def _supports_git_status_objective(objective: Any) -> bool:
    if not isinstance(objective, str) or not objective.strip():
        return False
    normalized = unicodedata.normalize("NFKD", objective).encode("ascii", "ignore").decode().casefold()
    negative_intent = (
        "no necesito", "no quiero", "no hace falta", "no revises", "no compruebes",
        "no verifiques", "no inspecciones", "no ejecutes", "no hagas",
        "do not check", "do not inspect", "do not run", "do not execute",
        "don't check", "don't inspect", "don't run", "don't execute",
        "never check", "never inspect", "avoid checking", "avoid inspecting",
    )
    if any(marker in normalized for marker in negative_intent):
        return False
    explanatory_intent = (
        "explain", "what is", "what does", "how to", "how does",
        "meaning of", "define", "explica", "que es", "como funciona",
        "como usar", "para que sirve",
    )
    if any(marker in normalized for marker in explanatory_intent):
        return False
    supported_markers = (
        "git status", "git.status", "estado git", "estado del repositorio",
        "estado del repo", "estado del workspace", "working tree status",
        "repository status", "repo status", "uncommitted changes",
        "cambios sin commit", "cambios pendientes",
    )
    return any(marker in normalized for marker in supported_markers)


def _run_git(root: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True, text=True, check=False, timeout=8,
    )


def _git_cli_snapshot(root: Path) -> dict[str, Any]:
    tracked = _run_git(root, "diff", "--quiet", "--")
    staged = _run_git(root, "diff", "--cached", "--quiet", "--")
    untracked = _run_git(root, "ls-files", "--others", "--exclude-standard")
    if tracked.returncode not in {0, 1} or staged.returncode not in {0, 1} or untracked.returncode != 0:
        raise RuntimeError("Git CLI could not produce a read-only working-tree snapshot.")
    return {
        "tracked_changes": tracked.returncode == 1,
        "staged_changes": staged.returncode == 1,
        "untracked_files": sorted(
            line for line in untracked.stdout.splitlines() if line
        ),
    }


class GitStatusStepExecutor:
    """Deterministic specialist that observes Git status through CYBER ToolRuntime."""

    provider = "cyber-local-deterministic"
    model = "git-status-readonly-v1"

    def __init__(self, runtime: ToolRuntime, workspace: str | Path):
        self.runtime = runtime
        self.workspace = Path(workspace).resolve(strict=True)

    def execute(self, task: dict[str, Any], step: dict[str, Any]) -> dict[str, Any]:
        if not _supports_git_status_objective(task.get("objective")):
            return {
                "status": "blocked",
                "reason": "unsupported_objective_for_git_status_runtime",
                "output": "The built-in Chrome runtime supports Git status inspection only.",
                "evidence_refs": [],
            }
        if step.get("allowed_tools") != ["git.status"]:
            return {
                "status": "blocked", "reason": "git_status_executor_allowlist_mismatch",
                "evidence_refs": [],
            }
        try:
            tool_observation = self.runtime.invoke(AGENT_ID, "git.status", {})
            cli_observation = _git_cli_snapshot(self.workspace)
            if not isinstance(tool_observation, dict) or not isinstance(
                tool_observation.get("status"), str
            ):
                raise RuntimeError("ToolRuntime returned an invalid git.status result.")
            tool_has_changes = bool(tool_observation["status"].strip())
            cli_has_changes = bool(
                cli_observation["tracked_changes"]
                or cli_observation["staged_changes"]
                or cli_observation["untracked_files"]
            )
            if tool_has_changes != cli_has_changes:
                return {
                    "status": "failed",
                    "reason": "independent_git_observations_disagree",
                    "output": json.dumps({
                        "git_status": tool_observation,
                        "independent_git_cli": cli_observation,
                    }, ensure_ascii=False, sort_keys=True),
                    "evidence_refs": [],
                }
            observed_at = datetime.now(timezone.utc).isoformat()
            evidence = [
                {
                    "source_id": TOOL_SOURCE_ID,
                    "independence_group": TOOL_GROUP,
                    "method": TOOL_METHOD,
                    "observed_at": observed_at,
                    "content": tool_observation,
                    "sha256": evidence_sha256(tool_observation),
                    "relation": "supports",
                },
                {
                    "source_id": CLI_SOURCE_ID,
                    "independence_group": CLI_GROUP,
                    "method": CLI_METHOD,
                    "observed_at": observed_at,
                    "content": cli_observation,
                    "sha256": evidence_sha256(cli_observation),
                    "relation": "supports",
                },
            ]
            output = {
                "git_status": tool_observation,
                "independent_git_cli": cli_observation,
                "working_tree_has_changes": tool_has_changes,
            }
            return {
                "status": "completed",
                "output": json.dumps(output, ensure_ascii=False, sort_keys=True),
                "claims": [{
                    "id": CLAIM_ID,
                    "statement": CLAIM_STATEMENT,
                    "evidence": evidence,
                }],
                "evidence_refs": [
                    {"source_id": item["source_id"], "sha256": item["sha256"]}
                    for item in evidence
                ],
            }
        except Exception as error:
            return {
                "status": "failed",
                "reason": "git_status_observation_failed",
                "output": type(error).__name__,
                "evidence_refs": [],
            }


class GitStatusSourceAuthenticator:
    """Re-fetch each evidence source and bind it to a fixed, narrow claim."""

    def __init__(self, runtime: ToolRuntime, workspace: str | Path):
        self.runtime = runtime
        self.workspace = Path(workspace).resolve(strict=True)

    def __call__(self, record: dict[str, Any]) -> bool:
        claim = record.get("claim")
        if (not isinstance(claim, dict)
                or claim.get("id") != CLAIM_ID
                or claim.get("statement") != CLAIM_STATEMENT
                or record.get("relation") != "supports"):
            return False
        source_id = record.get("source_id")
        if source_id == TOOL_SOURCE_ID:
            if (record.get("independence_group") != TOOL_GROUP
                    or record.get("method") != TOOL_METHOD):
                return False
            actual = self.runtime.invoke(AGENT_ID, "git.status", {})
            return actual == record.get("content")
        if source_id == CLI_SOURCE_ID:
            if (record.get("independence_group") != CLI_GROUP
                    or record.get("method") != CLI_METHOD):
                return False
            actual = _git_cli_snapshot(self.workspace)
            return actual == record.get("content")
        return False


def build_chrome_task_service(
    *,
    planner_gateway,
    workspace: str | Path,
    session_task_id: str,
    mode: str,
    allowed_tools,
    checkpoint_root: str | Path,
    ledger_path: str | Path,
) -> ChromeTaskService:
    """Build the production runtime for the currently permitted git.status tool."""
    root = Path(workspace).resolve(strict=True)
    if not root.is_dir():
        raise ChromeTaskServiceError("Configured workspace is not a directory.")
    if isinstance(allowed_tools, (str, bytes)) or set(allowed_tools) != {"git.status"}:
        raise ChromeTaskServiceError(
            "The built-in Chrome runtime supports only the session capability git.status."
        )
    registry = ToolRegistry()
    register_workspace_tools(registry, root, {AGENT_ID})
    executor_runtime = ToolRuntime(registry)
    verifier_runtime = ToolRuntime(registry)
    executor = GitStatusStepExecutor(executor_runtime, root)
    evidence_verifier = IndependentEvidenceVerifier(
        GitStatusSourceAuthenticator(verifier_runtime, root),
        min_independent_sources=2,
    )
    return ChromeTaskService(
        session_task_id=session_task_id,
        mode=mode,
        planner_gateway=planner_gateway,
        executors_by_role={AGENT_ID: executor},
        evidence_verifier=evidence_verifier,
        available_tools=("git.status",),
        allowed_tools_by_role={AGENT_ID: ("git.status",)},
        checkpoint_root=checkpoint_root,
        ledger=ExecutionLedger(ledger_path),
        max_subtasks=12,
        max_total_tool_calls=12,
        max_attempts=1,
        max_execution_model_turns=1,
        max_execution_seconds=60,
    )


__all__ = [
    "GitStatusSourceAuthenticator", "GitStatusStepExecutor",
    "build_chrome_task_service",
]
