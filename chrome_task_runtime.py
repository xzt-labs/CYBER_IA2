"""Narrow, read-only runtime factory for the first Chrome-to-CYBER capability.

This factory deliberately supports only git.status. It uses CYBER ToolRuntime
for the executor observation and a separate ToolRuntime plus Git's read-only
diff/index commands for source authentication. Expanding the allowlist requires
a new authenticator and cold tests; this module fails closed otherwise.
"""
from __future__ import annotations

import json
import re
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
    "El estado del mismo repositorio local fue contrastado mediante dos "
    "métodos de observación de solo lectura: ToolRuntime y Git CLI. "
    "Cada observación se autentica nuevamente durante la verificación."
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
    supported_markers = (
        "git status", "git.status", "estado git", "estado del repositorio",
        "estado del repo", "estado del workspace", "working tree status",
        "repository status", "repo status", "uncommitted changes",
        "cambios sin commit", "cambios pendientes",
    )
    if not any(marker in normalized for marker in supported_markers):
        return False

    negative_inspection = re.compile(
        r"(?:\bno\b|\bsin\b|\bnot\b|\bdon't\b|\bdont\b|"
        r"\bnever\b|\bnunca\b|\bavoid\b|\bevitar\b)"
        r"(?:\s+[a-z]+){0,3}\s+"
        r"(?:check|checking|inspect|inspecting|review|reviewing|show|showing|"
        r"report|reporting|verify|verifying|list|listing|revises|revisar|"
        r"compruebes|comprobar|inspecciones|inspeccionar|verifiques|"
        r"verificar|mostrar|informar|listar)\b"
    )
    if negative_inspection.search(normalized):
        return False

    # A supported read-only phrase must not mask a second, unsupported action.
    # Allow explicit prohibitions such as "check status without modifying files".
    side_effect = (
        r"\b(?:modify|modifies|modifying|modified|edit|edits|editing|edited|"
        r"write|writes|writing|wrote|delete|deletes|deleting|deleted|"
        r"remove|removes|removing|removed|create|creates|creating|created|"
        r"commit|commits|committing|committed|push|pushes|pushing|pushed|"
        r"pull|pulls|pulling|install|installs|installing|installed|"
        r"upload|uploads|uploading|download|downloads|downloading|"
        r"update|updates|updating|updated|rename|renames|renaming|"
        r"move|moves|moving|connect|connects|connecting|"
        r"modificar|modifica|modifiques|modificando|editar|edita|editar|"
        r"escribir|escribe|borrar|eliminar|elimina|crear|crea|"
        r"instalar|instala|subir|descargar|actualizar|renombrar|mover)\b"
    )
    negation = re.compile(
        r"(?:\bno\b|\bsin\b|\bnunca\b|\bnever\b|\bnot\b|\bdon't\b|\bdont\b|"
        r"\bwithout\b|\bavoid\b|\bevitar\b|\bevites\b)"
        r"(?:\s+[a-z]+){0,3}\s*$"
    )
    def is_negated(position: int) -> bool:
        return bool(negation.search(normalized[max(0, position - 48):position]))

    for match in re.finditer(side_effect, normalized):
        if not is_negated(match.start()):
            return False

    unsupported_capabilities = (
        "git diff", "git log", "git show", "workspace.read_text",
        "workspace.search_text", "workspace.list_files", "read file",
        "read the file", "read a file", "read readme", "read the readme",
        "read source code", "read source files", "read documentation", "read docs",
        "read code", "readme contents", "open file", "open readme",
        "inspect readme", "review readme", "search files", "search the workspace",
        "leer archivo", "leer el archivo", "leer readme", "leer codigo",
        "leer documentacion", "abrir archivo", "abrir readme", "buscar archivos",
        "listar archivos", "revisar codigo", "inspeccionar archivos",
    )
    for marker in unsupported_capabilities:
        for match in re.finditer(re.escape(marker), normalized):
            if not is_negated(match.start()):
                return False

    explanatory_only = (
        "what is", "what does", "how to", "how does", "meaning of", "define",
        "explain what", "explain how", "explain git status", "que es",
        "que significa", "explica que es", "explica como", "como funciona",
        "como usar", "para que sirve",
    )
    inspection_intent = (
        "check", "inspect", "review", "show", "report", "verify", "list",
        "comprobar", "revisar", "inspeccionar", "mostrar", "informar",
        "verificar", "listar",
    )
    if any(marker in normalized for marker in explanatory_only) and not any(
        marker in normalized for marker in inspection_intent
    ):
        return False
    return True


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
        step_objective = step.get("objective", step.get("description"))
        if not _supports_git_status_objective(step_objective):
            return {
                "status": "blocked",
                "reason": "unsupported_step_objective_for_git_status_runtime",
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
        max_subtasks=1,
        max_total_tool_calls=1,
        max_attempts=1,
        max_execution_model_turns=1,
        max_execution_seconds=60,
    )


__all__ = [
    "GitStatusSourceAuthenticator", "GitStatusStepExecutor",
    "build_chrome_task_service",
]
