import io
import json
import unittest

from model_gateway import ModelResponse
from openai_gateway import OpenAIGateway, OpenAIGatewayError


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, size=-1):
        return self.payload[:size]


class OpenAIGatewayTests(unittest.TestCase):
    def gateway(self, opener, **kwargs):
        return OpenAIGateway(
            "gpt-test", api_key="test-secret", opener=opener, **kwargs
        )

    def test_normalizes_text_and_usage(self):
        captured = {}
        payload = {
            "status": "completed", "model": "gpt-test",
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "Respuesta final."}
            ]}],
            "usage": {"input_tokens": 12, "output_tokens": 5},
        }
        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data)
            captured["timeout"] = timeout
            return FakeResponse(json.dumps(payload).encode())
        response = self.gateway(opener, timeout=30).generate(
            [{"role": "system", "content": "Reglas"},
             {"role": "user", "content": "Hola"}]
        )
        self.assertIsInstance(response, ModelResponse)
        self.assertEqual(response.content, "Respuesta final.")
        self.assertEqual(response.provider, "openai")
        self.assertEqual(response.model, "gpt-test")
        self.assertEqual(response.raw_metadata["total_tokens"], 17)
        self.assertEqual(captured["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(captured["body"]["store"], False)
        self.assertEqual(captured["body"]["max_output_tokens"], 1200)
        self.assertEqual(captured["body"]["input"][0]["role"], "developer")
        self.assertEqual(captured["timeout"], 30)
        self.assertIn("Bearer test-secret", captured["headers"]["Authorization"])

    def test_converts_tool_schema_and_normalizes_function_call(self):
        captured = {}
        payload = {
            "status": "completed",
            "output": [{
                "id": "fc_item_1", "type": "function_call",
                "call_id": "call_1", "name": "workspace.read_text",
                "arguments": '{"path":"README.md"}',
            }],
        }
        def opener(request, timeout):
            captured["body"] = json.loads(request.data)
            return FakeResponse(json.dumps(payload).encode())
        tools = [{
            "type": "function",
            "function": {
                "name": "workspace.read_text",
                "description": "Read a file",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                    "additionalProperties": False,
                },
            },
        }]
        response = self.gateway(opener).generate(
            [{"role": "user", "content": "Read README"}], tools=tools
        )
        self.assertEqual(len(response.tool_calls), 1)
        self.assertEqual(response.tool_calls[0].id, "call_1")
        self.assertEqual(response.tool_calls[0].name, "workspace.read_text")
        self.assertEqual(response.tool_calls[0].arguments, {"path": "README.md"})
        self.assertEqual(captured["body"]["tools"][0]["name"], "workspace.read_text")
        self.assertFalse(captured["body"]["tools"][0]["strict"])
        self.assertNotIn("function", captured["body"]["tools"][0])

    def test_replays_raw_response_items_and_returns_tool_output_without_server_storage(self):
        requests = []
        first_output = [
            {"type": "reasoning", "id": "rs_1", "summary": []},
            {"type": "function_call", "id": "fc_1", "call_id": "call_1",
             "name": "git.status", "arguments": "{}"},
        ]
        second_output = [
            {"type": "message", "content": [
                {"type": "output_text", "text": "Estado consultado."}
            ]}
        ]
        payloads = [
            {"status": "completed", "output": first_output},
            {"status": "completed", "output": second_output},
        ]
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return FakeResponse(json.dumps(payloads.pop(0)).encode())

        gateway = self.gateway(opener)
        initial = [
            {"role": "system", "content": "Reglas"},
            {"role": "user", "content": "Consulta git status"},
        ]
        first = gateway.generate(initial, tools=[{
            "type": "function",
            "function": {"name": "git.status", "parameters": {
                "type": "object", "properties": {}, "additionalProperties": False
            }},
        }])
        self.assertEqual(first.tool_calls[0].id, "call_1")
        continued = initial + [
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "git.status", "arguments": {}},
            }]},
            {"role": "tool", "tool_name": "git.status", "content": '{"status":"clean"}'},
        ]
        final = gateway.generate(continued)
        self.assertEqual(final.content, "Estado consultado.")
        second_input = requests[1]["input"]
        self.assertIn({"type": "reasoning", "id": "rs_1", "summary": []}, second_input)
        self.assertIn(first_output[1], second_input)
        self.assertIn({
            "type": "function_call_output", "call_id": "call_1",
            "output": '{"status":"clean"}',
        }, second_input)
        self.assertFalse(requests[0]["store"])
        self.assertFalse(requests[1]["store"])

    def test_replays_finalization_user_prompt_after_empty_response(self):
        requests = []
        payloads = [
            {"status": "completed", "output": []},
            {"status": "completed", "output": [
                {"type": "message", "content": [
                    {"type": "output_text", "text": "Final."}
                ]}
            ]},
        ]
        def opener(request, timeout):
            requests.append(json.loads(request.data))
            return FakeResponse(json.dumps(payloads.pop(0)).encode())
        gateway = self.gateway(opener)
        initial = [{"role": "system", "content": "Rules"},
                   {"role": "user", "content": "Do task"}]
        gateway.generate(initial)
        final = gateway.generate(initial + [{
            "role": "user",
            "content": "Your previous response was empty. Provide the final report.",
        }])
        self.assertEqual(final.content, "Final.")
        self.assertIn(
            {"role": "user", "content": "Your previous response was empty. Provide the final report."},
            requests[1]["input"],
        )

    def test_rejects_tool_result_without_matching_call(self):
        gateway = self.gateway(lambda *args, **kwargs: None)
        gateway._conversation_input = [{"role": "user", "content": "x"}]
        gateway._last_messages = [{"role": "user", "content": "x"}]
        with self.assertRaises(ValueError):
            gateway._prepare_input([
                {"role": "user", "content": "x"},
                {"role": "tool", "content": "orphan"},
            ])

    def test_rejects_malformed_function_arguments(self):
        payload = {"status": "completed", "output": [{
            "type": "function_call", "call_id": "c1",
            "name": "tool.test", "arguments": "[]",
        }]}
        gateway = self.gateway(lambda *args, **kwargs: FakeResponse(json.dumps(payload).encode()))
        with self.assertRaises(OpenAIGatewayError):
            gateway.generate([{"role": "user", "content": "test"}])

    def test_rejects_failed_response_status(self):
        payload = {"status": "failed", "output": []}
        gateway = self.gateway(lambda *args, **kwargs: FakeResponse(json.dumps(payload).encode()))
        with self.assertRaisesRegex(OpenAIGatewayError, "status failed"):
            gateway.generate([{"role": "user", "content": "test"}])

    def test_rejects_incomplete_response(self):
        payload = {
            "status": "incomplete",
            "incomplete_details": {"reason": "max_output_tokens"},
            "output": [],
        }
        gateway = self.gateway(lambda *args, **kwargs: FakeResponse(json.dumps(payload).encode()))
        with self.assertRaisesRegex(OpenAIGatewayError, "incomplete"):
            gateway.generate([{"role": "user", "content": "test"}])

    def test_requires_key_and_https(self):
        with self.assertRaises(ValueError):
            OpenAIGateway("gpt-test", api_key="", opener=lambda *a, **k: None)
        with self.assertRaises(ValueError):
            OpenAIGateway("gpt-test", api_key="secret", base_url="http://localhost")

    def test_rejects_custom_https_endpoint_to_prevent_api_key_exfiltration(self):
        with self.assertRaisesRegex(ValueError, "endpoint is fixed"):
            OpenAIGateway(
                "gpt-test", api_key="secret",
                base_url="https://attacker.example/v1",
                opener=lambda *a, **k: None,
            )

    def test_options_cannot_raise_output_token_limit_above_gateway_cap(self):
        gateway = self.gateway(lambda *a, **k: None)
        with self.assertRaisesRegex(ValueError, "max_output_tokens"):
            gateway.generate(
                [{"role": "user", "content": "test"}],
                options={"max_output_tokens": 8193},
            )

    def test_validates_output_token_budget(self):
        for value in (0, -1, 8193, True, 1.5):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    OpenAIGateway("gpt-test", api_key="secret",
                                  max_output_tokens=value, opener=lambda *a, **k: None)

    def test_uses_shorter_call_timeout(self):
        observed = []
        payload = {"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "ok"}]}
        ]}
        def opener(request, timeout):
            observed.append(timeout)
            return FakeResponse(json.dumps(payload).encode())
        gateway = self.gateway(opener, timeout=60)
        gateway.generate_with_timeout(
            [{"role": "user", "content": "test"}], timeout_seconds=2.5
        )
        self.assertEqual(observed, [2.5])


if __name__ == "__main__":
    unittest.main()
