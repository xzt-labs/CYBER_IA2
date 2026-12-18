"""Tests for fail-closed trusted-time composition across authorization providers."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from trusted_time import TrustedTimeVerifier
from quorum_checkpoint import QuorumMonotonicCheckpointStore
from trusted_time_integration import (
    TrustedTimeClock,
    TrustedTimeIntegrationError,
    build_trusted_time_lab_authorization_verifier,
)

NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


class FakeTimeVerifier(TrustedTimeVerifier):
    def __init__(self):
        self.calls = 0
        self.failure = None

    def now(self):
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        return NOW


class MemoryCheckpointStore:
    def __init__(self):
        self.value = {"revision": 1, "fingerprint": "a" * 64}

    def read(self):
        return dict(self.value)

    def compare_and_set(self, expected, new, fingerprint):
        if self.value["revision"] != expected:
            return False
        self.value = {"revision": new, "fingerprint": fingerprint}
        return True


class ClockBoundProvider:
    def __init__(self, clock, attribute, checkpoint_attribute):
        setattr(self, attribute, clock)
        setattr(
            self, checkpoint_attribute,
            QuorumMonotonicCheckpointStore([
                MemoryCheckpointStore(), MemoryCheckpointStore(), MemoryCheckpointStore(),
            ]),
        )

    def __call__(self):
        return {}


class FakeLiveIssuerVerifier:
    def __init__(self, provider):
        self.trust_provider = provider
        self.envelope = None

    def verifier_for(self, envelope):
        self.envelope = envelope
        return lambda authorization: True


class TrustedTimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.time_verifier = FakeTimeVerifier()
        self.clock = TrustedTimeClock(self.time_verifier)
        self.issuer = ClockBoundProvider(self.clock, "clock", "cp")
        self.registry = ClockBoundProvider(self.clock, "_clock", "_checkpoint")
        self.attestors = ClockBoundProvider(self.clock, "_clock", "_checkpoint")
        self.live = FakeLiveIssuerVerifier(self.issuer)
        self.attestation_provider = lambda environment_id, digest, challenge: {}

    def build(self, **overrides):
        values = {
            "clock": self.clock,
            "issuer_keyring_provider": self.issuer,
            "live_issuer_keyring_verifier": self.live,
            "signature_envelope": {"algorithm": "Ed25519", "key_id": "issuer-01"},
            "operator_registry_provider": self.registry,
            "environment_attestation_provider": self.attestation_provider,
            "attestor_trust_provider": self.attestors,
        }
        values.update(overrides)
        return build_trusted_time_lab_authorization_verifier(**values)

    def test_clock_fetches_a_new_sample_on_each_call(self):
        self.assertEqual(self.clock(), NOW)
        self.assertEqual(self.clock(), NOW)
        self.assertEqual(self.time_verifier.calls, 2)

    def test_clock_propagates_time_authority_failure_without_host_fallback(self):
        self.time_verifier.failure = OSError("authority unavailable")
        with self.assertRaisesRegex(OSError, "authority unavailable"):
            self.clock()
        self.assertEqual(self.time_verifier.calls, 1)

    def test_builder_binds_final_authorization_verifier_to_shared_clock(self):
        verifier = self.build()
        self.assertIs(verifier._clock, self.clock)
        self.assertEqual(
            self.live.envelope,
            {"algorithm": "Ed25519", "key_id": "issuer-01"},
        )

    def test_builder_rejects_each_provider_using_a_different_clock(self):
        replacements = (
            {"issuer_keyring_provider": ClockBoundProvider(lambda: NOW, "clock", "cp")},
            {"operator_registry_provider": ClockBoundProvider(lambda: NOW, "_clock", "_checkpoint")},
            {"attestor_trust_provider": ClockBoundProvider(lambda: NOW, "_clock", "_checkpoint")},
        )
        for replacement in replacements:
            with self.subTest(replacement=tuple(replacement)):
                with self.assertRaises(TrustedTimeIntegrationError):
                    self.build(**replacement)

    def test_builder_rejects_live_keyring_not_backed_by_the_same_issuer_provider(self):
        other = ClockBoundProvider(self.clock, "clock", "cp")
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "not backed"):
            self.build(live_issuer_keyring_verifier=FakeLiveIssuerVerifier(other))

    def test_builder_rejects_shared_quorum_instances_or_replica_objects(self):
        original_registry = self.registry._checkpoint
        self.registry._checkpoint = self.issuer.cp
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "separate quorum instances"):
            self.build()
        self.registry._checkpoint = original_registry

        shared_replica = self.issuer.cp.replicas[0]
        self.registry._checkpoint = QuorumMonotonicCheckpointStore([
            shared_replica, MemoryCheckpointStore(), MemoryCheckpointStore(),
        ])
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "distinct checkpoint replica"):
            self.build()
        self.registry._checkpoint = original_registry

    def test_builder_rejects_a_non_quorum_checkpoint_for_each_trust_domain(self):
        for provider_name in ("issuer_keyring_provider", "operator_registry_provider", "attestor_trust_provider"):
            with self.subTest(provider=provider_name):
                provider = getattr(self, {
                    "issuer_keyring_provider": "issuer",
                    "operator_registry_provider": "registry",
                    "attestor_trust_provider": "attestors",
                }[provider_name])
                attribute = "cp" if provider_name == "issuer_keyring_provider" else "_checkpoint"
                original = getattr(provider, attribute)
                setattr(provider, attribute, object())
                with self.assertRaisesRegex(TrustedTimeIntegrationError, "QuorumMonotonicCheckpointStore"):
                    self.build()
                setattr(provider, attribute, original)

    def test_builder_rejects_a_plain_clock_callable(self):
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "shared TrustedTimeClock"):
            self.build(clock=lambda: NOW)


if __name__ == "__main__":
    unittest.main()
