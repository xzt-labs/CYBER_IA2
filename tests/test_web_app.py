import http.client
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

from model_gateway import ModelResponse, ToolCall
import web_app
from web_app import create_server
from chrome_gpt_commands import build_command


class FakeGateway:
    provider = "fake-openai"
    model = "gpt-test"

    def __init__(self, model):
        self.model = model
        self.turn = 0

    def generate(self, messages, *, tools=None, options=None):
        self.turn += 1
        if self.turn == 1:
            return ModelResponse(
                tool_calls=(ToolCall("call-1", "workspace.list_files", {"path": "."}),),
                provider=self.provider, model=self.model,
            )
        self.assert_tool_result(messages)
        return ModelResponse(
            content="CYBER consultó el workspace mediante una herramienta de solo lectura.",
            provider=self.provider, model=self.model,
        )

    @staticmethod
    def assert_tool_result(messages):
        tool_messages = [message for message in messages if message.get("role") == "tool"]
        if not tool_messages or '"entries"' not in tool_messages[0].get("content", ""):
            raise AssertionError("The workspace tool result was not returned to the model.")


class ChromeBridgeWebTests(unittest.TestCase):
    def setUp(self):
        self.previous_key = os.environ.get("OPENAI_API_KEY")
        self.previous_model = os.environ.get("OPENAI_MODEL")
        self.previous_extension_id = os.environ.get("CYBER_CHROME_EXTENSION_ID")
        self.previous_extension_token = os.environ.get("CYBER_CHROME_EXTENSION_TOKEN")
        self.previous_commands_enabled = os.environ.get("CYBER_CHROME_COMMANDS_ENABLED")
        os.environ["CYBER_CHROME_COMMANDS_ENABLED"] = "1"
        os.environ["CYBER_CHROME_EXTENSION_ID"] = "test-extension-id"
        os.environ["CYBER_CHROME_EXTENSION_TOKEN"] = "local-test-token"
        os.environ["OPENAI_API_KEY"] = "test-key-not-for-output"
        os.environ["OPENAI_MODEL"] = "gpt-test"
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name) / "workspace"
        self.workspace.mkdir()
        (self.workspace / "note.txt").write_text("read-only fixture", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.workspace), "init", "-q"], check=True)
        self.ledger_path = Path(self.tmp.name) / "ledger.sqlite3"
        self.server = create_server(
            self.workspace, port=0, gateway_factory=FakeGateway,
            ledger_path=self.ledger_path,
            command_db_path=Path(self.tmp.name) / "chrome-commands.sqlite3",
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()
        if self.previous_key is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = self.previous_key
        if self.previous_model is None:
            os.environ.pop("OPENAI_MODEL", None)
        else:
            os.environ["OPENAI_MODEL"] = self.previous_model
        if self.previous_extension_id is None:
            os.environ.pop("CYBER_CHROME_EXTENSION_ID", None)
        else:
            os.environ["CYBER_CHROME_EXTENSION_ID"] = self.previous_extension_id
        if self.previous_extension_token is None:
            os.environ.pop("CYBER_CHROME_EXTENSION_TOKEN", None)
        else:
            os.environ["CYBER_CHROME_EXTENSION_TOKEN"] = self.previous_extension_token
        if self.previous_commands_enabled is None:
            os.environ.pop("CYBER_CHROME_COMMANDS_ENABLED", None)
        else:
            os.environ["CYBER_CHROME_COMMANDS_ENABLED"] = self.previous_commands_enabled

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        status = response.status
        connection.close()
        return status, data

    def test_serves_local_ui_with_security_headers(self):
        status, body = self.request("GET", "/?utm_source=chatgpt.com")
        self.assertEqual(status, 200)
        self.assertIn(b"GPT conectado a CYBER", body)
        status, _ = self.request("GET", "/app.js?utm_source=chatgpt.com")
        self.assertEqual(status, 200)

    def test_status_reports_configuration_without_disclosing_key(self):
        status, body = self.request("GET", "/api/status?utm_source=chatgpt.com")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertTrue(data["ready"])
        self.assertTrue(data["api_key_configured"])
        self.assertNotIn(b"test-key-not-for-output", body)

    def test_same_origin_task_executes_real_read_only_workspace_tool(self):
        status, body = self.request(
            "POST", "/api/run?utm_source=chatgpt.com",
            body=json.dumps({"objective": "List the workspace files."}),
            headers={
                "Origin": self.origin,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200, body.decode())
        result = json.loads(body)["result"]
        self.assertEqual(result["status"], "completed")
        self.assertIn("consultó el workspace", result["output"])
        self.assertTrue(any(
            item.get("type") == "tool_invocation"
            and item.get("tool") == "workspace.list_files"
            and item.get("success") is True
            for item in result["evidence_refs"]
        ))

    def test_rejects_cross_origin_post(self):
        status, body = self.request(
            "POST", "/api/run",
            body=json.dumps({"objective": "List files"}),
            headers={
                "Origin": "http://attacker.invalid",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 403)
        self.assertIn(b"Same-origin", body)

    def test_rejects_invalid_content_type_and_payload(self):
        status, _ = self.request(
            "POST", "/api/run", body="{}",
            headers={"Origin": self.origin, "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 415)
        status, _ = self.request(
            "POST", "/api/run", body=json.dumps({"objective": "x", "extra": True}),
            headers={"Origin": self.origin, "Content-Type": "application/json"},
        )
        self.assertEqual(status, 400)

    def test_rejects_empty_and_oversized_objectives(self):
        for value in (" ", "x" * 24001):
            status, _ = self.request(
                "POST", "/api/run", body=json.dumps({"objective": value}),
                headers={"Origin": self.origin, "Content-Type": "application/json"},
            )
            self.assertEqual(status, 400)

    def test_extension_capture_requires_exact_origin_id_and_token(self):
        payload = {
            "text": "Respuesta visible de prueba.",
            "title": "ChatGPT",
            "url": "https://chatgpt.com/c/abc",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, body = self.request(
            "POST", "/api/capture", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["accepted"])

        status, body = self.request("GET", "/api/capture/latest")
        self.assertEqual(status, 200)
        capture = json.loads(body)["capture"]
        self.assertEqual(capture["text"], payload["text"])
        self.assertEqual(capture["url"], payload["url"])

    def test_extension_capture_rejects_wrong_origin_or_token(self):
        headers = {
            "Origin": "chrome-extension://other-extension",
            "Content-Type": "text/plain",
        }
        status, _ = self.request(
            "POST", "/api/capture",
            body=json.dumps({
                "text": "No debe aceptarse.",
                "title": "ChatGPT",
                "url": "https://chatgpt.com/",
                "extension_id": "test-extension-id",
                "token": "wrong-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 403)

    def test_extension_capture_rejects_wrong_token_for_valid_origin(self):
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, _ = self.request(
            "POST", "/api/capture",
            body=json.dumps({
                "text": "No debe aceptarse.",
                "title": "ChatGPT",
                "url": "https://chatgpt.com/",
                "extension_id": "test-extension-id",
                "token": "incorrect-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 403)

    def test_extension_capture_rejects_non_chatgpt_source(self):
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, _ = self.request(
            "POST", "/api/capture",
            body=json.dumps({
                "text": "Contenido.",
                "title": "Other",
                "url": "https://example.com/",
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 400)


    def start_extension_session(self, mode, task_id, *, activate=True):
        payload = {
            "mode": mode,
            "objective": "Inspect repository state",
            "task_id": task_id,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, body = self.request(
            "POST", "/api/session", body=json.dumps(payload), headers=headers,
        )
        if activate and status == 200:
            activation_status, activation_body = self.request(
                "POST", "/api/session/activate",
                body=json.dumps({
                    "task_id": task_id,
                    "phrase": "NEXUS-7 ACTIVAR CYBER",
                    "extension_id": "test-extension-id",
                    "token": "local-test-token",
                }),
                headers=headers,
            )
            self.assertEqual(activation_status, 200, activation_body.decode())
        return status, body

    def register_session_input(self, task_id, input_id, text):
        status, body = self.request(
            "POST", "/api/session/input",
            body=json.dumps({
                "task_id": task_id, "input_id": input_id,
                "text": "CYBER: " + text,
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers={
                "Origin": "chrome-extension://test-extension-id",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 200, body.decode())
        return json.loads(body)

    def test_backend_activation_and_input_binding_are_enforced(self):
        task_id = "task-server-activation"
        self.start_extension_session("autonomous", task_id, activate=False)
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        input_payload = {
            "task_id": task_id, "input_id": "input-before-activation",
            "text": "CYBER: inspect the repository",
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/session/input", body=json.dumps(input_payload), headers=headers,
        )
        self.assertEqual(status, 403)

        poll_payload = {
            "task_id": task_id, "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/model/poll", body=json.dumps(poll_payload), headers=headers,
        )
        self.assertEqual(status, 403)

        activation = {
            "task_id": task_id, "phrase": "NEXUS-7 ACTIVAR CYBER incorrect",
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/session/activate", body=json.dumps(activation), headers=headers,
        )
        self.assertEqual(status, 403)

        activation["phrase"] = "NEXUS-7 ACTIVAR CYBER"
        status, body = self.request(
            "POST", "/api/session/activate", body=json.dumps(activation), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["activated"])

        input_payload["text"] = "inspect the repository"
        status, _ = self.request(
            "POST", "/api/session/input", body=json.dumps(input_payload), headers=headers,
        )
        self.assertEqual(status, 400)

        input_payload["text"] = "CYBER: inspect the repository"
        status, body = self.request(
            "POST", "/api/session/input", body=json.dumps(input_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())

        changed_duplicate = dict(input_payload, text="CYBER: inspect another repository")
        status, _ = self.request(
            "POST", "/api/session/input", body=json.dumps(changed_duplicate), headers=headers,
        )
        self.assertEqual(status, 409)

        plan_payload = {
            "task_id": task_id, "input_id": input_payload["input_id"],
            "objective": "a different objective",
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/model/plan", body=json.dumps(plan_payload), headers=headers,
        )
        self.assertEqual(status, 409)

    def test_task_submission_fails_closed_when_runtime_factory_is_missing(self):
        task_id = "task-missing-runtime"
        self.start_extension_session("supervised", task_id)
        self.register_session_input(task_id, "input-missing-runtime", "Inspect the configured repository.")
        previous = os.environ.get("CYBER_CHROME_TASKS_ENABLED")
        os.environ["CYBER_CHROME_TASKS_ENABLED"] = "1"
        try:
            status, body = self.request(
                "POST", "/api/task/submit",
                body=json.dumps({
                    "task_id": task_id,
                    "input_id": "input-missing-runtime",
                    "objective": "Inspect the configured repository.",
                    "extension_id": "test-extension-id",
                    "token": "local-test-token",
                }),
                headers={
                    "Origin": "chrome-extension://test-extension-id",
                    "Content-Type": "text/plain",
                },
            )
        finally:
            if previous is None:
                os.environ.pop("CYBER_CHROME_TASKS_ENABLED", None)
            else:
                os.environ["CYBER_CHROME_TASKS_ENABLED"] = previous
        self.assertEqual(status, 503, body)
        self.assertFalse(body["execution_started"])
        self.assertEqual(body["error"], "task_runtime_not_configured")

    def test_correlated_model_transport_round_trip_requires_extension_auth(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-model-http")
        self.assertEqual(session_status, 200, session_body.decode())
        transport = self.server.chatgpt_web_transport
        exchange_result = {}
        finished = threading.Event()

        def run_exchange():
            try:
                exchange_result["response"] = transport.exchange(
                    "task-model-http",
                    {"protocol": "CYBER_MODEL_EXCHANGE_V1",
                     "messages": [{"role": "user", "content": "return a plan"}]},
                    timeout=2,
                )
            except Exception as error:
                exchange_result["error"] = error
            finally:
                finished.set()

        worker = threading.Thread(target=run_exchange, daemon=True)
        worker.start()
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        poll_payload = {
            "task_id": "task-model-http",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/model/poll", body=json.dumps({**poll_payload, "token": "wrong"}),
            headers=headers,
        )
        self.assertEqual(status, 403)

        deadline = time.monotonic() + 1
        request = None
        while time.monotonic() < deadline and request is None:
            status, body = self.request(
                "POST", "/api/model/poll", body=json.dumps(poll_payload), headers=headers,
            )
            self.assertEqual(status, 200, body.decode())
            request = json.loads(body)["request"]
            if request is None:
                time.sleep(0.005)
        self.assertIsNotNone(request)
        self.assertEqual(request["task_id"], "task-model-http")
        self.assertEqual(request["protocol"], "CYBER_MODEL_REQUEST_V1")

        response_payload = {
            "task_id": "task-model-http",
            "request_id": request["request_id"],
            "response": {"protocol": "CYBER_MODEL_RESPONSE_V1", "content": "verified response"},
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/model/respond", body=json.dumps(response_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(finished.wait(1))
        worker.join(timeout=1)
        self.assertNotIn("error", exchange_result)
        self.assertEqual(exchange_result["response"]["content"], "verified response")

        status, body = self.request(
            "POST", "/api/model/respond", body=json.dumps(response_payload), headers=headers,
        )
        self.assertEqual(status, 409)

    def test_chatgpt_web_provider_generates_validated_plan_without_execution(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-model-plan")
        self.assertEqual(session_status, 200, session_body.decode())
        objective = "Inspect a local source file and report its structure"
        plan = {
            "schema": "cyber-ia2-plan-v1",
            "schema_version": 1,
            "plan_id": "chatgpt-web-plan-001",
            "objective": objective,
            "assumptions": [],
            "knowledge_assessment": {"available_skills": ["IMPLEMENTATION"], "gaps": []},
            "research": {"required": False, "questions": []},
            "subtasks": [{
                "id": "inspect",
                "objective": "Inspect the source file",
                "description": "Describe the file structure without changing it.",
                "depends_on": [],
                "skill_ids": ["IMPLEMENTATION"],
                "agent_role": "read_only_inspector",
                "required_capabilities": [],
                "allowed_tools": [],
                "expected_evidence": ["A structured description of the source file."],
                "acceptance": {"checks": [
                    {"path": "status", "operator": "equals", "value": "completed"},
                    {"path": "output", "operator": "non_empty"},
                ]},
                "budget": {
                    "max_attempts": 1,
                    "max_model_turns": 1,
                    "max_tool_calls": 0,
                    "time_limit_seconds": 30,
                },
                "stop_conditions": ["The requested source is unavailable."],
            }],
        }
        self.register_session_input("task-model-plan", "input-plan-001", objective)
        request_result = {}
        finished = threading.Event()
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-model-plan",
            "input_id": "input-plan-001",
            "objective": objective,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }

        def invoke_planner():
            try:
                request_result["http"] = self.request(
                    "POST", "/api/model/plan", body=json.dumps(payload), headers=headers,
                )
            except Exception as error:
                request_result["error"] = error
            finally:
                finished.set()

        worker = threading.Thread(target=invoke_planner, daemon=True)
        worker.start()
        deadline = time.monotonic() + 3
        provider_request = None
        while time.monotonic() < deadline and provider_request is None:
            status, body = self.request(
                "POST", "/api/model/poll",
                body=json.dumps({
                    "task_id": "task-model-plan",
                    "extension_id": "test-extension-id",
                    "token": "local-test-token",
                }),
                headers=headers,
            )
            self.assertEqual(status, 200, body.decode())
            provider_request = json.loads(body)["request"]
            if provider_request is None:
                time.sleep(0.01)
        self.assertIsNotNone(provider_request, "TaskPlanner did not enqueue a provider request.")
        self.assertEqual(provider_request["envelope"]["protocol"], "CYBER_MODEL_EXCHANGE_V1")
        self.assertIn("planning-only", provider_request["envelope"]["messages"][0]["content"].lower()
                      + provider_request["envelope"]["messages"][1]["content"].lower())
        status, body = self.request(
            "POST", "/api/model/respond",
            body=json.dumps({
                "task_id": "task-model-plan",
                "request_id": provider_request["request_id"],
                "response": {"protocol": "CYBER_MODEL_RESPONSE_V1", "content": json.dumps(plan)},
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(finished.wait(3), "Planner HTTP request did not finish.")
        worker.join(timeout=1)
        self.assertNotIn("error", request_result)
        status, body = request_result["http"]
        self.assertEqual(status, 200, body.decode())
        result = json.loads(body)
        self.assertTrue(result["planning_only"])
        self.assertFalse(result["execution_started"])
        self.assertEqual(result["plan"]["plan_id"], plan["plan_id"])
        self.assertEqual(result["task_steps"][0]["allowed_tools"], [])
        self.assertEqual(result["task_steps"][0]["budget"]["max_tool_calls"], 0)
        self.assertEqual(self.server.chatgpt_web_transport.pending_count("task-model-plan"), 0)

        # An identical input retry returns the stored plan and does not ask the provider again.
        status, body = self.request(
            "POST", "/api/model/plan", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["duplicate"])

    def test_chatgpt_web_planner_rejects_tool_requests_and_bad_auth(self):
        self.start_extension_session("autonomous", "task-model-plan-block")
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-model-plan-block",
            "input_id": "input-plan-block",
            "objective": "Inspect a source file",
            "extension_id": "test-extension-id",
            "token": "wrong-token",
        }
        status, _ = self.request(
            "POST", "/api/model/plan", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)

        payload["token"] = "local-test-token"
        self.register_session_input(
            "task-model-plan-block", "input-plan-block", payload["objective"]
        )
        request_result = {}
        finished = threading.Event()

        def invoke_planner():
            request_result["http"] = self.request(
                "POST", "/api/model/plan", body=json.dumps(payload), headers=headers,
            )
            finished.set()

        worker = threading.Thread(target=invoke_planner, daemon=True)
        worker.start()
        deadline = time.monotonic() + 3
        provider_request = None
        while time.monotonic() < deadline and provider_request is None:
            status, body = self.request(
                "POST", "/api/model/poll",
                body=json.dumps({
                    "task_id": "task-model-plan-block",
                    "extension_id": "test-extension-id",
                    "token": "local-test-token",
                }),
                headers=headers,
            )
            self.assertEqual(status, 200, body.decode())
            provider_request = json.loads(body)["request"]
            if provider_request is None:
                time.sleep(0.01)
        self.assertIsNotNone(provider_request)
        invalid_plan = {
            "schema": "cyber-ia2-plan-v1",
            "schema_version": 1,
            "plan_id": "chatgpt-web-plan-invalid",
            "objective": payload["objective"],
            "assumptions": [],
            "knowledge_assessment": {"available_skills": ["IMPLEMENTATION"], "gaps": []},
            "research": {"required": False, "questions": []},
            "subtasks": [{
                "id": "inspect", "objective": "Inspect", "description": "Inspect.",
                "depends_on": [], "skill_ids": ["IMPLEMENTATION"],
                "agent_role": "inspector", "required_capabilities": [],
                "allowed_tools": ["shell.exec"], "expected_evidence": ["source"],
                "acceptance": {"checks": [{"path": "output", "operator": "non_empty"}]},
                "budget": {"max_attempts": 1, "max_model_turns": 1,
                           "max_tool_calls": 0, "time_limit_seconds": 30},
                "stop_conditions": ["Unavailable."],
            }],
        }
        status, body = self.request(
            "POST", "/api/model/respond",
            body=json.dumps({
                "task_id": "task-model-plan-block",
                "request_id": provider_request["request_id"],
                "response": {"protocol": "CYBER_MODEL_RESPONSE_V1", "content": json.dumps(invalid_plan)},
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(finished.wait(3))
        worker.join(timeout=1)
        status, body = request_result["http"]
        self.assertEqual(status, 422, body.decode())
        result = json.loads(body)
        self.assertTrue(result["blocked"])
        self.assertTrue(result["planning_only"])
        self.assertIn("unavailable", result["error"].lower())

    def test_model_transport_rejects_wrong_extension_origin(self):
        self.start_extension_session("autonomous", "task-model-origin")
        payload = {
            "task_id": "task-model-origin",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/model/poll", body=json.dumps(payload),
            headers={"Origin": "chrome-extension://attacker", "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 403)

    def test_extension_command_executes_git_status_and_is_idempotent(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-http")
        self.assertEqual(session_status, 200, session_body.decode())
        command = build_command("task-http", "action-http")
        payload = {
            "command": command,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        first = json.loads(body)["result"]
        self.assertEqual(first["estado"], "completado")
        self.assertIn("status", first["resultado"])

        status, body = self.request(
            "POST", "/api/command", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        second = json.loads(body)["result"]
        self.assertTrue(second["repetida"])
        self.assertEqual(second["resultado"], first["resultado"])

    def test_extension_command_is_disabled_without_explicit_opt_in(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-http")
        self.assertEqual(session_status, 200, session_body.decode())
        command = build_command("task-http", "action-disabled")
        payload = {
            "command": command,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        os.environ["CYBER_CHROME_COMMANDS_ENABLED"] = "0"
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)
        self.assertIn(b"disabled", body)
        os.environ["CYBER_CHROME_COMMANDS_ENABLED"] = "1"

    def test_supervised_session_cannot_execute_without_approval(self):
        session_status, session_body = self.start_extension_session("supervised", "task-supervised")
        self.assertEqual(session_status, 200, session_body.decode())
        payload = {
            "command": build_command("task-supervised", "action-1"),
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(payload),
            headers={
                "Origin": "chrome-extension://test-extension-id",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 403)
        self.assertIn(b"explicitly approved", body)

    def test_supervised_action_executes_only_after_backend_records_approval(self):
        session_status, session_body = self.start_extension_session("supervised", "task-approval")
        self.assertEqual(session_status, 200, session_body.decode())
        command = build_command("task-approval", "action-approved")
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        command_payload = {
            "command": command,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(command_payload), headers=headers,
        )
        self.assertEqual(status, 403)
        self.assertIn(b"not been explicitly approved", body)
        approval_payload = {
            "task_id": "task-approval",
            "action_id": "action-approved",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/session/approve", body=json.dumps(approval_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["approved"])
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(command_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertEqual(json.loads(body)["result"]["estado"], "completado")

    def test_autonomous_session_rejects_human_approval_endpoint(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-no-approval")
        self.assertEqual(session_status, 200, session_body.decode())
        payload = {
            "task_id": "task-no-approval",
            "action_id": "action-1",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/session/approve", body=json.dumps(payload),
            headers={
                "Origin": "chrome-extension://test-extension-id",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 403)
        self.assertIn(b"only valid in supervised mode", body)

    def test_stopped_autonomous_session_rejects_new_actions(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-stopped")
        self.assertEqual(session_status, 200, session_body.decode())
        stop_payload = {
            "task_id": "task-stopped",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, body = self.request(
            "POST", "/api/session/stop", body=json.dumps(stop_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        command_payload = {
            "command": build_command("task-stopped", "action-after-stop"),
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(command_payload), headers=headers,
        )
        self.assertEqual(status, 403)
        self.assertIn(b"No active CYBER session", body)

    def test_session_rejects_parallel_action_while_one_is_running(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-parallel")
        self.assertEqual(session_status, 200, session_body.decode())
        entered = threading.Event()
        release = threading.Event()
        first_result = {}

        def slow_execute(command, workspace, database):
            entered.set()
            release.wait(3)
            return {"protocolo": "CYBER_RESULT_V1", "estado": "completado"}

        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        first_payload = {
            "command": build_command("task-parallel", "action-first"),
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        second_payload = {
            "command": build_command("task-parallel", "action-second"),
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        def send_first():
            first_result["response"] = self.request(
                "POST", "/api/command", body=json.dumps(first_payload), headers=headers,
            )

        with patch.object(web_app, "execute_command", side_effect=slow_execute):
            thread = threading.Thread(target=send_first)
            thread.start()
            self.assertTrue(entered.wait(2))
            status, body = self.request(
                "POST", "/api/command", body=json.dumps(second_payload), headers=headers,
            )
            self.assertEqual(status, 409, body.decode())
            self.assertIn(b"already executing", body)
            release.set()
            thread.join(3)
        self.assertEqual(first_result["response"][0], 200)
    def test_extension_command_rejects_invalid_authentication_and_origin(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-http")
        self.assertEqual(session_status, 200, session_body.decode())
        command = build_command("task-http", "action-auth")
        payload = {
            "command": command,
            "extension_id": "test-extension-id",
            "token": "wrong-token",
        }
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, _ = self.request(
            "POST", "/api/command", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)
        headers["Origin"] = "chrome-extension://attacker"
        payload["token"] = "local-test-token"
        status, _ = self.request(
            "POST", "/api/command", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)

    def test_session_endpoint_returns_explicit_contract_for_both_modes(self):
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        for mode, autonomous, approval in (
            ("supervised", False, True),
            ("autonomous", True, False),
        ):
            payload = {
                "mode": mode,
                "objective": "Inspect repository state",
                "task_id": "task-" + mode,
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }
            status, body = self.request(
                "POST", "/api/session", body=json.dumps(payload), headers=headers,
            )
            self.assertEqual(status, 200, body.decode())
            data = json.loads(body)
            contract = data["contract"]
            self.assertEqual(contract["protocol"], "CYBER_GPT_SESSION_V1")
            self.assertEqual(contract["mode"], mode)
            self.assertEqual(contract["policy"]["autonomous_execution"], autonomous)
            self.assertEqual(contract["policy"]["human_approval_per_action"], approval)
            self.assertEqual(contract["policy"]["allowed_tools"], ["git.status"])
            self.assertIn("CONTRATO ESTRUCTURADO", data["message"])

    def test_session_endpoint_rejects_bad_mode_objective_and_auth(self):
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "mode": "unrestricted",
            "objective": "Do anything",
            "task_id": "task-bad",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/session", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 400)
        payload["mode"] = "autonomous"
        payload["token"] = "wrong-token"
        status, _ = self.request(
            "POST", "/api/session", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)
        payload["token"] = "local-test-token"
        payload["objective"] = " "
        status, _ = self.request(
            "POST", "/api/session", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 400)

    def test_active_session_accepts_deduplicated_user_inputs_without_changing_policy(self):
        session_status, session_body = self.start_extension_session("autonomous", "task-live-input")
        self.assertEqual(session_status, 200, session_body.decode())
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-live-input",
            "input_id": "input-1",
            "text": "CYBER: Prioriza revisar el estado de la rama actual.",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/session/input", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["accepted"])

        status, body = self.request(
            "POST", "/api/session/input", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["duplicate"])

        command = build_command("task-live-input", "action-after-input")
        command_payload = {
            "command": command,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/command", body=json.dumps(command_payload), headers=headers,
        )
        self.assertEqual(status, 200, body.decode())
        self.assertEqual(json.loads(body)["result"]["estado"], "completado")

    def test_active_session_user_input_rejects_invalid_auth_and_oversized_text(self):
        self.start_extension_session("autonomous", "task-live-input-invalid")
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-live-input-invalid",
            "input_id": "input-invalid",
            "text": "CYBER: " + "x" * 8001,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/session/input", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 400)
        self.assertIn(b"8000 characters", body)

        payload["text"] = "valid instruction"
        payload["token"] = "wrong-token"
        status, _ = self.request(
            "POST", "/api/session/input", body=json.dumps(payload), headers=headers,
        )
        self.assertEqual(status, 403)

    def test_refuses_non_loopback_bind(self):
        with self.assertRaises(ValueError):
            create_server(self.workspace, host="0.0.0.0", port=0)


if __name__ == "__main__":
    unittest.main()
