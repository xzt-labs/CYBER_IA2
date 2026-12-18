import tempfile
import unittest
from pathlib import Path

from agent_runtime import (
    build_independent_evidence_verifier,
    build_ollama_workspace_agent,
    build_supervised_ollama_workspace_agent,
)
from evidence_sources import LocalFileEvidenceSource
from independent_verifier import evidence_sha256


class AgentRuntimeTests(unittest.TestCase):
    def test_factory_connects_ollama_and_workspace_tools_to_designated_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "example.txt").write_text("agent workspace", encoding="utf-8")
            agent = build_ollama_workspace_agent(
                "researcher", "qwen3.5:9b", directory,
                base_url="http://127.0.0.1:11434",
            )
            self.assertEqual(agent.agent_id, "researcher")
            self.assertEqual(agent.provider, "ollama")
            self.assertEqual(agent.model, "qwen3.5:9b")
            names = [item["name"] for item in agent.runtime.registry.discover("researcher")]
            self.assertIn("workspace.read_text", names)
            self.assertIn("git.status", names)
            self.assertNotIn("network.snapshot", names)
            self.assertEqual(agent.runtime.registry.discover("other-agent"), [])

    def test_factory_can_opt_in_to_local_network_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = build_ollama_workspace_agent(
                "network-auditor", "model", directory,
                include_network_diagnostics=True,
            )
            names = [item["name"] for item in agent.runtime.registry.discover("network-auditor")]
            self.assertIn("network.snapshot", names)
            self.assertNotIn("network.connectivity", names)

    def test_external_network_probes_are_opt_in_and_approval_gated(self):
        with tempfile.TemporaryDirectory() as directory:
            agent = build_ollama_workspace_agent(
                "network-auditor", "model", directory,
                include_external_network_probes=True,
            )
            spec = agent.runtime.registry.get("network.connectivity")
            self.assertTrue(spec.approval_required)
            self.assertEqual(spec.risk, "medium")

    def test_factory_rejects_mismatched_agent_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                build_ollama_workspace_agent(
                    "researcher", "model", directory, allowed_tool_agents={"writer"}
                )

    def test_verifier_factory_uses_only_administrator_supplied_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "evidence.txt").write_text("trusted observation", encoding="utf-8")
            source = LocalFileEvidenceSource("local-a", "host-a", directory)
            try:
                registry, verifier = build_independent_evidence_verifier([source])
                evidence = registry.observe("local-a", "evidence.txt")
                report = verifier.verify({"claims": [{
                    "id": "claim-1", "statement": "observation exists",
                    "evidence": [evidence],
                }]})
                self.assertEqual(registry.source_ids, ("local-a",))
                self.assertEqual(report["status"], "indeterminate")
                self.assertEqual(report["claims"][0]["support_source_count"], 1)
            finally:
                source.close()

    def test_verifier_factory_rejects_empty_or_weak_source_configuration(self):
        with self.assertRaises(ValueError):
            build_independent_evidence_verifier([])
        with tempfile.TemporaryDirectory() as directory:
            source = LocalFileEvidenceSource("local-a", "host-a", directory)
            try:
                with self.assertRaises(ValueError):
                    build_independent_evidence_verifier(
                        [source], min_independent_sources=0
                    )
            finally:
                source.close()

    def test_supervised_runtime_composes_agent_and_independent_verifier(self):
        with tempfile.TemporaryDirectory() as directory:
            source = LocalFileEvidenceSource("local-a", "host-a", directory)
            try:
                supervised = build_supervised_ollama_workspace_agent(
                    "researcher", "model", directory,
                    evidence_source_adapters=[source],
                )
                self.assertIs(supervised.executor, supervised.agent_executor)
                self.assertIsNotNone(supervised.evidence_verifier)
                self.assertEqual(supervised.evidence_sources.source_ids, ("local-a",))
                self.assertEqual(supervised.max_attempts, 3)
                self.assertTrue(supervised.require_acceptance)
            finally:
                source.close()

    def test_supervised_runtime_does_not_expose_source_registry_as_model_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            source = LocalFileEvidenceSource("local-a", "host-a", directory)
            try:
                supervised = build_supervised_ollama_workspace_agent(
                    "researcher", "model", directory,
                    evidence_source_adapters=[source],
                )
                names = [item["name"] for item in supervised.agent_executor.runtime.registry.discover("researcher")]
                self.assertNotIn("evidence.observe", names)
                self.assertNotIn("evidence.register", names)
            finally:
                source.close()


if __name__ == "__main__":
    unittest.main()
