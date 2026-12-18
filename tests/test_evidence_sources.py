import tempfile
import unittest
from pathlib import Path

from evidence_sources import (
    EvidenceSourceError, EvidenceSourceRegistry, LocalFileEvidenceSource,
)
from independent_verifier import IndependentEvidenceVerifier


class EvidenceSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "status.txt").write_text("service=healthy\n", encoding="utf-8")
        second_root = self.root / "independent-source"
        second_root.mkdir()
        (second_root / "status.txt").write_text("service=healthy\\n", encoding="utf-8")
        self.source_a = LocalFileEvidenceSource("local-a", "admin-a", self.root)
        self.source_b = LocalFileEvidenceSource("local-b", "admin-b", second_root)
        self.registry = EvidenceSourceRegistry([self.source_a, self.source_b])

    def tearDown(self):
        self.temp.cleanup()

    def test_observation_is_bound_to_configured_source_and_content(self):
        item = self.registry.observe("local-a", "status.txt")
        self.assertEqual(item["source_id"], "local-a")
        self.assertEqual(item["independence_group"], "admin-a")
        self.assertTrue(self.registry.authenticate(item))

    def test_changed_file_invalidates_prior_evidence(self):
        item = self.registry.observe("local-a", "status.txt")
        (self.root / "status.txt").write_text("service=down\n", encoding="utf-8")
        self.assertFalse(self.registry.authenticate(item))

    def test_model_cannot_forge_independence_group_or_method(self):
        item = self.registry.observe("local-a", "status.txt")
        item["independence_group"] = "admin-b"
        self.assertFalse(self.registry.authenticate(item))
        item = self.registry.observe("local-a", "status.txt")
        item["method"] = "internet_search"
        self.assertFalse(self.registry.authenticate(item))

    def test_unknown_sources_do_not_authenticate(self):
        self.assertFalse(self.registry.authenticate({
            "source_id": "invented", "independence_group": "admin-x",
            "method": "claimed", "reference": "status.txt",
        }))

    def test_path_escape_and_symlink_are_rejected(self):
        with self.assertRaises(EvidenceSourceError):
            self.registry.observe("local-a", "../outside.txt")
        outside = self.root.parent / (self.root.name + "-outside.txt")
        outside.write_text("secret", encoding="utf-8")
        try:
            (self.root / "link.txt").symlink_to(outside)
            with self.assertRaises(EvidenceSourceError):
                self.registry.observe("local-a", "link.txt")
        finally:
            outside.unlink(missing_ok=True)

    def test_size_limit_is_enforced(self):
        small = LocalFileEvidenceSource("small", "admin-small", self.root, max_bytes=4)
        with self.assertRaises(EvidenceSourceError):
            small.observe("status.txt")

    def test_verifier_counts_only_authenticated_adapter_groups(self):
        verifier = IndependentEvidenceVerifier(self.registry.authenticate)
        a = self.registry.observe("local-a", "status.txt")
        b = self.registry.observe("local-b", "status.txt")
        report = verifier.verify({"status": "completed", "claims": [{
            "id": "c1", "statement": "service is healthy", "evidence": [a, b]
        }]})
        self.assertEqual(report["status"], "verified")

    def test_same_group_does_not_become_independent(self):
        same_group = LocalFileEvidenceSource("local-c", "admin-a", self.root)
        registry = EvidenceSourceRegistry([self.source_a, same_group])
        verifier = IndependentEvidenceVerifier(registry.authenticate)
        evidence = [
            registry.observe("local-a", "status.txt"),
            registry.observe("local-c", "status.txt"),
        ]
        report = verifier.verify({"status": "completed", "claims": [{
            "id": "c1", "statement": "service is healthy", "evidence": evidence
        }]})
        self.assertEqual(report["status"], "indeterminate")

    def test_duplicate_source_id_is_rejected(self):
        with self.assertRaises(EvidenceSourceError):
            self.registry.register(self.source_a)

    def test_bad_adapter_configuration_is_rejected(self):
        with self.assertRaises(EvidenceSourceError):
            EvidenceSourceRegistry([object()])


if __name__ == "__main__":
    unittest.main()
