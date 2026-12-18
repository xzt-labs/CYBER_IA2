"""Tests for fail-closed trusted-time composition across authorization providers."""
from __future__ import annotations

import hashlib
import unittest
from datetime import datetime, timezone

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from attestor_trust import (
    ATTESTOR_TRUST_SNAPSHOT_SCHEMA,
    AuthenticatedAttestorTrustProvider,
    attestor_trust_snapshot_bytes,
    sign_attestor_trust_snapshot,
)
from issuer_keyring_trust import (
    AuthenticatedIssuerKeyringProvider,
    issuer_keyring_snapshot_bytes,
    sign_issuer_keyring_snapshot,
)
from lab_authorization_crypto import LiveEd25519KeyringVerifier
from operator_registry_trust import (
    AuthenticatedOperatorRegistryProvider,
    OPERATOR_REGISTRY_SNAPSHOT_SCHEMA,
    operator_registry_snapshot_bytes,
    sign_operator_registry_snapshot,
)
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
    def __init__(self, revision=1, fingerprint="0" * 64):
        self.value = {"revision": revision, "fingerprint": fingerprint}

    def read(self):
        return dict(self.value)

    def compare_and_set(self, expected, new, fingerprint):
        if self.value["revision"] != expected:
            return False
        self.value = {"revision": new, "fingerprint": fingerprint}
        return True


def quorum(fingerprint):
    return QuorumMonotonicCheckpointStore([
        MemoryCheckpointStore(1, fingerprint),
        MemoryCheckpointStore(1, fingerprint),
        MemoryCheckpointStore(1, fingerprint),
    ])


class ClockBoundProvider:
    """Attribute-compatible impostor used to test that duck typing is rejected."""
    def __init__(self, clock, attribute, checkpoint_attribute):
        setattr(self, attribute, clock)
        setattr(self, checkpoint_attribute, quorum("a" * 64))

    def __call__(self):
        return {}


class FakeLiveIssuerVerifier:
    def __init__(self, provider):
        self.trust_provider = provider

    def verifier_for(self, envelope):
        return lambda authorization: True


class TrustedTimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.time_verifier = FakeTimeVerifier()
        self.clock = TrustedTimeClock(self.time_verifier)

        issuer_root = Ed25519PrivateKey.generate()
        issuer_snapshot = {
            "schema": "cyber-ia2-issuer-keyring-snapshot-v1",
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "keys": {},
            "revoked_key_ids": [],
        }
        issuer_fp = hashlib.sha256(issuer_keyring_snapshot_bytes(issuer_snapshot)).hexdigest()
        issuer_envelope = {
            "snapshot": issuer_snapshot,
            "key_id": "issuer-root",
            **sign_issuer_keyring_snapshot(
                issuer_snapshot, private_key_bytes=issuer_root.private_bytes_raw(),
            ),
        }
        self.issuer = AuthenticatedIssuerKeyringProvider(
            lambda: issuer_envelope,
            trusted_key_id="issuer-root",
            trusted_public_key=issuer_root.public_key().public_bytes_raw(),
            checkpoint_store=quorum(issuer_fp),
            clock=self.clock,
        )
        self.live = LiveEd25519KeyringVerifier(self.issuer)

        operator_root = Ed25519PrivateKey.generate()
        operator_snapshot = {
            "schema": OPERATOR_REGISTRY_SNAPSHOT_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "operators": {},
        }
        operator_fp = hashlib.sha256(operator_registry_snapshot_bytes(operator_snapshot)).hexdigest()
        operator_envelope = {
            "snapshot": operator_snapshot,
            "key_id": "operator-root",
            **sign_operator_registry_snapshot(
                operator_snapshot, private_key_bytes=operator_root.private_bytes_raw(),
            ),
        }
        self.registry = AuthenticatedOperatorRegistryProvider(
            lambda: operator_envelope,
            trusted_key_id="operator-root",
            trusted_public_key=operator_root.public_key().public_bytes_raw(),
            checkpoint_store=quorum(operator_fp),
            clock=self.clock,
        )

        attestor_root = Ed25519PrivateKey.generate()
        attestor_snapshot = {
            "schema": ATTESTOR_TRUST_SNAPSHOT_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "attestors": {},
            "revoked_attestor_ids": [],
        }
        attestor_fp = hashlib.sha256(attestor_trust_snapshot_bytes(attestor_snapshot)).hexdigest()
        attestor_envelope = {
            "snapshot": attestor_snapshot,
            "key_id": "attestor-root",
            **sign_attestor_trust_snapshot(
                attestor_snapshot, private_key_bytes=attestor_root.private_bytes_raw(),
            ),
        }
        self.attestors = AuthenticatedAttestorTrustProvider(
            lambda: attestor_envelope,
            trusted_key_id="attestor-root",
            trusted_public_key=attestor_root.public_key().public_bytes_raw(),
            checkpoint_store=quorum(attestor_fp),
            clock=self.clock,
        )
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

    def test_builder_binds_final_authorization_verifier_to_real_trust_providers(self):
        verifier = self.build()
        self.assertIs(verifier._clock, self.clock)
        self.assertIs(self.live.trust_provider, self.issuer)

    def test_builder_rejects_attribute_compatible_fake_providers(self):
        fake_issuer = ClockBoundProvider(self.clock, "clock", "cp")
        fake_registry = ClockBoundProvider(self.clock, "_clock", "_checkpoint")
        fake_attestors = ClockBoundProvider(self.clock, "_clock", "_checkpoint")
        for field, fake in (
            ("issuer_keyring_provider", fake_issuer),
            ("operator_registry_provider", fake_registry),
            ("attestor_trust_provider", fake_attestors),
        ):
            with self.subTest(provider=field), self.assertRaisesRegex(
                TrustedTimeIntegrationError, "exact authenticated implementation",
            ):
                self.build(**{field: fake})
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "exact authenticated implementation"):
            self.build(live_issuer_keyring_verifier=FakeLiveIssuerVerifier(self.issuer))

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
        other = LiveEd25519KeyringVerifier(self.issuer)
        other._trust_provider = object()
        with self.assertRaisesRegex(TrustedTimeIntegrationError, "not backed"):
            self.build(live_issuer_keyring_verifier=other)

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
