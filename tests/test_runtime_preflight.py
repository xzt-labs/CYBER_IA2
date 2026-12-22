import json
import tempfile
import unittest
from unittest.mock import patch

from runtime_preflight import run_preflight, _check_ollama


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit=-1):
        return self.payload


class RuntimePreflightTests(unittest.TestCase):
    def test_ready_preflight_reports_local_agent_but_blocks_full_controller(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("runtime_preflight.sys.version_info", (3, 12, 1)):
                with patch("runtime_preflight._check_dependencies",
                           return_value={"status": "ready", "missing": []}):
                    report = run_preflight(
                        directory, "qwen3.5:9b",
                        opener=lambda *args, **kwargs: _Response(
                            json.dumps({"models": [{"name": "qwen3.5:9b"}]}).encode()
                        ),
                    )
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["local_agent"]["status"], "available_to_instantiate")
        self.assertEqual(report["autonomous_controller"]["status"], "blocked")
        self.assertIn("production source-authenticator adapter",
                      report["autonomous_controller"]["missing_dependencies"])

    def test_unreachable_ollama_blocks_preflight(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("runtime_preflight.sys.version_info", (3, 12, 1)), \
                 patch("runtime_preflight._check_dependencies",
                       return_value={"status": "ready", "missing": []}):
                report = run_preflight(
                    directory, "qwen3.5:9b",
                    opener=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("offline")),
                )
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["checks"]["ollama"]["status"], "blocked")

    def test_missing_model_blocks_preflight(self):
        result = _check_ollama(
            "http://127.0.0.1:11434", "qwen3.5:9b",
            opener=lambda *args, **kwargs: _Response(b'{"models":[{"name":"other:latest"}]}'),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("not installed", result["detail"])

    def test_missing_dependency_blocks_preflight(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("runtime_preflight.sys.version_info", (3, 12, 1)), \
                 patch("runtime_preflight._check_dependencies",
                       return_value={"status": "blocked", "missing": ["cryptography"]}):
                report = run_preflight(
                    directory, "model",
                    opener=lambda *args, **kwargs: _Response(b'{"models":[{"name":"model"}]}'),
                )
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["checks"]["dependencies"]["missing"], ["cryptography"])

    def test_missing_workspace_blocks_preflight_without_external_network_access(self):
        report = run_preflight(
            "/definitely/not/a/cyber-workspace", "model",
            base_url="https://example.com:11434",
        )
        self.assertEqual(report["checks"]["workspace"]["status"], "blocked")
        self.assertEqual(report["checks"]["ollama"]["status"], "blocked")

    def test_remote_ollama_url_is_rejected_without_calling_opener(self):
        opener = unittest.mock.Mock()
        result = _check_ollama("https://example.com:11434", "model", opener=opener)
        self.assertEqual(result["status"], "blocked")
        opener.assert_not_called()

    def test_invalid_ollama_response_fails_closed(self):
        result = _check_ollama(
            "http://127.0.0.1:11434", "model",
            opener=lambda *args, **kwargs: _Response(b"not-json"),
        )
        self.assertEqual(result["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
