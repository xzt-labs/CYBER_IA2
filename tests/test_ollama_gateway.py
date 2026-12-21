import io
import json
import unittest

from ollama_gateway import ModelGatewayError, OllamaGateway


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.stream = io.BytesIO(payload)
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, size=-1):
        return self.payload[:size]
    def readline(self, size=-1):
        return self.stream.readline(size)


class OllamaGatewayTests(unittest.TestCase):
    def test_normalizes_text_and_tool_calls(self):
        captured = {}
        payload = {"message": {"content": "Need a tool", "tool_calls": [
            {"id": "c1", "function": {"name": "notes.search", "arguments": {"query": "x"}}}
        ]}, "done": True, "prompt_eval_count": 7, "eval_count": 3}
        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data)
            captured["timeout"] = timeout
            return FakeResponse(json.dumps(payload).encode())
        response = OllamaGateway("qwen3.5:9b", opener=opener).generate(
            [{"role": "user", "content": "hello"}], tools=[{"type": "function"}])
        self.assertEqual(response.content, "Need a tool")
        self.assertEqual(response.tool_calls[0].name, "notes.search")
        self.assertEqual(response.tool_calls[0].arguments, {"query": "x"})
        self.assertEqual(response.raw_metadata["prompt_eval_count"], 7)
        self.assertEqual(response.raw_metadata["eval_count"], 3)
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/api/chat")
        self.assertEqual(captured["body"]["model"], "qwen3.5:9b")
        self.assertFalse(captured["body"]["stream"])

    def test_stream_observer_fires_on_first_non_empty_token(self):
        captured = {}
        observed = []
        chunks = [
            {"message": {"content": ""}, "done": False},
            {"message": {"content": "first"}, "done": False},
            {"message": {"content": " second"}, "done": False},
            {"message": {"content": ""}, "done": True, "eval_count": 2},
        ]
        def opener(request, timeout):
            captured["body"] = json.loads(request.data)
            return FakeResponse(b"".join(
                (json.dumps(chunk) + "\n").encode() for chunk in chunks
            ))
        response = OllamaGateway("fixture", opener=opener).generate_with_timeout(
            [{"role": "user", "content": "test"}], timeout_seconds=5,
            on_first_token=lambda: observed.append("token"),
        )
        self.assertTrue(captured["body"]["stream"])
        self.assertEqual(observed, ["token"])
        self.assertEqual(response.content, "first second")
        self.assertEqual(response.raw_metadata["eval_count"], 2)

    def test_stream_observer_fires_on_thinking_without_exposing_it_as_content(self):
        observed = []
        chunks = [
            {"message": {"content": "", "thinking": "reasoning"}, "done": False},
            {"message": {"content": "", "thinking": " continues"}, "done": False},
            {"message": {"content": ""}, "done": True, "eval_count": 4},
        ]
        payload = b"".join((json.dumps(chunk) + "\n").encode() for chunk in chunks)
        gateway = OllamaGateway("fixture", opener=lambda *a, **k: FakeResponse(payload))
        response = gateway.generate_with_timeout(
            [{"role": "user", "content": "test"}], timeout_seconds=5,
            on_first_token=lambda: observed.append("activity"),
        )
        self.assertEqual(observed, ["activity"])
        self.assertEqual(response.content, "")
        self.assertEqual(response.raw_metadata["eval_count"], 4)

    def test_stream_without_thinking_or_content_is_rejected(self):
        payload = (json.dumps({"message": {"content": "", "thinking": ""}, "done": True}) + "\n").encode()
        gateway = OllamaGateway("fixture", opener=lambda *a, **k: FakeResponse(payload))
        with self.assertRaises(ModelGatewayError):
            gateway.generate_with_timeout(
                [{"role": "user", "content": "test"}], timeout_seconds=5,
                on_first_token=lambda: None,
            )

    def test_rejects_malformed_response(self):
        gateway = OllamaGateway("model", opener=lambda *a, **k: FakeResponse(b"{}"))
        with self.assertRaises(ModelGatewayError):
            gateway.generate([{"role": "user", "content": "x"}])


    def test_generate_with_timeout_uses_the_smaller_call_deadline(self):
        calls = []
        payload = {"message": {"content": "ok", "tool_calls": []}, "done": True}
        def opener(request, timeout):
            calls.append(timeout)
            return FakeResponse(json.dumps(payload).encode())
        gateway = OllamaGateway("fixture-model", timeout=30, opener=opener)
        response = gateway.generate_with_timeout(
            [{"role": "user", "content": "test"}], timeout_seconds=2.5
        )
        self.assertEqual(response.content, "ok")
        self.assertEqual(calls, [2.5])
        gateway.generate([{"role": "user", "content": "test"}])
        self.assertEqual(calls[-1], 30)


    def test_rejects_non_finite_or_non_positive_deadlines(self):
        gateway = OllamaGateway("fixture-model", opener=lambda *args, **kwargs: None)
        for invalid in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    gateway.generate_with_timeout(
                        [{"role": "user", "content": "test"}],
                        timeout_seconds=invalid,
                    )

    def test_requires_messages(self):
        with self.assertRaises(ValueError):
            OllamaGateway("model").generate([])


    def test_stream_chunk_observer_receives_content_and_thinking_fragments(self):
        observed = []
        chunks = [
            {"message": {"content": "", "thinking": "plan"}, "done": False},
            {"message": {"content": "{\\"a\\":", "thinking": ""}, "done": False},
            {"message": {"content": "1}", "thinking": ""}, "done": True, "eval_count": 2},
        ]
        payload = b"".join((json.dumps(chunk) + "\\n").encode() for chunk in chunks)
        gateway = OllamaGateway("fixture", opener=lambda *a, **k: FakeResponse(payload))
        response = gateway.generate_with_timeout(
            [{"role": "user", "content": "test"}], timeout_seconds=5,
            on_chunk=lambda thinking, content: observed.append((thinking, content)),
        )
        self.assertEqual(observed, [("plan", ""), ("", "{\\"a\\":"), ("", "1}")])
        self.assertEqual(response.content, '{"a":1}')


if __name__ == "__main__":
    unittest.main()
