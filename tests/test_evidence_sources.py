import tempfile
import unittest
from pathlib import Path

from evidence_sources import (
    EvidenceSourceError,
    EvidenceSourceRegistry,
    LocalFileEvidenceSource,
)
from independent_verifier import IndependentEvidenceVerifier


class EvidenceSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "status.txt").write_text("service=healthy\n", encoding="utf-8")
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "status.txt").write_text("nested evidence\n", encoding="utf-8")
        self.source = LocalFileEvidenceSource("local-a", "host-admin-a", self.root)
        self.registry = EvidenceSourceRegistry([self.source])

    def tearDown(self):
        self.source.close()
        self.temp.cleanup()

    def test_observation_is_bound_to_configured_source_and_content(self):
        item = self.registry.observe("local-a", "status.txt")
        self.assertEqual(item["source_id"], "local-a")
        self.assertEqual(item["independence_group"], "host-admin-a")
        self.assertTrue(self.registry.authenticate(item))

    def test_nested_file_is_read_without_path_reconstruction(self):
        item = self.registry.observe("local-a", "nested/status.txt")
        self.assertEqual(item["content"]["content"], "nested evidence\n")
        self.assertTrue(self.registry.authenticate(item))

    def test_changed_file_invalidates_prior_evidence(self):
        item = self.registry.observe("local-a", "status.txt")
        (self.root / "status.txt").write_text("service=down\n", encoding="utf-8")
        self.assertFalse(self.registry.authenticate(item))

    def test_model_cannot_forge_source_identity_group_or_method(self):
        item = self.registry.observe("local-a", "status.txt")
        item["source_id"] = "invented"
        self.assertFalse(self.registry.authenticate(item))
        item = self.registry.observe("local-a", "status.txt")
        item["independence_group"] = "other-admin"
        self.assertFalse(self.registry.authenticate(item))
        item = self.registry.observe("local-a", "status.txt")
        item["method"] = "internet_search"
        self.assertFalse(self.registry.authenticate(item))

    def test_unknown_sources_do_not_authenticate(self):
        self.assertFalse(self.registry.authenticate({
            "source_id": "invented",
            "independence_group": "admin-x",
            "method": "claimed",
            "reference": "status.txt",
        }))

    def test_absolute_traversal_and_empty_path_components_are_rejected(self):
        for reference in ("/etc/passwd", "../outside.txt", "nested/../status.txt",
                          "nested//status.txt", "nested/./status.txt", ""):
            with self.subTest(reference=reference):
                with self.assertRaises(EvidenceSourceError):
                    self.registry.observe("local-a", reference)

    def test_final_and_parent_symlinks_are_rejected(self):
        outside = self.root.parent / (self.root.name + "-outside")
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        try:
            (self.root / "link.txt").symlink_to(outside / "secret.txt")
            (self.root / "link-dir").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(EvidenceSourceError):
                self.registry.observe("local-a", "link.txt")
            with self.assertRaises(EvidenceSourceError):
                self.registry.observe("local-a", "link-dir/secret.txt")
        finally:
            outside.joinpath("secret.txt").unlink(missing_ok=True)
            outside.rmdir()

    def test_size_limit_is_enforced(self):
        small = LocalFileEvidenceSource("small", "admin-small", self.root, max_bytes=4)
        try:
            with self.assertRaises(EvidenceSourceError):
                small.observe("status.txt")
        finally:
            small.close()

    def test_invalid_relation_is_rejected(self):
        with self.assertRaises(EvidenceSourceError):
            self.registry.observe("local-a", "status.txt", relation="maybe")

    def test_local_sources_from_same_administrative_group_do_not_count_twice(self):
        second = LocalFileEvidenceSource("local-b", "host-admin-a", self.root)
        try:
            registry = EvidenceSourceRegistry([self.source, second])
            verifier = IndependentEvidenceVerifier(registry.authenticate)
            evidence = [
                registry.observe("local-a", "status.txt"),
                registry.observe("local-b", "nested/status.txt"),
            ]
            report = verifier.verify({"claims": [{
                "id": "c1",
                "statement": "the service is healthy",
                "evidence": evidence,
            }]})
            self.assertEqual(report["status"], "indeterminate")
        finally:
            second.close()

    def test_registry_rejects_duplicate_ids_and_invalid_adapters(self):
        with self.assertRaises(EvidenceSourceError):
            self.registry.register(self.source)
        with self.assertRaises(EvidenceSourceError):
            EvidenceSourceRegistry([object()])


if __name__ == "__main__":
    unittest.main()
