import hashlib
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
from chrome_task_service import ChromeTaskService
from execution_ledger import ExecutionLedger
import web_app
from web_app import create_server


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


class ChromeAdapterWebTests(unittest.TestCase):
    def setUp(self):
        self.previous_key = os.environ.get("OPENAI_API_KEY")
        self.previous_model = os.environ.get("OPENAI_MODEL")
        self.previous_extension_id = os.environ.get("CYBER_CHROME_EXTENSION_ID")
        self.previous_extension_token = os.environ.get("CYBER_CHROME_EXTENSION_TOKEN")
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

    def test_session_stop_cancels_chatgpt_provider_wait_during_task_planning(self):
        previous_enabled = os.environ.get("CYBER_CHROME_TASKS_ENABLED")
        os.environ["CYBER_CHROME_TASKS_ENABLED"] = "1"
        created_services = []

        class Executor:
            provider = "test-executor"
            model = "test-model"
            def execute(self, task, step):
                return {"status": "completed", "output": "read-only test result"}

        class Verifier:
            verifier_id = "web-stop-test-verifier"
            min_independent_sources = 2
            def verify(self, result):
                return {
                    "status": "verified", "verifier_id": self.verifier_id,
                    "min_independent_sources": self.min_independent_sources,
                }

        def runtime_factory(**kwargs):
            service = ChromeTaskService(
                session_task_id=kwargs["session_task_id"],
                mode=kwargs["mode"],
                planner_gateway=kwargs["planner_gateway"],
                executors_by_role={"git_inspector": Executor()},
                evidence_verifier=Verifier(),
                available_tools=("git.status",),
                allowed_tools_by_role={"git_inspector": ("git.status",)},
                checkpoint_root=kwargs["checkpoint_root"],
                ledger=ExecutionLedger(kwargs["ledger_path"]),
                max_subtasks=1, max_total_tool_calls=1, max_attempts=1,
            )
            created_services.append(service)
            return service

        server = create_server(
            self.workspace, port=0, task_runtime_factory=runtime_factory,
            task_checkpoint_root=Path(self.tmp.name) / "stop-checkpoints",
            ledger_path=Path(self.tmp.name) / "stop-ledger.sqlite3",
        )
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        port = server.server_port

        def request(path, payload):
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            connection.request(
                "POST", path, body=json.dumps(payload),
                headers={
                    "Origin": "chrome-extension://test-extension-id",
                    "Content-Type": "text/plain",
                },
            )
            response = connection.getresponse()
            body = response.read()
            status = response.status
            connection.close()
            return status, body

        task_id = "task-stop-provider-wait"
        input_id = "input-stop-provider-wait"
        try:
            status, body = request("/api/session", {
                "mode": "autonomous", "objective": "Inspect repository state",
                "task_id": task_id, "extension_id": "test-extension-id",
                "token": "local-test-token",
            })
            self.assertEqual(status, 200, body.decode())
            status, body = request("/api/session/activate", {
                "task_id": task_id, "phrase": "NEXUS-7 ACTIVAR CYBER",
                "extension_id": "test-extension-id", "token": "local-test-token",
            })
            self.assertEqual(status, 200, body.decode())
            status, body = request("/api/session/input", {
                "task_id": task_id, "input_id": input_id,
                "text": "CYBER: Inspect the configured repository and report its Git status.",
                "extension_id": "test-extension-id", "token": "local-test-token",
            })
            self.assertEqual(status, 200, body.decode())

            submit_result = {}
            def submit():
                submit_result["response"] = request("/api/task/submit", {
                    "task_id": task_id, "input_id": input_id,
                    "objective": "Inspect the configured repository and report its Git status.",
                    "extension_id": "test-extension-id", "token": "local-test-token",
                })
            submitter = threading.Thread(target=submit, daemon=True)
            submitter.start()

            transport = server.chatgpt_web_transport
            deadline = time.monotonic() + 2
            while transport.pending_count(task_id) == 0 and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertEqual(transport.pending_count(task_id), 1)
            self.assertEqual(len(created_services), 1)

            stop_status, stop_body = request("/api/session/stop", {
                "task_id": task_id, "extension_id": "test-extension-id",
                "token": "local-test-token",
            })
            self.assertEqual(stop_status, 200, stop_body.decode())
            submitter.join(2)
            self.assertFalse(submitter.is_alive())
            self.assertEqual(transport.pending_count(task_id), 0)
            execution_id = "chrome-" + hashlib.sha256(
                (task_id + ":" + input_id).encode("utf-8")
            ).hexdigest()[:40]
            self.assertTrue(created_services[0]._cancellation_event(execution_id).is_set())
            self.assertIn(submit_result["response"][0], {409, 422})
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=2)
            if previous_enabled is None:
                os.environ.pop("CYBER_CHROME_TASKS_ENABLED", None)
            else:
                os.environ["CYBER_CHROME_TASKS_ENABLED"] = previous_enabled

    def test_session_task_id_cannot_be_reused_after_stop(self):
        task_id = "task-session-id-reuse"
        status, body = self.start_extension_session("autonomous", task_id)
        self.assertEqual(status, 200, body.decode())

        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        status, stopped = self.request(
            "POST", "/api/session/stop",
            body=json.dumps({
                "task_id": task_id,
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 200, stopped.decode())

        status, duplicate = self.request(
            "POST", "/api/session",
            body=json.dumps({
                "mode": "autonomous",
                "objective": "Inspect repository state",
                "task_id": task_id,
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers=headers,
        )
        self.assertEqual(status, 409)
        self.assertIn(b"already been used", duplicate)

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

        task_payload = {
            "task_id": task_id, "input_id": input_payload["input_id"],
            "objective": "a different objective",
            "extension_id": "test-extension-id", "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/task/submit", body=json.dumps(task_payload), headers=headers,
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
        self.assertEqual(status, 503, body.decode())
        response_payload = json.loads(body)
        self.assertFalse(response_payload["execution_started"])
        self.assertEqual(response_payload["error"], "task_runtime_not_configured")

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

    def test_legacy_planning_only_endpoint_is_disabled(self):
        self.start_extension_session("autonomous", "task-model-plan-disabled")
        status, _ = self.request(
            "POST", "/api/model/plan",
            body=json.dumps({
                "task_id": "task-model-plan-disabled",
                "input_id": "legacy-input",
                "objective": "Legacy planning endpoint",
                "extension_id": "test-extension-id",
                "token": "local-test-token",
            }),
            headers={
                "Origin": "chrome-extension://test-extension-id",
                "Content-Type": "text/plain",
            },
        )
        self.assertEqual(status, 404)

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

    def test_legacy_direct_command_and_approval_routes_are_disabled(self):
        self.start_extension_session("supervised", "task-legacy-disabled")
        headers = {
            "Origin": "chrome-extension://test-extension-id",
            "Content-Type": "text/plain",
        }
        payload = {
            "task_id": "task-legacy-disabled",
            "extension_id": "test-extension-id",
            "token": "local-test-token",
        }
        status, _ = self.request(
            "POST", "/api/command", body=json.dumps({**payload, "command": {}}),
            headers=headers,
        )
        self.assertEqual(status, 404)
        status, _ = self.request(
            "POST", "/api/session/approve",
            body=json.dumps({**payload, "action_id": "legacy-action"}),
            headers=headers,
        )
        self.assertEqual(status, 404)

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
            self.assertEqual(contract["policy"]["human_approval_per_step"], approval)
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
