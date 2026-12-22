import unittest

from chatgpt_web_gateway import ChatGPTWebGateway, ChatGPTWebGatewayError
from model_gateway import ModelResponse, ToolCall


class ChatGPTWebGatewayTests(unittest.TestCase):
    def test_exchange_is_normalized_to_provider_neutral_response(self):
        seen = []
        def exchange(request):
            seen.append(request)
            return {
                "protocol": "CYBER_MODEL_RESPONSE_V1",
                "content": '{"schema":"plan"}',
                "tool_calls": [{"id": "call-1", "name": "lookup", "arguments": {"q": "x"}}],
            }
        gateway = ChatGPTWebGateway(exchange)
        response = gateway.generate([{"role": "user", "content": "plan"}])
        self.assertIsInstance(response, ModelResponse)
        self.assertEqual(response.provider, "chatgpt-web")
        self.assertEqual(response.model, "chatgpt-web-session")
        self.assertEqual(response.content, '{"schema":"plan"}')
        self.assertEqual(response.tool_calls, (ToolCall("call-1", "lookup", {"q": "x"}),))
        self.assertEqual(seen[0]["protocol"], "CYBER_MODEL_EXCHANGE_V1")

    def test_transport_failure_fails_closed(self):
        gateway = ChatGPTWebGateway(lambda _: (_ for _ in ()).throw(TimeoutError()))
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate([{"role": "user", "content": "plan"}])

    def test_wrong_response_protocol_is_rejected(self):
        gateway = ChatGPTWebGateway(lambda _: {"protocol": "wrong", "content": "x"})
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate([{"role": "user", "content": "plan"}])

    def test_malformed_tool_call_is_rejected(self):
        gateway = ChatGPTWebGateway(lambda _: {
            "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "",
            "tool_calls": [{"id": "x", "name": "tool", "arguments": []}],
        })
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate([{"role": "user", "content": "plan"}])

    def test_native_tool_calls_are_rejected_as_unsupported(self):
        gateway = ChatGPTWebGateway(lambda _: {
            "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "plan"
        })
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate(
                [{"role": "user", "content": "plan"}],
                tools=[{"type": "function", "name": "unsafe"}],
            )

    def test_sampling_options_are_rejected_as_unenforceable(self):
        gateway = ChatGPTWebGateway(lambda _: {
            "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "plan"
        })
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate(
                [{"role": "user", "content": "plan"}],
                options={"temperature": 0},
            )

    def test_messages_must_be_well_formed(self):
        gateway = ChatGPTWebGateway(lambda _: {})
        with self.assertRaises(ChatGPTWebGatewayError):
            gateway.generate([{"role": "user", "content": None}])


if __name__ == "__main__":
    unittest.main()
