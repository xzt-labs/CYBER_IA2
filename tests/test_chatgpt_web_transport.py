import threading
import time
import unittest

from chatgpt_web_transport import ChatGPTWebTransport, ChatGPTWebTransportError
from model_gateway import ModelResponse


class ChatGPTWebTransportTests(unittest.TestCase):
    def _start_exchange(self, transport, task_id="task-a", timeout=1.0):
        result = {}
        finished = threading.Event()

        def run():
            try:
                result["response"] = transport.exchange(
                    task_id,
                    {"protocol": "CYBER_MODEL_EXCHANGE_V1", "messages": [{"role": "user", "content": "plan"}]},
                    timeout=timeout,
                )
            except Exception as error:
                result["error"] = error
            finally:
                finished.set()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return result, finished, thread

    def _wait_for_request(self, transport, task_id="task-a"):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            request = transport.poll(task_id)
            if request is not None:
                return request
            time.sleep(0.005)
        self.fail("provider request was not queued")

    def test_request_and_response_are_correlated(self):
        transport = ChatGPTWebTransport()
        result, finished, thread = self._start_exchange(transport)
        request = self._wait_for_request(transport)
        self.assertEqual(request["protocol"], "CYBER_MODEL_REQUEST_V1")
        self.assertEqual(request["task_id"], "task-a")
        transport.respond("task-a", request["request_id"], {
            "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "plan-json"
        })
        self.assertTrue(finished.wait(1))
        thread.join()
        self.assertEqual(result["response"]["content"], "plan-json")
        self.assertEqual(result["response"]["tool_calls"], [])

    def test_task_bound_gateway_uses_correlated_transport(self):
        transport = ChatGPTWebTransport()
        gateway = transport.gateway_for_task("task-gateway", timeout=1)
        result = {}
        finished = threading.Event()

        def run():
            try:
                result["response"] = gateway.generate([{"role": "user", "content": "make a plan"}])
            except Exception as error:
                result["error"] = error
            finally:
                finished.set()

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        request = self._wait_for_request(transport, "task-gateway")
        transport.respond("task-gateway", request["request_id"], {
            "protocol": "CYBER_MODEL_RESPONSE_V1", "content": '{"plan":[]}'
        })
        self.assertTrue(finished.wait(1))
        worker.join(timeout=1)
        self.assertNotIn("error", result)
        self.assertIsInstance(result["response"], ModelResponse)
        self.assertEqual(result["response"].provider, "chatgpt-web")
        self.assertEqual(result["response"].content, '{"plan":[]}')

    def test_cross_task_response_is_rejected(self):
        transport = ChatGPTWebTransport()
        _, _, _ = self._start_exchange(transport, "task-a")
        request = self._wait_for_request(transport)
        with self.assertRaises(ChatGPTWebTransportError):
            transport.respond("task-b", request["request_id"], {
                "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "wrong task"
            })
        transport.cancel_task("task-a")

    def test_duplicate_response_is_rejected(self):
        transport = ChatGPTWebTransport()
        result, finished, _ = self._start_exchange(transport)
        request = self._wait_for_request(transport)
        response = {"protocol": "CYBER_MODEL_RESPONSE_V1", "content": "once"}
        transport.respond("task-a", request["request_id"], response)
        self.assertTrue(finished.wait(1))
        with self.assertRaises(ChatGPTWebTransportError):
            transport.respond("task-a", request["request_id"], response)

    def test_unclaimed_request_cannot_be_completed(self):
        transport = ChatGPTWebTransport()
        _, _, _ = self._start_exchange(transport)
        deadline = time.monotonic() + 1
        while transport.pending_count("task-a") == 0 and time.monotonic() < deadline:
            time.sleep(0.005)
        request_id = next(iter(transport._requests))
        with self.assertRaises(ChatGPTWebTransportError):
            transport.respond("task-a", request_id, {
                "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "early"
            })
        transport.cancel_task("task-a")

    def test_cancelled_task_rejects_future_exchange_and_wakes_waiter(self):
        transport = ChatGPTWebTransport()
        result, finished, _ = self._start_exchange(transport)
        self._wait_for_request(transport)
        transport.cancel_task("task-a")
        self.assertTrue(finished.wait(1))
        self.assertIsInstance(result["error"], ChatGPTWebTransportError)
        with self.assertRaises(ChatGPTWebTransportError):
            transport.exchange("task-a", {"messages": []}, timeout=0.1)

    def test_timeout_expires_request(self):
        transport = ChatGPTWebTransport()
        result, finished, _ = self._start_exchange(transport, timeout=0.05)
        self.assertTrue(finished.wait(1))
        self.assertIsInstance(result["error"], ChatGPTWebTransportError)
        self.assertIsNone(transport.poll("task-a"))
        self.assertEqual(transport._requests, {})
        self.assertNotIn("task-a", transport._queues)

    def test_invalid_response_shape_is_rejected(self):
        transport = ChatGPTWebTransport()
        _, _, _ = self._start_exchange(transport)
        request = self._wait_for_request(transport)
        with self.assertRaises(ChatGPTWebTransportError):
            transport.respond("task-a", request["request_id"], {
                "protocol": "CYBER_MODEL_RESPONSE_V1", "content": "x", "tool_calls": []
            })
        transport.cancel_task("task-a")

    def test_payload_size_and_json_are_validated(self):
        transport = ChatGPTWebTransport(max_payload_bytes=16)
        with self.assertRaises(ChatGPTWebTransportError):
            transport.exchange("task-a", {"message": "x" * 100}, timeout=0.1)
        with self.assertRaises(ChatGPTWebTransportError):
            transport.exchange("task-a", {"value": float("nan")}, timeout=0.1)


if __name__ == "__main__":
    unittest.main()
