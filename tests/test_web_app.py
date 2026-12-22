import http.client
import json
import os
import subprocess
import tempfile
import threading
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


    def activate_session(self, task_id):
        payload = {
            "task_id": task_id, "input_id": "activation-" + task_id,
            "text": "NEXUS-7 ACTIVAR CYBER",
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, body = self.request(
            "POST", "/api/session/input", body=json.dumps(payload),
            headers={"Origin": "chrome-extension://test-extension-id", "Content-Type": "text/plain"},
        )
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["activated"])

    def start_extension_session(self, mode, task_id, *, activate=True):
        payload = {
            "mode": mode,
            "objective": "Inspect repository state",
            "task_id": task_id,
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        response = self.request(
            "POST", "/api/session", body=json.dumps(payload),
            headers={
                "Origin": "chrome-extension://test-extension-id",
                "Content-Type": "text/plain",
            },
        )
        if activate and response[0] == 200:
            self.activate_session(task_id)
        return response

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
            self.assertTrue(contract["live_user_input"]["activation_required"])
            self.assertEqual(contract["live_user_input"]["activation_phrase"], "NEXUS-7 ACTIVAR CYBER")
            self.assertEqual(contract["live_user_input"]["instruction_prefix"], "CYBER:")
            self.assertTrue(contract["live_user_input"]["normal_messages_ignored"])
            self.assertIn("CONTRATO ESTRUCTURADO", data["message"])
            self.assertIn("NEXUS-7 ACTIVAR CYBER", data["message"])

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

    def test_command_and_approval_are_blocked_until_exact_activation(self):
        session_status, session_body = self.start_extension_session(
            "supervised", "task-before-activation", activate=False
        )
        self.assertEqual(session_status, 200, session_body.decode())
        headers = {"Origin": "chrome-extension://test-extension-id", "Content-Type": "text/plain"}
        command = build_command("task-before-activation", "action-before-activation")
        command_payload = {
            "command": command, "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, body = self.request("POST", "/api/command",
            body=json.dumps(command_payload), headers=headers)
        self.assertEqual(status, 403)
        self.assertIn(b"activation is required", body)
        approval_payload = {
            "task_id": "task-before-activation", "action_id": command["action_id"],
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, body = self.request("POST", "/api/session/approve",
            body=json.dumps(approval_payload), headers=headers)
        self.assertEqual(status, 403)
        self.assertIn(b"activation is required", body)
        wrong = {
            "task_id": "task-before-activation", "input_id": "wrong-activation",
            "text": "NEXUS-7 ACTIVAR CYBER!", "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request("POST", "/api/session/input",
            body=json.dumps(wrong), headers=headers)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["accepted"])
        correct = dict(wrong, input_id="correct-activation", text="NEXUS-7 ACTIVAR CYBER")
        status, body = self.request("POST", "/api/session/input",
            body=json.dumps(correct), headers=headers)
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["activated"])
        status, body = self.request("POST", "/api/session/approve",
            body=json.dumps(approval_payload), headers=headers)
        self.assertEqual(status, 200, body.decode())
        status, body = self.request("POST", "/api/command",
            body=json.dumps(command_payload), headers=headers)
        self.assertEqual(status, 200, body.decode())

    def test_normal_live_input_is_ignored_and_cyber_prefix_is_required(self):
        self.start_extension_session("autonomous", "task-prefix-filter")
        headers = {"Origin": "chrome-extension://test-extension-id", "Content-Type": "text/plain"}
        ordinary = {
            "task_id": "task-prefix-filter", "input_id": "ordinary-input",
            "text": "Please do something", "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, body = self.request("POST", "/api/session/input",
            body=json.dumps(ordinary), headers=headers)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ignored"])
        self.assertFalse(json.loads(body)["accepted"])
        cyber = dict(ordinary, input_id="cyber-input", text="CYBER: Inspect current branch.")
        status, body = self.request("POST", "/api/session/input",
            body=json.dumps(cyber), headers=headers)
        self.assertEqual(status, 200, body.decode())
        self.assertTrue(json.loads(body)["accepted"])
        self.assertTrue(json.loads(body)["activated"])

    def test_active_session_user_input_rejects_invalid_auth_and_oversized_text(self):
        self.start_extension_session("autonomous", "task-live-input-invalid")
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-live-input-invalid",
            "input_id": "input-invalid",
            "text": "x" * 8001,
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
