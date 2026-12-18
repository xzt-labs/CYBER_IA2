"""Tests for fail-closed trusted-time composition across authorization providers."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from trusted_time import TrustedTimeVerifier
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


class ClockBoundProvider:
    def __init__(self, clock, attribute):
        setattr(self, attribute, clock)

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
        self.issuer = ClockBoundProvider(self.clock, "clock")
        self.registry = ClockBoundProvider(self.clock, "_clock")
        self.attestors = ClockBoundProvider(self.clock, "_clock")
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
            {"issuer_keyring_provider": ClockBoundProvider(lambda: NOW, "clock")},
            {"operator_registry_provider": ClockBoundProvider(lambda: NOW, "_clock")},
            {"attestor_trust_provider": ClockBoundProvider(lambda: NOW, "_clock")},
        )
        for replacement in replacements:
            with self.subTest(replacement=tuple(replacement)):
                with self.assertRaises(TrustedTimeIntegrationError):
                    self.build(**replacement)

    def test_builder_rejects_live_keyring_not_backed_by_the_same_issuer_provider(self):
        other = ClockBoundProvider(self.clock, "clock")
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "not backed"):
            self.build(live_issuer_keyring_verifier=FakeLiveIssuerVerifier(other))

    def test_builder_rejects_a_plain_clock_callable(self):
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "shared TrustedTimeClock"):
            self.build(clock=lambda: NOW)


if __name__ == "__main__":
    unittest.main()
