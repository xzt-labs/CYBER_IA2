import subprocess
import tempfile
import unittest
from pathlib import Path

from chrome_task_runtime import (
    AGENT_ID,
    GitStatusSourceAuthenticator,
    GitStatusStepExecutor,
    build_chrome_task_service,
)
from chrome_task_service import ChromeTaskServiceError
from independent_verifier import IndependentEvidenceVerifier
from tool_runtime import ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


class ChromeGitStatusRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "CYBER Test"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "cyber-test@example.invalid"], check=True)
        (self.root / "tracked.txt").write_text("baseline\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", "tracked.txt"], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-qm", "baseline"], check=True)

        registry = ToolRegistry()
        register_workspace_tools(registry, self.root, {AGENT_ID})
        self.executor_runtime = ToolRuntime(registry)
        self.verifier_runtime = ToolRuntime(registry)
        self.executor = GitStatusStepExecutor(self.executor_runtime, self.root)
        self.authenticator = GitStatusSourceAuthenticator(self.verifier_runtime, self.root)
        self.verifier = IndependentEvidenceVerifier(
            self.authenticator, min_independent_sources=2,
        )
        self.task = {"task_id": "chrome-runtime-test-001", "objective": "Inspect Git status"}
        self.step = {
            "id": "inspect_git",
            "objective": "Inspect Git status",
            "allowed_tools": ["git.status"],
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_two_independent_read_only_paths_authenticate_git_status_evidence(self):
        result = self.executor.execute(self.task, self.step)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["claims"]), 1)
        report = self.verifier.verify(result)
        self.assertEqual(report["status"], "verified")
        self.assertEqual(report["claims"][0]["support_source_count"], 2)
        self.assertEqual(
            set(report["claims"][0]["authenticated_support_groups"]),
            {"cyber-tool-runtime", "git-cli-working-tree"},
        )

    def test_tampered_independence_group_is_not_authenticated(self):
        result = self.executor.execute(self.task, self.step)
        result["claims"][0]["evidence"][0]["independence_group"] = "forged-independent-source"
        report = self.verifier.verify(result)
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["support_source_count"], 1)

    def test_replayed_evidence_is_rejected_after_workspace_changes(self):
        result = self.executor.execute(self.task, self.step)
        (self.root / "tracked.txt").write_text("changed after observation\n", encoding="utf-8")
        report = self.verifier.verify(result)
        self.assertEqual(report["status"], "indeterminate")
        self.assertEqual(report["claims"][0]["support_source_count"], 0)

    def test_executor_blocks_objectives_outside_git_status_scope(self):
        task = {
            "task_id": "chrome-runtime-test-002",
            "objective": "Modify source files and implement a new feature",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_objective_for_git_status_runtime")
        self.assertNotIn("claims", result)

    def test_executor_blocks_compound_objectives_with_unsupported_side_effects(self):
        task = {
            "task_id": "chrome-runtime-test-005",
            "objective": "Inspect Git status and modify a source file",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_objective_for_git_status_runtime")
        self.assertNotIn("claims", result)

    def test_executor_blocks_compound_objectives_that_require_file_inspection(self):
        task = {
            "task_id": "chrome-runtime-test-008",
            "objective": "Inspect Git status and read README",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_objective_for_git_status_runtime")

    def test_executor_allows_explicitly_prohibited_side_effects_as_constraints(self):
        task = {
            "task_id": "chrome-runtime-test-006",
            "objective": "Inspect Git status without modifying files",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "completed")

    def test_executor_blocks_step_objectives_outside_git_status_scope(self):
        task = {
            "task_id": "chrome-runtime-test-007",
            "objective": "Inspect Git status",
        }
        step = {
            "id": "inspect_git",
            "objective": "Modify source files",
            "allowed_tools": ["git.status"],
        }
        result = self.executor.execute(task, step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_step_objective_for_git_status_runtime")

    def test_executor_does_not_execute_explanatory_git_status_questions(self):
        task = {
            "task_id": "chrome-runtime-test-004",
            "objective": "Explain what git status does",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_objective_for_git_status_runtime")

    def test_executor_does_not_run_negated_git_status_objectives(self):
        task = {
            "task_id": "chrome-runtime-test-003",
            "objective": "No revises el estado del repositorio",
        }
        result = self.executor.execute(task, self.step)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "unsupported_objective_for_git_status_runtime")

    def test_executor_fails_closed_for_tools_outside_its_allowlist(self):
        result = self.executor.execute(
            self.task, {"id": "inspect_git", "allowed_tools": ["shell"]},
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "git_status_executor_allowlist_mismatch")
        self.assertNotIn("claims", result)

    def test_builtin_factory_rejects_a_broader_session_allowlist(self):
        with self.assertRaisesRegex(ChromeTaskServiceError, "only the session capability git.status"):
            build_chrome_task_service(
                planner_gateway=None,
                workspace=self.root,
                session_task_id="chrome-runtime-session",
                mode="supervised",
                allowed_tools=("git.status", "workspace.read_text"),
                checkpoint_root=self.root / "checkpoints",
                ledger_path=self.root / "ledger.sqlite3",
            )


if __name__ == "__main__":
    unittest.main()
