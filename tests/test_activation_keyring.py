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

    def test_rejects_ambiguous_checkpoint_cas(self):
        store = MemoryCheckpoint(cas_result=None)
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()

    def test_rejects_duplicate_or_non_distinct_authority_roots(self):
        keys = dict(self.authority_public)
        keys["authority-3"] = keys["authority-2"]
        with self.assertRaises(ActivationKeyringError):
            AuthenticatedActivationKeyringProvider(
                lambda: self.envelope, authority_public_keys=keys,
                checkpoint_store=self.checkpoint, clock=self.clock,
            )

    def _snapshot_with(self, **changes):
        changed = dict(self.snapshot)
        changed.update(changes)
        return self._envelope(changed, ("authority-1", "authority-2"))

    def test_accepts_three_signatures(self):
        envelope = self._envelope(self.snapshot, ("authority-1", "authority-2", "authority-3"))
        self.assertEqual(self._provider(envelope)()["revision"], 2)

    def test_rejects_more_than_three_signatures(self):
        envelope = self._envelope(self.snapshot, ("authority-1", "authority-2", "authority-3"))
        envelope["signatures"].append(dict(envelope["signatures"][0]))
        with self.assertRaises(ActivationKeyringError):
            self._provider(envelope)()

    def test_rejects_ttl_longer_than_five_minutes(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(expires_at="2026-12-18T20:05:00Z"))()

    def test_rejects_snapshot_issued_in_the_future(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(issued_at="2026-12-18T20:01:00Z"))()

    def test_rejects_timestamp_without_timezone(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(issued_at="2026-12-18T19:59:00"))()

    def test_rejects_unknown_schema(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(schema="other-schema-v9"))()

    def test_rejects_boolean_revision(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(revision=True))()

    def test_rejects_unexpected_snapshot_field(self):
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(unexpected=1))()

    def test_rejects_malformed_promotion_keys(self):
        for bad in (base64.b64encode(b"x" * 31).decode(), "not base64!!", 123):
            with self.subTest(bad=bad):
                with self.assertRaises(ActivationKeyringError):
                    self._provider(self._snapshot_with(keys={"promotion-2026-01": bad}))()

    def test_rejects_too_many_promotion_keys(self):
        key = base64.b64encode(b"k" * 32).decode()
        keys = {f"promotion-{i:03d}": key for i in range(129)}
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(keys=keys))()

    def test_rejects_snapshot_larger_than_64_kib(self):
        revoked = [f"revoked-key-{i:05d}" for i in range(6000)]
        with self.assertRaises(ActivationKeyringError):
            self._provider(self._snapshot_with(revoked_key_ids=revoked))()

    def test_rejects_clock_returning_naive_datetime(self):
        self.clock._now = lambda: datetime(2026, 12, 18, 20, 0)
        with self.assertRaises(ActivationKeyringError):
            self._provider()()

    def test_rejects_missing_checkpoint(self):
        store = MemoryCheckpoint()
        store.read = lambda: None
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()

    def test_same_revision_replay_is_accepted_without_new_cas(self):
        first = self._provider()()
        calls = []
        original = self.checkpoint.compare_and_set
        self.checkpoint.compare_and_set = lambda *args: calls.append(args) or original(*args)
        second = self._provider()()
        self.assertEqual(second["fingerprint"], first["fingerprint"])
        self.assertEqual(calls, [])

    def test_accepts_when_a_concurrent_caller_committed_the_same_snapshot(self):
        store = MemoryCheckpoint()

        def lost_race(expected, new, fingerprint):
            store.value = {"revision": new, "fingerprint": fingerprint}
            return False

        store.compare_and_set = lost_race
        self.assertEqual(self._provider(checkpoint=store)()["revision"], 2)

    def test_rejects_when_cas_is_lost_to_a_different_snapshot(self):
        store = MemoryCheckpoint()

        def lost_race(expected, new, fingerprint):
            store.value = {"revision": new, "fingerprint": "b" * 64}
            return False

        store.compare_and_set = lost_race
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()

    def test_rejects_when_cas_reports_success_but_stored_state_differs(self):
        store = MemoryCheckpoint()
        original = store.compare_and_set

        def lying_cas(expected, new, fingerprint):
            original(expected, new, "c" * 64)
            return True

        store.compare_and_set = lying_cas
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()

    def test_rejects_keyring_that_expires_during_checkpoint_io(self):
        store = MemoryCheckpoint()
        original = store.compare_and_set

        def slow_cas(expected, new, fingerprint):
            result = original(expected, new, fingerprint)
            self.now = datetime(2026, 12, 18, 20, 4, tzinfo=timezone.utc)
            return result

        store.compare_and_set = slow_cas
        with self.assertRaises(ActivationKeyringError):
            self._provider(checkpoint=store)()


if __name__ == "__main__":
    unittest.main()
