import copy
import unittest
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab_authorization_contract import AUTHORIZATION_SCHEMA, authorization_digest
from operator_registry_trust import (
    AuthenticatedOperatorRegistryProvider, OPERATOR_REGISTRY_SNAPSHOT_SCHEMA,
    OperatorRegistryTrustError, sign_operator_registry_snapshot,
)
from lab_authorization_trust import (
    AUTHORITY_REGISTRY_SCHEMA, ENVIRONMENT_ATTESTATION_SCHEMA,
    LabAuthorizationTrustError, LabAuthorizationTrustVerifier,
    sign_environment_attestation,
)


NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


def authorization(**overrides):
    value = {
        "schema": AUTHORIZATION_SCHEMA,
        "schema_version": 1,
        "authorization_id": "AUTH-TRUST-001",
        "issuer_id": "lab-owner-key-01",
        "authorized_by": "operator-001",
        "issued_at": "2026-12-18T14:00:00Z",
        "expires_at": "2026-12-18T16:00:00Z",
        "environment_id": "isolated-fixture-01",
        "assets": ["synthetic-app-01"],
        "techniques": ["fixture_review", "synthetic_validation"],
        "limits": {"max_operations": 3, "max_result_bytes": 2048},
        "stop_conditions": [
            "scope_mismatch", "unexpected_effect", "budget_exhausted",
            "authorization_expired",
        ],
        "isolation": {
            "isolated_environment": True,
            "synthetic_data_only": True,
            "outbound_network_disabled": True,
        },
    }
    value.update(overrides)
    return value


def registry(**operator_overrides):
    operator = {
        "active": True,
        "issuer_ids": ["lab-owner-key-01"],
        "environment_ids": ["isolated-fixture-01"],
        "asset_ids": ["synthetic-app-01"],
        "techniques": ["fixture_review", "synthetic_validation"],
    }
    operator.update(operator_overrides)
    return {
        "schema": AUTHORITY_REGISTRY_SCHEMA,
        "revision": 1,
        "issued_at": "2026-12-18T14:59:30Z",
        "expires_at": "2026-12-18T15:00:30Z",
        "operators": {"operator-001": operator},
    }


class LabAuthorizationTrustTests(unittest.TestCase):
    def setUp(self):
        self.auth = authorization()
        self.issuer_private = Ed25519PrivateKey.generate()
        self.attestor_private = Ed25519PrivateKey.generate()
        self.issuer_public = self.issuer_private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        self.attestor_public = self.attestor_private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        self.registry_state = registry()
        self.attestor_state = {
            "trusted_public_keys": {"lab-attestor-01": self.attestor_public},
            "revoked_attestor_ids": set(),
        }
        self.registry_calls = 0
        self.attestation_calls = 0

        def issuer_verifier(value):
            return value == self.auth

        def registry_provider():
            self.registry_calls += 1
            return copy.deepcopy(self.registry_state)

        def attestation_provider(environment_id, digest, challenge):
            self.attestation_calls += 1
            statement = self.attestation(authorization_digest=digest, environment_id=environment_id, challenge=challenge)
            envelope = sign_environment_attestation(
                statement,
                private_key_bytes=self.attestor_private.private_bytes(
                    serialization.Encoding.Raw,
                    serialization.PrivateFormat.Raw,
                    serialization.NoEncryption(),
                ),
            )
            return {
                "attestation": statement,
                "attestor_id": "lab-attestor-01",
                **envelope,
            }

        self.attestation_provider = attestation_provider
        self.verifier = LabAuthorizationTrustVerifier(
            issuer_verifier, registry_provider, attestation_provider,
            lambda: copy.deepcopy(self.attestor_state),
            clock=lambda: NOW,
        )

    def attestation(self, **overrides):
        statement = {
            "schema": ENVIRONMENT_ATTESTATION_SCHEMA,
            "attestation_id": "attest-001",
            "attestor_id": "lab-attestor-01",
            "environment_id": "isolated-fixture-01",
            "authorization_digest": authorization_digest(self.auth),
            "challenge": "c" * 64,
            "asset_ids": ["synthetic-app-01"],
            "isolation": {
                "isolated_environment": True,
                "synthetic_data_only": True,
                "outbound_network_disabled": True,
            },
            "issued_at": "2026-12-18T14:55:00Z",
            "expires_at": "2026-12-18T15:05:00Z",
            "measurement_digest": "a" * 64,
            "measurement_profile": "fixture-isolation-v1",
        }
        statement.update(overrides)
        return statement

    def signed_envelope(self, statement):
        private_bytes = self.attestor_private.private_bytes(
            serialization.Encoding.Raw,
            serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        return {
            "attestation": statement,
            "attestor_id": "lab-attestor-01",
            **sign_environment_attestation(statement, private_key_bytes=private_bytes),
        }

    def test_accepts_authorized_operator_and_fresh_bound_attestation(self):
        self.assertTrue(self.verifier(self.auth))
        self.assertEqual(self.registry_calls, 1)
        self.assertEqual(self.attestation_calls, 1)

    def test_registry_is_reloaded_on_every_operation_and_revocation_takes_effect(self):
        self.assertTrue(self.verifier(self.auth))
        self.registry_state["operators"]["operator-001"]["active"] = False
        with self.assertRaisesRegex(LabAuthorizationTrustError, "inactive"):
            self.verifier(self.auth)
        self.assertEqual(self.registry_calls, 2)

    def test_attestation_challenge_prevents_replay_and_attestor_revocation_is_live(self):
        cached = {}

        def replay_provider(environment_id, digest, challenge):
            if "envelope" not in cached:
                statement = self.attestation(
                    environment_id=environment_id, authorization_digest=digest, challenge=challenge,
                )
                cached["envelope"] = self.signed_envelope(statement)
            return cached["envelope"]

        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), replay_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
        )
        self.assertTrue(verifier(self.auth))
        with self.assertRaisesRegex(LabAuthorizationTrustError, "challenge"):
            verifier(self.auth)

        self.assertTrue(self.verifier(self.auth))
        self.attestor_state["revoked_attestor_ids"] = {"lab-attestor-01"}
        with self.assertRaisesRegex(LabAuthorizationTrustError, "revoked"):
            self.verifier(self.auth)

    def test_operator_must_be_authorized_for_issuer_environment_assets_and_techniques(self):
        cases = (
            registry(issuer_ids=["different-key"]),
            registry(environment_ids=["other-environment"]),
            registry(asset_ids=["different-asset"]),
            registry(techniques=["fixture_review"]),
        )
        for state in cases:
            with self.subTest(state=state):
                self.registry_state = state
                with self.assertRaises(LabAuthorizationTrustError):
                    self.verifier(self.auth)

    def test_unknown_or_inactive_operator_and_malformed_registry_fail_closed(self):
        self.registry_state = {
            "schema": AUTHORITY_REGISTRY_SCHEMA, "revision": 1, "operators": {},
        }
        with self.assertRaises(LabAuthorizationTrustError):
            self.verifier(self.auth)
        self.registry_state = registry(active=False)
        with self.assertRaisesRegex(LabAuthorizationTrustError, "inactive"):
            self.verifier(self.auth)
        # Keep the signed-snapshot metadata complete to isolate revision validation.
        self.registry_state = {
            "schema": AUTHORITY_REGISTRY_SCHEMA, "revision": True,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "operators": {"operator-001": registry()["operators"]["operator-001"]},
        }
        with self.assertRaisesRegex(LabAuthorizationTrustError, "revision"):
            self.verifier(self.auth)

    def test_attestation_must_bind_authorization_environment_and_all_assets(self):
        original = self.attestation_provider

        for statement in (
            self.attestation(authorization_digest="0" * 64),
            self.attestation(environment_id="other-environment"),
            self.attestation(asset_ids=["other-asset"]),
            self.attestation(isolation={
                "isolated_environment": True,
                "synthetic_data_only": True,
                "outbound_network_disabled": False,
            }),
        ):
            self.attestation_provider = lambda _environment, _digest, challenge, s=statement: self.signed_envelope(dict(s, challenge=challenge))
            verifier = LabAuthorizationTrustVerifier(
                lambda _: True, lambda: registry(), self.attestation_provider,
                lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
            )
            with self.subTest(statement=statement):
                with self.assertRaises(LabAuthorizationTrustError):
                    verifier(self.auth)
        self.attestation_provider = original

    def test_expired_future_and_overlong_attestations_are_rejected(self):
        for issued, expires in (
            ("2026-12-18T14:00:00Z", "2026-12-18T14:59:59Z"),
            ("2026-12-18T15:00:01Z", "2026-12-18T15:10:00Z"),
            ("2026-12-18T14:00:00Z", "2026-12-18T16:00:01Z"),
        ):
            statement = self.attestation(issued_at=issued, expires_at=expires)
            provider = lambda _environment, _digest, challenge, s=statement: self.signed_envelope(dict(s, challenge=challenge))
            verifier = LabAuthorizationTrustVerifier(
                lambda _: True, lambda: registry(), provider,
                lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
            )
            with self.subTest(issued=issued, expires=expires):
                with self.assertRaises(LabAuthorizationTrustError):
                    verifier(self.auth)

    def test_unknown_revoked_or_tampered_attestor_is_rejected(self):
        self.attestor_state["revoked_attestor_ids"] = {"lab-attestor-01"}
        with self.assertRaisesRegex(LabAuthorizationTrustError, "revoked"):
            self.verifier(self.auth)

        self.attestor_state["revoked_attestor_ids"] = set()
        self.attestor_state["trusted_public_keys"] = {}
        with self.assertRaisesRegex(LabAuthorizationTrustError, "not trusted"):
            self.verifier(self.auth)

        self.attestor_state["trusted_public_keys"] = {"lab-attestor-01": self.attestor_public}
        def provider(_environment, _digest, challenge):
            statement = self.attestation(challenge=challenge)
            envelope = self.signed_envelope(statement)
            envelope["attestation"] = dict(statement, measurement_digest="b" * 64)
            return envelope
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "signature is invalid"):
            verifier(self.auth)

    def test_issuer_signature_and_provider_failures_are_fail_closed(self):
        verifier = LabAuthorizationTrustVerifier(
            lambda _: False, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "issuer signature"):
            verifier(self.auth)

        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: (_ for _ in ()).throw(RuntimeError("offline")),
            self.attestation_provider, lambda: copy.deepcopy(self.attestor_state),
            clock=lambda: NOW,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "failed closed"):
            verifier(self.auth)


    def test_attestation_rejects_assets_outside_exact_authorized_scope(self):
        statement = self.attestation(asset_ids=["synthetic-app-01", "extra-synthetic-asset"])
        self.attestation_provider = lambda _environment, _digest, challenge: self.signed_envelope(
            dict(statement, challenge=challenge)
        )
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "exactly match"):
            verifier(self.auth)

    def test_authorization_expiry_is_rechecked_after_slow_external_providers(self):
        times = iter((NOW, NOW + timedelta(hours=2)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: next(times),
        )
        with self.assertRaises(LabAuthorizationTrustError):
            verifier(self.auth)

    def test_attestation_expiry_is_rechecked_after_external_providers(self):
        times = iter((NOW, NOW + timedelta(minutes=6)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: next(times),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "expired during"):
            verifier(self.auth)

    def test_provider_elapsed_budget_fails_closed(self):
        ticks = iter((10.0, 16.0))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: NOW,
            monotonic=lambda: next(ticks), max_provider_elapsed_seconds=5.0,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "time budget"):
            verifier(self.auth)



    def test_operator_registry_expiry_is_rechecked_after_attestation_provider(self):
        times = iter((NOW, NOW + timedelta(seconds=40)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=lambda: next(times),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "registry snapshot expired"):
            verifier(self.auth)


class MemoryRegistryCheckpoint:
    def __init__(self):
        self.value = None
        self.fail_cas = False
        self.corrupt_after_write = False

    def read(self):
        return copy.deepcopy(self.value)

    def compare_and_set(self, expected_revision, new_revision, fingerprint):
        if self.fail_cas:
            return False
        current = 0 if self.value is None else self.value["revision"]
        if current != expected_revision or new_revision <= expected_revision:
            return False
        self.value = {"revision": new_revision, "fingerprint": fingerprint}
        if self.corrupt_after_write:
            self.value["revision"] += 1
        return True


class AuthenticatedOperatorRegistryProviderTests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.private_bytes = self.private.private_bytes(
            serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
            serialization.NoEncryption(),
        )
        self.public_bytes = self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw,
        )
        self.checkpoint = MemoryRegistryCheckpoint()
        self.state = {
            "schema": OPERATOR_REGISTRY_SNAPSHOT_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "operators": registry()["operators"],
        }
        self.envelope = self.envelope_for(self.state)
        self.provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=self.checkpoint,
            clock=lambda: NOW,
        )

    def envelope_for(self, state):
        return {
            "snapshot": copy.deepcopy(state),
            "key_id": "operator-registry-key",
            **sign_operator_registry_snapshot(state, private_key_bytes=self.private_bytes),
        }

    def test_accepts_signed_fresh_snapshot_and_advances_external_checkpoint(self):
        result = self.provider()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["operators"], self.state["operators"])
        self.assertEqual(self.checkpoint.value["revision"], 1)
        self.assertEqual(self.provider()["revision"], 1)

    def test_rejects_snapshot_revision_rollback_after_checkpoint(self):
        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        self.provider()
        self.state["revision"] = 1
        self.envelope = self.envelope_for(self.state)
        with self.assertRaisesRegex(OperatorRegistryTrustError, "rollback"):
            self.provider()

    def test_rejects_same_revision_content_mutation(self):
        self.provider()
        self.state["operators"]["operator-001"]["active"] = False
        self.envelope = self.envelope_for(self.state)
        with self.assertRaisesRegex(OperatorRegistryTrustError, "without a revision"):
            self.provider()

    def test_rejects_invalid_signature_and_wrong_signing_identity(self):
        self.envelope["signature"] = "A" * 88
        with self.assertRaisesRegex(OperatorRegistryTrustError, "signature is invalid"):
            self.provider()
        self.envelope = self.envelope_for(self.state)
        self.envelope["key_id"] = "untrusted-registry-key"
        with self.assertRaisesRegex(OperatorRegistryTrustError, "identity"):
            self.provider()

    def test_rejects_expired_future_and_overlong_snapshots(self):
        for updates in (
            {"issued_at": "2026-12-18T15:00:01Z"},
            {"expires_at": "2026-12-18T14:59:59Z"},
            {"expires_at": "2026-12-18T15:01:00Z"},
        ):
            state = dict(self.state, **updates)
            self.envelope = self.envelope_for(state)
            with self.subTest(updates=updates):
                with self.assertRaises(OperatorRegistryTrustError):
                    self.provider()

    def test_rejects_snapshot_that_expires_during_checkpoint_io(self):
        times = iter((NOW, NOW + timedelta(minutes=1)))
        provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=self.checkpoint,
            clock=lambda: next(times),
        )
        with self.assertRaisesRegex(OperatorRegistryTrustError, "expired during"):
            provider()

    def test_checkpoint_cas_failure_and_read_after_write_mismatch_fail_closed(self):
        self.checkpoint.fail_cas = True
        with self.assertRaisesRegex(OperatorRegistryTrustError, "CAS failed"):
            self.provider()
        self.checkpoint.fail_cas = False
        self.checkpoint.corrupt_after_write = True
        with self.assertRaisesRegex(OperatorRegistryTrustError, "read-after-write"):
            self.provider()

    def test_checkpoint_provider_failure_fails_closed(self):
        class OfflineCheckpoint:
            def read(self):
                raise OSError("offline")
            def compare_and_set(self, *_args):
                return False
        provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=OfflineCheckpoint(),
            clock=lambda: NOW,
        )
        with self.assertRaisesRegex(OperatorRegistryTrustError, "failed closed"):
            provider()

if __name__ == "__main__":
    unittest.main()
