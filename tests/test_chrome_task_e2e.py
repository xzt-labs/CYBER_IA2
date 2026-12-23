import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from chrome_task_runtime import build_chrome_task_service
from task_contract import load_task_checkpoint
from web_app import create_server


EXTENSION_ID = "chrome-e2e-extension"
EXTENSION_TOKEN = "chrome-e2e-local-token"


def _plan(objective):
    return {
        "schema": "cyber-ia2-plan-v1",
        "schema_version": 1,
        "plan_id": "chrome-e2e-plan-001",
        "objective": objective,
        "assumptions": [],
        "knowledge_assessment": {"available_skills": [], "gaps": []},
        "research": {"required": False, "questions": []},
        "subtasks": [{
            "id": "inspect_git",
            "objective": "Read the current Git status",
            "description": "Use only git.status and report its observed result.",
            "depends_on": [],
            "skill_ids": [],
            "agent_role": "git_inspector",
            "required_capabilities": [],
            "allowed_tools": ["git.status"],
            "expected_evidence": ["The result returned by git.status."],
            "acceptance": {"checks": [
                {"path": "status", "operator": "equals", "value": "completed"},
                {"path": "output", "operator": "non_empty"},
            ]},
            "budget": {
                "max_attempts": 1,
                "max_model_turns": 1,
                "max_tool_calls": 1,
                "time_limit_seconds": 30,
            },
            "stop_conditions": ["The workspace is not a Git repository."],
        }],
    }


class ChromeTaskEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        subprocess.run(["git", "init", "-q", str(self.workspace)], check=True)
        subprocess.run(["git", "-C", str(self.workspace), "config", "user.name", "CYBER Test"], check=True)
        subprocess.run(["git", "-C", str(self.workspace), "config", "user.email", "cyber-test@example.invalid"], check=True)
        (self.workspace / "tracked.txt").write_text("cold integration test\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.workspace), "add", "tracked.txt"], check=True)
        subprocess.run(["git", "-C", str(self.workspace), "commit", "-qm", "test fixture"], check=True)

        self.old_env = {
            "CYBER_CHROME_EXTENSION_ID": os.environ.get("CYBER_CHROME_EXTENSION_ID"),
            "CYBER_CHROME_EXTENSION_TOKEN": os.environ.get("CYBER_CHROME_EXTENSION_TOKEN"),
            "CYBER_CHROME_TASKS_ENABLED": os.environ.get("CYBER_CHROME_TASKS_ENABLED"),
        }
        os.environ["CYBER_CHROME_EXTENSION_ID"] = EXTENSION_ID
        os.environ["CYBER_CHROME_EXTENSION_TOKEN"] = EXTENSION_TOKEN
        os.environ["CYBER_CHROME_TASKS_ENABLED"] = "1"

        self.objective = "Inspect the configured repository and report its Git status."
        runtime_factory = build_chrome_task_service

        self.checkpoint_root = self.root / "checkpoints"
        self.ledger_path = self.root / "execution-ledger.sqlite3"
        self.server = create_server(
            self.workspace,
            host="127.0.0.1",
            port=0,
            task_runtime_factory=runtime_factory,
            task_checkpoint_root=self.checkpoint_root,
            ledger_path=self.ledger_path,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.task_id = "chrome-e2e-session-001"
        self.input_id = "input-e2e-001"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()
        for key, value in self.old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.temp.cleanup()

    def request(self, path, payload, *, extension=True):
        headers = {"Content-Type": "text/plain"}
        if extension:
            headers["Origin"] = f"chrome-extension://{EXTENSION_ID}"
            payload = {
                **payload,
                "extension_id": EXTENSION_ID,
                "token": EXTENSION_TOKEN,
            }
        request = Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def test_provider_plan_flows_through_core_orchestrator_tool_runtime_approval_and_checkpoint(self):
        status, session = self.request("/api/session", {
            "mode": "supervised",
            "objective": self.objective,
            "task_id": self.task_id,
        })
        self.assertEqual(status, 200, session)
        self.assertEqual(session["contract"]["task_id"], self.task_id)
        self.assertTrue(session["task_runtime_configured"])
        self.assertTrue(session["tasks_enabled"])

        status, activation = self.request("/api/session/activate", {
            "task_id": self.task_id,
            "phrase": "NEXUS-7 ACTIVAR CYBER",
        })
        self.assertEqual(status, 200, activation)
        self.assertTrue(activation["activated"])

        status, accepted = self.request("/api/session/input", {
            "task_id": self.task_id,
            "input_id": self.input_id,
            "text": "CYBER: inspect the current Git status",
        })
        self.assertEqual(status, 200, accepted)

        submission_result = {}
        submission_done = threading.Event()

        def submit_task():
            submission_result["response"] = self.request("/api/task/submit", {
                "task_id": self.task_id,
                "input_id": self.input_id,
                "objective": "inspect the current Git status",
            })
            submission_done.set()

        submit_thread = threading.Thread(target=submit_task, daemon=True)
        submit_thread.start()

        provider_response_sent = False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not provider_response_sent:
            status, polled = self.request("/api/model/poll", {"task_id": self.task_id})
            self.assertEqual(status, 200, polled)
            model_request = polled.get("request")
            if model_request is None:
                time.sleep(0.02)
                continue
            response = {
                "protocol": "CYBER_MODEL_RESPONSE_V1",
                "content": json.dumps(_plan("inspect the current Git status")),
                "tool_calls": [],
            }
            status, accepted_response = self.request("/api/model/respond", {
                "task_id": self.task_id,
                "request_id": model_request["request_id"],
                "response": response,
            })
            self.assertEqual(status, 200, accepted_response)
            provider_response_sent = True

        self.assertTrue(provider_response_sent, "CYBER did not enqueue a ChatGPT Web planning request.")
        self.assertTrue(submission_done.wait(15), "Task submission did not finish after provider response.")
        submit_thread.join(timeout=2)
        status, submitted = submission_result["response"]
        self.assertEqual(status, 200, submitted)
        self.assertTrue(submitted["execution_started"])
        self.assertEqual(submitted["task_status"], "blocked")
        pending = submitted["pending_approval"]
        self.assertEqual(pending["allowed_tools"], ["git.status"])
        execution_id = submitted["execution_id"]

        os.environ["CYBER_CHROME_TASKS_ENABLED"] = "0"
        status, disabled = self.request("/api/task/approve", {
            "task_id": self.task_id,
            "execution_id": execution_id,
            "approval_id": pending["approval_id"],
        })
        self.assertEqual(status, 403, disabled)
        checkpoint = load_task_checkpoint(execution_id, root=self.checkpoint_root)
        self.assertEqual(checkpoint["task"]["status"], "blocked")
        os.environ["CYBER_CHROME_TASKS_ENABLED"] = "1"

        status, completed = self.request("/api/task/approve", {
            "task_id": self.task_id,
            "execution_id": execution_id,
            "approval_id": pending["approval_id"],
        })
        self.assertEqual(status, 200, completed)
        self.assertEqual(completed["task_status"], "completed")
        self.assertEqual(completed["task"]["completed_steps"], ["inspect_git"])
        self.assertEqual(completed["task"]["execution"]["provider"], "cyber-local-deterministic")
        self.assertEqual(completed["task"]["execution"]["model"], "git-status-readonly-v1")
        self.assertEqual(completed["task"]["context"]["session_task_id"], self.task_id)
        self.assertEqual(completed["task"]["context"]["session_objective"], self.objective)
        self.assertEqual(completed["task"]["objective"], "inspect the current Git status")
        step_result = completed["task"]["results"]["inspect_git"]
        observed_output = step_result["output"]
        self.assertIn('"git_status"', observed_output.lower())
        verification = step_result["supervision"]["verification"]
        self.assertEqual(verification["status"], "verified")
        self.assertEqual(verification["min_independent_sources"], 2)
        self.assertEqual(verification["claims"][0]["support_source_count"], 2)
        self.assertEqual(
            set(verification["claims"][0]["authenticated_support_groups"]),
            {"cyber-tool-runtime", "git-cli-working-tree"},
        )
        self.assertTrue((self.checkpoint_root / f"{execution_id}.json").is_file())
        self.assertTrue(self.ledger_path.is_file())


if __name__ == "__main__":
    unittest.main()
