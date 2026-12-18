"""Regression tests for cross-module authorization trust composition and bounds."""
from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from attestor_trust import (
    ATTESTOR_TRUST_SNAPSHOT_SCHEMA,
    AuthenticatedAttestorTrustProvider,
    attestor_trust_snapshot_bytes,
    sign_attestor_trust_snapshot,
)
from lab_authorization_anchor import SignedFileLedgerAnchor
from lab_authorization_contract import (
    AUTHORIZATION_SCHEMA,
    LabAuthorizationError,
    authorization_digest,
    validate_authorization,
)
from lab_authorization_ledger import (
    AuthorizationConsumptionError,
    AuthorizationConsumptionLedger,
)
from lab_authorization_trust import (
    AUTHORITY_REGISTRY_SCHEMA,
    ENVIRONMENT_ATTESTATION_SCHEMA,
    LabAuthorizationTrustError,
    LabAuthorizationTrustVerifier,
    sign_environment_attestation,
)
from trusted_time_test_utils import trusted_clock


NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


class MemoryCheckpoint:
    def __init__(self, revision, fingerprint):
        self.value = {"revision": revision, "fingerprint": fingerprint}

    def read(self):
        return dict(self.value)

    def compare_and_set(self, expected, new, fingerprint):
        if self.value["revision"] != expected:
            return False
        self.value = {"revision": new, "fingerprint": fingerprint}
        return True


def authorization():
    return {
        "schema": AUTHORIZATION_SCHEMA,
        "schema_version": 1,
        "authorization_id": "AUTH-INTEGRATION-001",
        "issuer_id": "issuer-01",
        "authorized_by": "operator-01",
        "issued_at": "2026-12-18T14:00:00Z",
        "expires_at": "2026-12-18T16:00:00Z",
        "environment_id": "fixture-env-01",
        "assets": ["synthetic-asset-01"],
        "techniques": ["fixture_review"],
        "limits": {"max_operations": 2, "max_result_bytes": 2048},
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


class StructuralConsolidationTests(unittest.TestCase):
    def test_real_attestor_snapshot_provider_output_is_accepted_by_authorization_verifier(self):
        root = Ed25519PrivateKey.generate()
        attestor = Ed25519PrivateKey.generate()
        attestor_public = attestor.public_key().public_bytes_raw()
        root_public = root.public_key().public_bytes_raw()
        snapshot = {
            "schema": ATTESTOR_TRUST_SNAPSHOT_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "attestors": {
                "attestor-01": {"public_key": base64.b64encode(attestor_public).decode("ascii")}
            },
            "revoked_attestor_ids": [],
        }
        snapshot_bytes = attestor_trust_snapshot_bytes(snapshot)
        fingerprint = hashlib.sha256(snapshot_bytes).hexdigest()
        envelope = {
            "snapshot": snapshot,
            "key_id": "root-01",
            **sign_attestor_trust_snapshot(
                snapshot, private_key_bytes=root.private_bytes_raw(),
            ),
        }
        trust_provider = AuthenticatedAttestorTrustProvider(
            lambda: envelope,
            trusted_key_id="root-01",
            trusted_public_key=root_public,
            checkpoint_store=MemoryCheckpoint(1, fingerprint),
            clock=trusted_clock(lambda: NOW),
        )

        auth = authorization()
        registry = {
            "schema": AUTHORITY_REGISTRY_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "operators": {
                "operator-01": {
                    "active": True,
                    "issuer_ids": ["issuer-01"],
                    "environment_ids": ["fixture-env-01"],
                    "asset_ids": ["synthetic-asset-01"],
                    "techniques": ["fixture_review"],
                }
            },
        }

        def attestation_provider(environment_id, digest, challenge):
            statement = {
                "schema": ENVIRONMENT_ATTESTATION_SCHEMA,
                "attestation_id": "attestation-01",
                "attestor_id": "attestor-01",
                "environment_id": environment_id,
                "authorization_digest": digest,
                "challenge": challenge,
                "asset_ids": ["synthetic-asset-01"],
                "isolation": {
                    "isolated_environment": True,
                    "synthetic_data_only": True,
                    "outbound_network_disabled": True,
                },
                "issued_at": "2026-12-18T14:59:00Z",
                "expires_at": "2026-12-18T15:05:00Z",
                "measurement_digest": "b" * 64,
                "measurement_profile": "synthetic-fixture-v1",
            }
            return {
                "attestation": statement,
                "attestor_id": "attestor-01",
                **sign_environment_attestation(
                    statement, private_key_bytes=attestor.private_bytes_raw(),
                ),
            }

        def mutating_signature_verifier(signed_authorization):
            # Simulate a buggy or hostile callback attempting to widen the scope.
            signed_authorization["assets"] = ["outside-authorized-scope"]
            return True

        verifier = LabAuthorizationTrustVerifier(
            mutating_signature_verifier,
            lambda: registry,
            attestation_provider,
            trust_provider,
            clock=trusted_clock(lambda: NOW),
        )
        self.assertTrue(verifier(auth))
        self.assertEqual(auth["assets"], ["synthetic-asset-01"])

    def test_attestor_provider_metadata_is_mandatory_and_strict(self):
        auth = authorization()
        statement = {
            "schema": ENVIRONMENT_ATTESTATION_SCHEMA,
            "attestation_id": "attestation-01",
            "attestor_id": "attestor-01",
            "environment_id": "fixture-env-01",
            "authorization_digest": authorization_digest(auth),
            "challenge": "c" * 64,
            "asset_ids": ["synthetic-asset-01"],
            "isolation": {
                "isolated_environment": True,
                "synthetic_data_only": True,
                "outbound_network_disabled": True,
            },
            "issued_at": "2026-12-18T14:59:00Z",
            "expires_at": "2026-12-18T15:05:00Z",
            "measurement_digest": "b" * 64,
            "measurement_profile": "synthetic-fixture-v1",
        }
        attestor = Ed25519PrivateKey.generate()
        envelope = {
            "attestation": statement,
            "attestor_id": "attestor-01",
            **sign_environment_attestation(statement, private_key_bytes=attestor.private_bytes_raw()),
        }
        common = (
            lambda _: True,
            lambda: {
                "schema": AUTHORITY_REGISTRY_SCHEMA,
                "revision": 1,
                "issued_at": "2026-12-18T14:59:30Z",
                "expires_at": "2026-12-18T15:00:30Z",
                "operators": {
                    "operator-01": {
                        "active": True, "issuer_ids": ["issuer-01"],
                        "environment_ids": ["fixture-env-01"],
                        "asset_ids": ["synthetic-asset-01"],
                        "techniques": ["fixture_review"],
                    }
                },
            },
            lambda _environment, _digest, _challenge: envelope,
        )
        for bad_state in (
            {"trusted_public_keys": {"attestor-01": attestor.public_key().public_bytes_raw()},
             "revoked_attestor_ids": frozenset()},
            {"trusted_public_keys": {"attestor-01": attestor.public_key().public_bytes_raw()},
             "revoked_attestor_ids": frozenset(), "revision": True, "fingerprint": "a" * 64},
            {"trusted_public_keys": {"attestor-01": attestor.public_key().public_bytes_raw()},
             "revoked_attestor_ids": frozenset(), "revision": 1, "fingerprint": "bad"},
        ):
            verifier = LabAuthorizationTrustVerifier(
                *common, lambda state=bad_state: state,
                clock=trusted_clock(lambda: NOW),
            )
            with self.subTest(state=bad_state), self.assertRaises(ValueError):
                verifier(auth)

    def test_authorization_rejects_oversized_documents_before_digest_or_policy_processing(self):
        value = authorization()
        value["stop_conditions"] = ["x" * 4000 for _ in range(5)]
        with self.assertRaisesRegex(LabAuthorizationError, "16 KiB"):
            validate_authorization(value)
        with self.assertRaisesRegex(LabAuthorizationError, "16 KiB"):
            authorization_digest(value)

    def test_authorization_rejects_excessive_nesting_and_node_count(self):
        value = authorization()
        nested = "leaf"
        for _ in range(20):
            nested = [nested]
        value["unexpected"] = nested
        with self.assertRaisesRegex(LabAuthorizationError, "nesting depth"):
            validate_authorization(value)

        value = authorization()
        value["unexpected"] = list(range(2100))
        with self.assertRaisesRegex(LabAuthorizationError, "node count"):
            validate_authorization(value)

    def test_file_anchor_nested_anywhere_under_ledger_directory_is_rejected(self):
        key = Ed25519PrivateKey.generate()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger_directory = root / "ledger"
            ledger_directory.mkdir(mode=0o700)
            anchor = SignedFileLedgerAnchor(
                ledger_directory / "nested" / "deeper" / "anchor.json",
                key, key.public_key(),
            )
            with self.assertRaisesRegex(AuthorizationConsumptionError, "entire SQLite"):
                AuthorizationConsumptionLedger(
                    ledger_directory / "state.sqlite3", anchor=anchor,
                )

    def test_file_anchor_outside_ledger_directory_remains_accepted(self):
        key = Ed25519PrivateKey.generate()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ledger_directory = root / "ledger"
            ledger_directory.mkdir(mode=0o700)
            anchor = SignedFileLedgerAnchor(
                root / "separate-anchor" / "anchor.json", key, key.public_key(),
            )
            ledger = AuthorizationConsumptionLedger(
                ledger_directory / "state.sqlite3", anchor=anchor,
            )
            self.assertTrue(ledger.path.exists())

    def test_authorization_is_validated_before_signature_callback(self):
        called = []
        value = authorization()
        value["stop_conditions"] = ["x" * 4000 for _ in range(5)]
        verifier = LabAuthorizationTrustVerifier(
            lambda item: called.append(item) or True,
            lambda: {},
            lambda *_: {},
            lambda: {},
            clock=trusted_clock(lambda: NOW),
        )
        with self.assertRaises(LabAuthorizationTrustError):
            verifier(value)
        self.assertEqual(called, [])

    def test_attestor_domain_separator_ends_in_a_nul_byte(self):
        root = Ed25519PrivateKey.generate()
        snapshot = {
            "schema": ATTESTOR_TRUST_SNAPSHOT_SCHEMA,
            "revision": 1,
            "issued_at": "2026-12-18T14:59:30Z",
            "expires_at": "2026-12-18T15:00:30Z",
            "attestors": {},
            "revoked_attestor_ids": [],
        }
        self.assertTrue(
            attestor_trust_snapshot_bytes(snapshot).startswith(
                b"CYBER_IA2_ATTESTOR_TRUST_SNAPSHOT_V1\x00"
            )
        )


if __name__ == "__main__":
    unittest.main()
