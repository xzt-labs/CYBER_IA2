import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from external_skill_acquisition import (
    ExternalSkillAcquisitionError,
    acquire_external_skill_candidate,
)
from skill_quarantine import SkillQuarantineStore


SOURCE_URL = (
    "https://raw.githubusercontent.com/xzt-labs/CYBER_IA2/"
    "c5af41869b635cbde7b94e7b312708ace2876378/"
    "skills/candidates/SOURCE_FIRST_REVIEW.json"
)


class ExternalSkillAcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SkillQuarantineStore(Path(self.tmp.name) / "quarantine.sqlite3")
        self.source_path = (
            Path(__file__).resolve().parents[1]
            / "skills" / "candidates" / "SOURCE_FIRST_REVIEW.json"
        )
        self.raw = self.source_path.read_bytes()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def acquire(self, *, raw=None, url=SOURCE_URL, tools=("workspace.read_text",),
                max_bytes=65536, allowed_hosts=("raw.githubusercontent.com",)):
        with patch(
            "external_skill_acquisition._fetch_https_json",
            return_value=self.raw if raw is None else raw,
        ) as fetch:
            result = acquire_external_skill_candidate(
                url,
                allowed_hosts=allowed_hosts,
                available_tools=tools,
                store=self.store,
                max_bytes=max_bytes,
            )
        return result, fetch

    def test_remote_candidate_is_hashed_and_quarantined_without_authority(self):
        result, fetch = self.acquire()
        fetch.assert_called_once_with(
            SOURCE_URL, max_bytes=65536, timeout_seconds=10.0
        )
        expected = hashlib.sha256(self.raw).hexdigest()
        self.assertEqual(result["status"], "candidate_quarantined")
        self.assertEqual(result["skill_id"], "SOURCE_FIRST_REVIEW")
        self.assertEqual(result["state"], "acquired")
        self.assertEqual(result["source_sha256"], expected)
        self.assertFalse(result["selectable"])
        self.assertFalse(result["grants_permissions"])
        self.assertFalse(result["plan_unblocked"])
        self.assertFalse(result["activation_performed"])
        self.assertFalse(result["tool_registration_performed"])
        self.assertFalse(result["permissions_granted"])

        stored = self.store.get("SOURCE_FIRST_REVIEW", "0.1.0")
        self.assertEqual(stored["state"], "acquired")
        self.assertEqual(stored["provenance"]["source_ref"], SOURCE_URL)
        self.assertEqual(stored["provenance"]["source_sha256"], expected)
        self.assertEqual(
            [event["to_state"] for event in stored["events"]],
            ["proposed", "acquired"],
        )

    def test_non_https_and_unlisted_hosts_are_rejected_before_fetch(self):
        invalid_urls = [
            SOURCE_URL.replace("https://", "http://", 1),
            SOURCE_URL.replace("raw.githubusercontent.com", "evil.example"),
            SOURCE_URL.replace("https://", "https://user:pass@", 1),
            SOURCE_URL + "?token=secret",
            SOURCE_URL + "#fragment",
            SOURCE_URL.replace("raw.githubusercontent.com/", "raw.githubusercontent.com:8443/"),
        ]
        for url in invalid_urls:
            with self.subTest(url=url):
                with patch("external_skill_acquisition._fetch_https_json") as fetch:
                    with self.assertRaises(ExternalSkillAcquisitionError):
                        acquire_external_skill_candidate(
                            url, allowed_hosts=("raw.githubusercontent.com",),
                            available_tools=("workspace.read_text",), store=self.store,
                        )
                    fetch.assert_not_called()
        self.assertEqual(self.store.list_candidates(), [])

    def test_duplicate_json_keys_are_rejected(self):
        raw = b'{"schema":"x","schema":"y"}'
        with self.assertRaisesRegex(ExternalSkillAcquisitionError, "strict UTF-8 JSON"):
            self.acquire(raw=raw)
        self.assertEqual(self.store.list_candidates(), [])

    def test_invalid_utf8_is_rejected(self):
        with self.assertRaises(ExternalSkillAcquisitionError):
            self.acquire(raw=b"\xff\xfe")
        self.assertEqual(self.store.list_candidates(), [])

    def test_non_object_json_is_rejected(self):
        with self.assertRaisesRegex(ExternalSkillAcquisitionError, "one object"):
            self.acquire(raw=b"[]")
        self.assertEqual(self.store.list_candidates(), [])

    def test_oversized_source_is_rejected(self):
        with self.assertRaisesRegex(ExternalSkillAcquisitionError, "byte limit"):
            self.acquire(raw=self.raw, max_bytes=len(self.raw) - 1)
        self.assertEqual(self.store.list_candidates(), [])

    def test_unavailable_tool_in_external_skill_is_rejected(self):
        with self.assertRaisesRegex(ExternalSkillAcquisitionError, "contract, tool"):
            self.acquire(tools=())
        self.assertEqual(self.store.list_candidates(), [])

    def test_unknown_contract_field_is_rejected(self):
        candidate = json.loads(self.raw)
        candidate["execute"] = "should never run"
        raw = json.dumps(candidate).encode("utf-8")
        with self.assertRaises(ExternalSkillAcquisitionError):
            self.acquire(raw=raw)
        self.assertEqual(self.store.list_candidates(), [])

    def test_non_finite_json_number_is_rejected(self):
        raw = self.raw[:-2] + b', "unexpected": NaN}\n'
        with self.assertRaises(ExternalSkillAcquisitionError):
            self.acquire(raw=raw)
        self.assertEqual(self.store.list_candidates(), [])

    def test_invalid_limits_are_rejected(self):
        with self.assertRaises(ExternalSkillAcquisitionError):
            self.acquire(max_bytes=0)
        with self.assertRaises(ExternalSkillAcquisitionError):
            acquire_external_skill_candidate(
                SOURCE_URL, allowed_hosts=("raw.githubusercontent.com",),
                available_tools=("workspace.read_text",), store=self.store,
                timeout_seconds=31,
            )
        self.assertEqual(self.store.list_candidates(), [])


if __name__ == "__main__":
    unittest.main()
