"""Contract and adversarial tests for provider-neutral trusted time."""
from __future__ import annotations

import copy
import hashlib
import threading
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from trusted_time import (
    TRUSTED_TIME_GENESIS_FINGERPRINT,
    TRUSTED_TIME_SAMPLE_SCHEMA,
    TrustedTimeError,
    TrustedTimeVerifier,
    sign_trusted_time_sample,
)


class MemoryTimeSequenceStore:
    """Linearizable test double; not a production trust anchor."""

    def __init__(self):
        self.value = {
            "sequence": 0,
            "utc_time": None,
            "fingerprint": TRUSTED_TIME_GENESIS_FINGERPRINT,
        }
        self.lock = threading.Lock()
        self.fail_cas = False
        self.truthy_cas = False
        self.raise_after_commit = False
        self.corrupt_after_write = False

    def read(self):
        with self.lock:
            return copy.deepcopy(self.value)

    def compare_and_set(self, expected_sequence, new_sequence, utc_time, fingerprint):
        with self.lock:
            if self.fail_cas or self.value["sequence"] != expected_sequence:
                return False
            if new_sequence <= expected_sequence:
                return False
            self.value = {
                "sequence": new_sequence,
                "utc_time": utc_time,
                "fingerprint": fingerprint,
            }
            if self.corrupt_after_write:
                self.value["sequence"] = float(new_sequence)
            if self.raise_after_commit:
                raise TimeoutError("commit may have succeeded before response was lost")
            if self.truthy_cas:
                return 1
            return True


class TrustedTimeVerifierTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.private_bytes = self.private.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        self.public_bytes = self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        self.store = MemoryTimeSequenceStore()
        self.source_time = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        self.sequence = 1
        self.uncertainty_ms = 20
        self.cached = None

        def provider(challenge):
            sample = {
                "schema": TRUSTED_TIME_SAMPLE_SCHEMA,
                "source_id": "time-authority-test",
                "sequence": self.sequence,
                "challenge": challenge,
                "utc_time": self.source_time.isoformat().replace("+00:00", "Z"),
                "uncertainty_ms": self.uncertainty_ms,
                "valid_for_ms": 2000,
            }
            envelope = {
                "sample": copy.deepcopy(sample),
                "source_id": "time-authority-test",
                **sign_trusted_time_sample(sample, private_key_bytes=self.private_bytes),
            }
            return envelope

        self.provider = provider
        self.verifier = TrustedTimeVerifier(
            provider,
            trusted_source_id="time-authority-test",
            trusted_public_key=self.public_bytes,
            sequence_store=self.store,
            monotonic=lambda: 10.0,
        )

    def test_accepts_nonce_bound_signed_time_and_advances_sequence_checkpoint(self):
        result = self.verifier.now()
        self.assertEqual(result, self.source_time)
        self.assertEqual(self.store.value["sequence"], 1)

    def test_returned_upper_bound_does_not_regress_when_uncertainty_changes(self):
        self.uncertainty_ms = 1000
        first = self.verifier.now()
        self.sequence = 2
        self.source_time += timedelta(milliseconds=500)
        self.uncertainty_ms = 20
        second = self.verifier.now()
        self.assertGreaterEqual(second, first)

    def test_replay_of_old_signed_response_fails_fresh_challenge_binding(self):
        self.cached = None

        def replay_provider(challenge):
            if self.cached is None:
                sample = {
                    "schema": TRUSTED_TIME_SAMPLE_SCHEMA,
                    "source_id": "time-authority-test",
                    "sequence": 1,
                    "challenge": challenge,
                    "utc_time": self.source_time.isoformat().replace("+00:00", "Z"),
                    "uncertainty_ms": 20,
                    "valid_for_ms": 2000,
                }
                self.cached = {
                    "sample": sample,
                    "source_id": "time-authority-test",
                    **sign_trusted_time_sample(sample, private_key_bytes=self.private_bytes),
                }
            return self.cached

        verifier = TrustedTimeVerifier(
            replay_provider, trusted_source_id="time-authority-test",
            trusted_public_key=self.public_bytes, sequence_store=self.store,
            monotonic=lambda: 10.0,
        )
        verifier.now()
        with self.assertRaisesRegex(TrustedTimeError, "challenge"):
            verifier.now()

    def test_rejects_invalid_signature_and_untrusted_source(self):
        def bad_signature(challenge):
            envelope = self.provider(challenge)
            envelope["signature"] = "A" * 88
            return envelope
        verifier = TrustedTimeVerifier(
            bad_signature, trusted_source_id="time-authority-test",
            trusted_public_key=self.public_bytes, sequence_store=self.store,
            monotonic=lambda: 10.0,
        )
        with self.assertRaisesRegex(TrustedTimeError, "signature"):
            verifier.now()

    def test_rejects_sequence_and_utc_rollback(self):
        self.verifier.now()
        self.sequence = 2
        self.source_time -= timedelta(seconds=1)
        with self.assertRaisesRegex(TrustedTimeError, "UTC rollback"):
            self.verifier.now()
        self.source_time += timedelta(seconds=2)
        self.sequence = 1
        with self.assertRaisesRegex(TrustedTimeError, "sequence rollback"):
            self.verifier.now()

    def test_rejects_missing_or_unprovisioned_genesis(self):
        self.store.value = None
        with self.assertRaisesRegex(TrustedTimeError, "absent or malformed"):
            self.verifier.now()

    def test_rejects_excessive_uncertainty_and_invalid_validity(self):
        for updates in (
            {"uncertainty_ms": 1001},
            {"valid_for_ms": 10_001},
            {"sequence": True},
        ):
            def provider(challenge, updates=updates):
                sample = {
                    "schema": TRUSTED_TIME_SAMPLE_SCHEMA,
                    "source_id": "time-authority-test",
                    "sequence": 1,
                    "challenge": challenge,
                    "utc_time": self.source_time.isoformat().replace("+00:00", "Z"),
                    "uncertainty_ms": 20,
                    "valid_for_ms": 2000,
                }
                sample.update(updates)
                return {
                    "sample": sample, "source_id": "time-authority-test",
                    **sign_trusted_time_sample(sample, private_key_bytes=self.private_bytes),
                }
            verifier = TrustedTimeVerifier(
                provider, trusted_source_id="time-authority-test",
                trusted_public_key=self.public_bytes, sequence_store=MemoryTimeSequenceStore(),
                monotonic=lambda: 10.0,
            )
            with self.subTest(updates=updates), self.assertRaises(TrustedTimeError):
                verifier.now()

    def test_provider_elapsed_budget_is_enforced(self):
        ticks = iter((1.0, 4.0, 4.0))
        verifier = TrustedTimeVerifier(
            self.provider, trusted_source_id="time-authority-test",
            trusted_public_key=self.public_bytes, sequence_store=self.store,
            monotonic=lambda: next(ticks), max_provider_elapsed_seconds=2,
        )
        with self.assertRaisesRegex(TrustedTimeError, "elapsed-time budget"):
            verifier.now()

    def test_sample_expiring_during_checkpoint_io_is_rejected(self):
        ticks = iter((1.0, 1.0, 4.0))
        verifier = TrustedTimeVerifier(
            self.provider, trusted_source_id="time-authority-test",
            trusted_public_key=self.public_bytes, sequence_store=self.store,
            monotonic=lambda: next(ticks), max_provider_elapsed_seconds=5,
        )
        with self.assertRaisesRegex(TrustedTimeError, "expired during checkpoint"):
            verifier.now()

    def test_cas_failure_and_ambiguous_commit_fail_closed(self):
        self.store.fail_cas = True
        with self.assertRaisesRegex(TrustedTimeError, "CAS failed"):
            self.verifier.now()
        self.store.fail_cas = False
        self.store.raise_after_commit = True
        with self.assertRaisesRegex(TrustedTimeError, "failed closed"):
            self.verifier.now()
        self.assertEqual(self.store.value["sequence"], 1)
        self.store.raise_after_commit = False
        self.sequence = 2
        self.source_time += timedelta(seconds=1)
        self.assertGreater(self.verifier.now(), self.source_time)

    def test_non_boolean_truthy_cas_result_is_not_confirmation(self):
        self.store.truthy_cas = True
        with self.assertRaisesRegex(TrustedTimeError, "CAS failed"):
            self.verifier.now()

    def test_read_after_write_mismatch_fails_closed(self):
        self.store.corrupt_after_write = True
        with self.assertRaisesRegex(TrustedTimeError, "read-after-write mismatch"):
            self.verifier.now()

    def test_concurrent_time_sequence_updates_have_single_winner(self):
        class RacingStore(MemoryTimeSequenceStore):
            def __init__(self):
                super().__init__()
                self.read_count = 0
                self.barrier = threading.Barrier(2)

            def read(self):
                value = super().read()
                self.read_count += 1
                if self.read_count <= 2:
                    self.barrier.wait(timeout=3)
                return value

        racing = RacingStore()
        def make_verifier():
            return TrustedTimeVerifier(
                self.provider, trusted_source_id="time-authority-test",
                trusted_public_key=self.public_bytes, sequence_store=racing,
                monotonic=lambda: 10.0,
            )
        outcomes = []
        def call():
            try:
                make_verifier().now()
                outcomes.append("accepted")
            except TrustedTimeError:
                outcomes.append("rejected")
        workers = [threading.Thread(target=call) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(outcomes.count("accepted"), 1)
        self.assertEqual(outcomes.count("rejected"), 1)


if __name__ == "__main__":
    unittest.main()
