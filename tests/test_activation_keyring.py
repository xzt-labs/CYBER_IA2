import base64
import unittest
from datetime import datetime, timezone
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from activation_keyring import (
    SCHEMA, ActivationKeyringError, AuthenticatedActivationKeyringProvider,
    activation_keyring_snapshot_bytes,
)
from trusted_time import TrustedTimeClock


class MemoryCheckpoint:
    def __init__(self, revision=1, fingerprint="0" * 64, cas_result=True):
        self.value = {"revision": revision, "fingerprint": fingerprint}
        self.cas_result = cas_result

    def read(self):
        return dict(self.value)

    def compare_and_set(self, expected, new, fingerprint):
        if self.cas_result is not True:
            return self.cas_result
        if self.value["revision"] != expected:
            return False
        self.value = {"revision": new, "fingerprint": fingerprint}
        return True


class MemoryRevocationStore:
    def __init__(self):
        import hashlib, json
        fingerprint = hashlib.sha256(json.dumps([], separators=(",", ":")).encode()).hexdigest()
        self.value = {"revision": 1, "revoked_key_ids": [], "fingerprint": fingerprint}

    def read(self):
        return dict(self.value)

    def compare_and_set(self, expected, new, revoked, fingerprint):
        if self.value["revision"] != expected:
            return False
        self.value = {"revision": new, "revoked_key_ids": list(revoked), "fingerprint": fingerprint}
        return True


class ActivationKeyringTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
        self.clock = object.__new__(TrustedTimeClock)
        self.clock._now = lambda: self.now
        self.authority_private = {
            f"authority-{i}": Ed25519PrivateKey.from_private_bytes(bytes([i]) * 32)
            for i in (1, 2, 3)
        }
        self.authority_public = {
            key_id: key.public_key().public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            for key_id, key in self.authority_private.items()
        }
        self.promotion_key = Ed25519PrivateKey.from_private_bytes(b"p" * 32)
        promotion_public = self.promotion_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.snapshot = {
            "schema": SCHEMA,
            "revision": 2,
            "issued_at": "2026-12-18T19:59:00Z",
            "expires_at": "2026-12-18T20:03:00Z",
            "keys": {"promotion-2026-01": base64.b64encode(promotion_public).decode()},
            "revoked_key_ids": [],
        }
        self.envelope = self._envelope(self.snapshot, ("authority-1", "authority-2"))
        self.checkpoint = MemoryCheckpoint()
        self.revocation_store = MemoryRevocationStore()

    def _envelope(self, snapshot, signers):
        signed = activation_keyring_snapshot_bytes(snapshot)
        signatures = []
        for key_id in signers:
            signature = self.authority_private[key_id].sign(signed)
            signatures.append({
                "authority_id": key_id,
                "signature": base64.b64encode(signature).decode(),
            })
        return {"snapshot": snapshot, "signatures": signatures}

    def _provider(self, envelope=None, checkpoint=None):
        current = self.envelope if envelope is None else envelope
        store = self.checkpoint if checkpoint is None else checkpoint
        return AuthenticatedActivationKeyringProvider(
            lambda: current,
            authority_public_keys=self.authority_public,
            checkpoint_store=store,
            revocation_store=self.revocation_store,
            clock=self.clock,
        )

    def test_accepts_two_of_three_and_advances_checkpoint(self):
        result = self._provider()()
        self.assertEqual(result["revision"], 2)
        self.assertEqual(set(result["trusted_public_keys"]), {"promotion-2026-01"})
        self.assertEqual(self.checkpoint.value["revision"], 2)

    def test_rejects_one_signature(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._envelope(self.snapshot, ("authority-1",)))()

    def test_rejects_duplicate_authority_signature(self):
        envelope = self._envelope(self.snapshot, ("authority-1", "authority-2"))
        envelope["signatures"][1] = dict(envelope["signatures"][0])
        with self.assertRaises(ActivationKeyringError):
            self._provider(envelope)()

    def test_rejects_invalid_authority_signature(self):
        envelope = self._envelope(self.snapshot, ("authority-1", "authority-2"))
        envelope["signatures"][1]["signature"] = base64.b64encode(b"x" * 64).decode()
        with self.assertRaises(ActivationKeyringError):
            self._provider(envelope)()

    def test_rejects_snapshot_rollback(self):
        self.checkpoint.value = {"revision": 3, "fingerprint": "a" * 64}
        with self.assertRaises(ActivationKeyringError):
            self._provider()()

    def test_rejects_same_revision_content_mutation(self):
        result = self._provider()()
        changed = dict(self.snapshot)
        changed["revoked_key_ids"] = ["old-key"]
        self.checkpoint.value = {"revision": 2, "fingerprint": result["fingerprint"]}
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._envelope(changed, ("authority-1", "authority-2")))()

    def test_rejects_expired_snapshot(self):
        expired = dict(self.snapshot)
        expired["expires_at"] = "2026-12-18T19:59:59Z"
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._envelope(expired, ("authority-1", "authority-2")))()

    def test_rejects_revoked_key_remaining_in_trusted_keys(self):
        revoked = dict(self.snapshot)
        revoked["revoked_key_ids"] = ["promotion-2026-01"]
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._envelope(revoked, ("authority-1", "authority-2")))()

    def test_accepts_revocation_and_new_key_in_same_revision_update(self):
        replacement = Ed25519PrivateKey.from_private_bytes(b"n" * 32).public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        changed = dict(self.snapshot)
        changed["revision"] = 3
        changed["keys"] = {"promotion-2026-02": base64.b64encode(replacement).decode()}
        changed["revoked_key_ids"] = ["promotion-2026-01"]
        self.checkpoint.value = {"revision": 2, "fingerprint": self._provider()()["fingerprint"]}
        result = self._provider(self._envelope(changed, ("authority-1", "authority-3")))()
        self.assertEqual(set(result["trusted_public_keys"]), {"promotion-2026-02"})
        self.assertEqual(result["revoked_key_ids"], frozenset({"promotion-2026-01"}))

    def test_validation_uses_immutable_signed_snapshot_copy(self):
        original_read = self.checkpoint.read
        mutated = {"done": False}

        def mutate_after_signature_capture():
            value = original_read()
            if not mutated["done"]:
                mutated["done"] = True
                self.snapshot["revoked_key_ids"] = ["unsigned-injection"]
                self.snapshot["keys"] = {}
            return value

        self.checkpoint.read = mutate_after_signature_capture
        result = self._provider()()
        self.assertEqual(set(result["trusted_public_keys"]), {"promotion-2026-01"})
        self.assertEqual(result["revoked_key_ids"], frozenset())

    def test_rejects_revocation_omission_after_it_was_committed(self):
        revoked_snapshot = dict(self.snapshot)
        revoked_snapshot["revision"] = 3
        revoked_snapshot["keys"] = {}
        revoked_snapshot["revoked_key_ids"] = ["promotion-2026-01"]
        self.checkpoint.value = {"revision": 2, "fingerprint": self._provider()()["fingerprint"]}
        self._provider(self._envelope(revoked_snapshot, ("authority-1", "authority-2")))()
        rollback = dict(self.snapshot)
        rollback["revision"] = 4
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._envelope(rollback, ("authority-1", "authority-2")))()

    def test_rejects_ambiguous_checkpoint_cas(self):
        store = MemoryCheckpoint(cas_result=None)
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()

    def test_requires_separate_revocation_store(self):
        with self.assertRaises(ActivationKeyringError):
            AuthenticatedActivationKeyringProvider(
                lambda: self.envelope, authority_public_keys=self.authority_public,
                checkpoint_store=self.checkpoint, revocation_store=self.checkpoint,
                clock=self.clock,
            )

    def test_rejects_duplicate_or_non_distinct_authority_roots(self):
        keys = dict(self.authority_public)
        keys["authority-3"] = keys["authority-2"]
        with self.assertRaises(ActivationKeyringError):
            AuthenticatedActivationKeyringProvider(
                lambda: self.envelope, authority_public_keys=keys,
                checkpoint_store=self.checkpoint, revocation_store=self.revocation_store, clock=self.clock,
            )


if __name__ == "__main__":
    unittest.main()
