import base64
import copy
import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from trusted_time import TrustedTimeClock
from trusted_time_test_utils import trusted_clock

from attestor_trust import (
    ATTESTOR_TRUST_SNAPSHOT_SCHEMA, AttestorTrustError,
    AuthenticatedAttestorTrustProvider, attestor_trust_snapshot_bytes,
    sign_attestor_trust_snapshot,
)

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


class MemoryCheckpoint:
    def __init__(self, revision, fingerprint):
        self.value = {"revision": revision, "fingerprint": fingerprint}
        self.fail = False
        self.after_commit_error = False
        self.corrupt = False
        self.cas_completed = False

    def read(self):
        value = copy.deepcopy(self.value)
        if self.corrupt and self.cas_completed:
            value["revision"] = float(value["revision"])
        return value

    def compare_and_set(self, old, new, fingerprint):
        if self.fail or self.value["revision"] != old:
            return False
        self.value = {"revision": new, "fingerprint": fingerprint}
        self.cas_completed = self.corrupt
        if self.after_commit_error:
            raise TimeoutError("ambiguous commit")
        return True


class AttestorTrustTests(unittest.TestCase):
    def setUp(self):
        self.root = Ed25519PrivateKey.generate()
        self.root_private = self.root.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        self.root_public = self.root.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.attestor = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.snapshot = {
            "schema": ATTESTOR_TRUST_SNAPSHOT_SCHEMA, "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z", "expires_at": "2026-12-18T15:00:30Z",
            "attestors": {"lab-attestor-01": {"public_key": base64.b64encode(self.attestor).decode("ascii")}},
            "revoked_attestor_ids": [],
        }
        self.checkpoint = MemoryCheckpoint(1, hashlib.sha256(attestor_trust_snapshot_bytes(self.snapshot)).hexdigest())
        self.envelope = self.make_envelope()
        self.provider = self.make_provider()

    def make_envelope(self):
        return {"snapshot": copy.deepcopy(self.snapshot), "key_id": "trust-root-01",
                **sign_attestor_trust_snapshot(self.snapshot, private_key_bytes=self.root_private)}

    def make_provider(self, checkpoint=None, clock=None):
        if clock is None:
            clock = trusted_clock(lambda: NOW)
        elif not isinstance(clock, TrustedTimeClock):
            clock = trusted_clock(clock)
        return AuthenticatedAttestorTrustProvider(
            lambda: copy.deepcopy(self.envelope), trusted_key_id="trust-root-01",
            trusted_public_key=self.root_public, checkpoint_store=checkpoint or self.checkpoint,
            clock=clock,
        )

    def advance(self, **changes):
        self.snapshot = dict(self.snapshot, **changes)
        self.envelope = self.make_envelope()

    def test_accepts_signed_snapshot_and_returns_verifier_shape(self):
        result = self.provider()
        self.assertEqual(result["trusted_public_keys"]["lab-attestor-01"], self.attestor)
        self.assertEqual(result["revoked_attestor_ids"], frozenset())
        self.assertEqual(result["revision"], 1)

    def test_rejects_missing_checkpoint(self):
        with self.assertRaisesRegex(AttestorTrustError, "uninitialized"):
            self.make_provider(MemoryCheckpointMissing())()

    def test_rejects_rollback_and_same_revision_mutation(self):
        self.provider()
        self.advance(revision=2)
        self.provider()
        self.advance(revision=1)
        with self.assertRaisesRegex(AttestorTrustError, "rollback"):
            self.provider()
        self.advance(revision=2, attestors={}, revoked_attestor_ids=[])
        with self.assertRaisesRegex(AttestorTrustError, "without a revision"):
            self.provider()

    def test_revocation_takes_effect_only_with_new_signed_revision(self):
        self.advance(revision=2, attestors={}, revoked_attestor_ids=["lab-attestor-01"])
        result = self.provider()
        self.assertNotIn("lab-attestor-01", result["trusted_public_keys"])
        self.assertIn("lab-attestor-01", result["revoked_attestor_ids"])

    def test_rejects_bad_signature_and_wrong_root_identity(self):
        self.envelope["signature"] = "A" * 88
        with self.assertRaisesRegex(AttestorTrustError, "signature is invalid"):
            self.provider()
        self.envelope = self.make_envelope()
        self.envelope["key_id"] = "other-root"
        with self.assertRaisesRegex(AttestorTrustError, "identity"):
            self.provider()

    def test_rejects_expired_and_overlong_snapshot(self):
        self.advance(expires_at="2026-12-18T15:01:00Z")
        with self.assertRaisesRegex(AttestorTrustError, "freshness"):
            self.provider()
        self.advance(revision=2, expires_at="2026-12-18T15:00:20Z")
        clock = lambda: NOW + timedelta(seconds=21)
        with self.assertRaisesRegex(AttestorTrustError, "freshness"):
            self.make_provider(clock=clock)()

    def test_cas_failure_ambiguous_commit_and_read_after_write_mismatch_fail_closed(self):
        self.advance(revision=2)
        self.checkpoint.fail = True
        with self.assertRaisesRegex(AttestorTrustError, "CAS failed"):
            self.provider()
        self.checkpoint.fail = False
        self.checkpoint.after_commit_error = True
        with self.assertRaisesRegex(AttestorTrustError, "failed closed"):
            self.provider()
        self.checkpoint.after_commit_error = False
        self.assertEqual(self.provider()["revision"], 2)
        self.advance(revision=3)
        self.checkpoint.corrupt = True
        with self.assertRaisesRegex(AttestorTrustError, "read-after-write"):
            self.provider()

    def test_rejects_malformed_attestor_keys_and_revocations(self):
        self.advance(attestors={"bad id": {"public_key": base64.b64encode(self.attestor).decode("ascii")}})
        with self.assertRaisesRegex(AttestorTrustError, "entry is malformed"):
            self.provider()
        self.advance(revision=2, attestors={}, revoked_attestor_ids=["bad id"])
        with self.assertRaisesRegex(AttestorTrustError, "revocation list"):
            self.provider()


class MemoryCheckpointMissing:
    def read(self):
        return None
    def compare_and_set(self, *_args):
        return False


if __name__ == "__main__":
    unittest.main()
