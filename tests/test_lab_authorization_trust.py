import copy
import hashlib
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from lab_authorization_contract import AUTHORIZATION_SCHEMA, authorization_digest
from trusted_time_test_utils import trusted_clock
from operator_registry_trust import (
    AuthenticatedOperatorRegistryProvider, OPERATOR_REGISTRY_SNAPSHOT_SCHEMA,
    OperatorRegistryTrustError, operator_registry_snapshot_bytes,
    sign_operator_registry_snapshot,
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
            "revision": 1,
            "fingerprint": "a" * 64,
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
            clock=trusted_clock(lambda: NOW),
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
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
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
                lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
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
                lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
            )
            with self.subTest(issued=issued, expires=expires):
                with self.assertRaises(LabAuthorizationTrustError):
                    verifier(self.auth)

    def test_attestation_claims_are_checked_from_signed_snapshot_after_provider_mutation(self):
        statement = self.attestation()

        def provider(_environment, _digest, challenge):
            statement["challenge"] = challenge
            return self.signed_envelope(statement)

        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
        )
        original_from_public_bytes = Ed25519PublicKey.from_public_bytes

        class MutatingPublicKey:
            def __init__(self, raw_key):
                self.public_key = original_from_public_bytes(raw_key)

            def verify(self, signature, data):
                result = self.public_key.verify(signature, data)
                # Simulate a provider-owned object changing immediately after
                # successful signature verification, before semantic checks.
                statement["environment_id"] = "attacker-controlled-environment"
                return result

        with patch(
            "lab_authorization_trust.Ed25519PublicKey.from_public_bytes",
            side_effect=lambda raw_key: MutatingPublicKey(raw_key),
        ):
            self.assertTrue(verifier(self.auth))

        self.assertEqual(statement["environment_id"], "attacker-controlled-environment")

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
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "signature is invalid"):
            verifier(self.auth)

    def test_issuer_signature_and_provider_failures_are_fail_closed(self):
        verifier = LabAuthorizationTrustVerifier(
            lambda _: False, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "issuer signature"):
            verifier(self.auth)

        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: (_ for _ in ()).throw(RuntimeError("offline")),
            self.attestation_provider, lambda: copy.deepcopy(self.attestor_state),
            clock=trusted_clock(lambda: NOW),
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
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "exactly match"):
            verifier(self.auth)

    def test_authorization_expiry_is_rechecked_after_slow_external_providers(self):
        times = iter((NOW, NOW + timedelta(hours=2)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: next(times)),
        )
        with self.assertRaises(LabAuthorizationTrustError):
            verifier(self.auth)

    def test_attestation_expiry_is_rechecked_after_external_providers(self):
        times = iter((NOW, NOW + timedelta(minutes=6)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: next(times)),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "expired during"):
            verifier(self.auth)

    def test_provider_elapsed_budget_fails_closed(self):
        ticks = iter((10.0, 16.0))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: NOW),
            monotonic=lambda: next(ticks), max_provider_elapsed_seconds=5.0,
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "time budget"):
            verifier(self.auth)



    def test_operator_registry_expiry_is_rechecked_after_attestation_provider(self):
        times = iter((NOW, NOW + timedelta(seconds=40)))
        verifier = LabAuthorizationTrustVerifier(
            lambda _: True, lambda: registry(), self.attestation_provider,
            lambda: copy.deepcopy(self.attestor_state), clock=trusted_clock(lambda: next(times)),
        )
        with self.assertRaisesRegex(LabAuthorizationTrustError, "registry snapshot expired"):
            verifier(self.auth)


class MemoryRegistryCheckpoint:
    def __init__(self):
        self.value = None
        self.fail_cas = False
        self.corrupt_after_write = False
        self.float_revision_after_write = False
        self.raise_after_commit = False
        self.lock = threading.Lock()

    def read(self):
        with self.lock:
            return copy.deepcopy(self.value)

    def compare_and_set(self, expected_revision, new_revision, fingerprint):
        with self.lock:
            if self.fail_cas:
                return False
            current = None if self.value is None else self.value["revision"]
            if current != expected_revision or new_revision <= expected_revision:
                return False
            self.value = {"revision": new_revision, "fingerprint": fingerprint}
            if self.corrupt_after_write:
                self.value["revision"] += 1
            if self.float_revision_after_write:
                self.value["revision"] = float(new_revision)
            if self.raise_after_commit:
                raise TimeoutError("commit may have succeeded before transport timeout")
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
        self.checkpoint.value = {
            "revision": 1,
            "fingerprint": hashlib.sha256(operator_registry_snapshot_bytes(self.state)).hexdigest(),
        }
        self.envelope = self.envelope_for(self.state)
        self.provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=self.checkpoint,
            clock=trusted_clock(lambda: NOW),
        )

    def envelope_for(self, state):
        return {
            "snapshot": copy.deepcopy(state),
            "key_id": "operator-registry-key",
            **sign_operator_registry_snapshot(state, private_key_bytes=self.private_bytes),
        }

    def test_accepts_signed_fresh_snapshot_against_preprovisioned_checkpoint(self):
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
        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        times = iter((NOW, NOW + timedelta(minutes=1)))
        provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=self.checkpoint,
            clock=trusted_clock(lambda: next(times)),
        )
        with self.assertRaisesRegex(OperatorRegistryTrustError, "expired during"):
            provider()

    def test_checkpoint_cas_failure_and_read_after_write_mismatch_fail_closed(self):
        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        self.checkpoint.fail_cas = True
        with self.assertRaisesRegex(OperatorRegistryTrustError, "CAS failed"):
            self.provider()
        self.checkpoint.fail_cas = False
        self.checkpoint.corrupt_after_write = True
        with self.assertRaisesRegex(OperatorRegistryTrustError, "read-after-write"):
            self.provider()

    def test_missing_checkpoint_never_bootstraps_from_a_signed_snapshot(self):
        uninitialized = MemoryRegistryCheckpoint()
        provider = AuthenticatedOperatorRegistryProvider(
            lambda: copy.deepcopy(self.envelope),
            trusted_key_id="operator-registry-key",
            trusted_public_key=self.public_bytes,
            checkpoint_store=uninitialized,
            clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaisesRegex(OperatorRegistryTrustError, "uninitialized"):
            provider()

    def test_ambiguous_commit_result_fails_closed_then_reconciles_on_retry(self):
        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        self.checkpoint.raise_after_commit = True
        with self.assertRaisesRegex(OperatorRegistryTrustError, "failed closed"):
            self.provider()
        self.assertEqual(self.checkpoint.value["revision"], 2)
        self.checkpoint.raise_after_commit = False
        self.assertEqual(self.provider()["revision"], 2)

    def test_concurrent_revision_advance_allows_only_one_cas_winner_and_safe_retry(self):
        class RacingCheckpoint(MemoryRegistryCheckpoint):
            def __init__(self, initial):
                super().__init__()
                self.value = copy.deepcopy(initial)
                self.initial_reads = 0
                self.read_barrier = threading.Barrier(2)

            def read(self):
                with self.lock:
                    self.initial_reads += 1
                    count = self.initial_reads
                    value = copy.deepcopy(self.value)
                if count <= 2:
                    self.read_barrier.wait(timeout=3)
                return value

        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        racing = RacingCheckpoint(self.checkpoint.value)

        def make_provider():
            return AuthenticatedOperatorRegistryProvider(
                lambda: copy.deepcopy(self.envelope),
                trusted_key_id="operator-registry-key",
                trusted_public_key=self.public_bytes,
                checkpoint_store=racing,
                clock=trusted_clock(lambda: NOW),
            )

        outcomes = []
        def invoke():
            try:
                outcomes.append(make_provider()()["revision"])
            except OperatorRegistryTrustError:
                outcomes.append("rejected")

        workers = [threading.Thread(target=invoke) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertEqual(outcomes.count(2), 1)
        self.assertEqual(outcomes.count("rejected"), 1)
        self.assertEqual(make_provider()()["revision"], 2)

    def test_snapshot_size_depth_and_non_string_keys_are_bounded(self):
        oversized = dict(self.state, operators={"operator-001": {"note": "x" * (300 * 1024)}})
        too_deep = dict(self.state, operators={"operator-001": {"nested": []}})
        cursor = too_deep["operators"]["operator-001"]["nested"]
        for _ in range(40):
            child = []
            cursor.append(child)
            cursor = child
        non_string = dict(self.state, operators={1: {"active": True}})
        for candidate in (oversized, too_deep, non_string):
            with self.subTest(candidate_type=type(candidate["operators"]).__name__):
                with self.assertRaises(OperatorRegistryTrustError):
                    operator_registry_snapshot_bytes(candidate)

    def test_read_after_write_rejects_non_integer_revision_and_extra_fields(self):
        self.state["revision"] = 2
        self.envelope = self.envelope_for(self.state)
        self.checkpoint.float_revision_after_write = True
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
            clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaisesRegex(OperatorRegistryTrustError, "failed closed"):
            provider()

if __name__ == "__main__":
    unittest.main()
