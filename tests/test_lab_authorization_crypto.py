import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
from lab_authorization_anchor import SignedFileLedgerAnchor

from lab_authorization_contract import (
    AUTHORIZATION_SCHEMA, LabAuthorizationError, authenticate_authorization,
)
from lab_authorization_crypto import (
    AuthorizationSignatureError, Ed25519KeyringVerifier, LiveEd25519KeyringVerifier,
    canonical_authorization_bytes, generate_ed25519_keypair, sign_authorization,
)
from lab_authorization_ledger import AuthorizationConsumptionLedger
from synthetic_lab_adapter import LabAdapterError, SyntheticFixtureAdapter as SyntheticLabAdapter


NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


def authorization(**overrides):
    value = {
        "schema": AUTHORIZATION_SCHEMA,
        "schema_version": 1,
        "authorization_id": "AUTH-SYNTH-ED25519-001",
        "issuer_id": "lab-owner-key-01",
        "authorized_by": "operator-001",
        "issued_at": "2026-12-18T14:00:00Z",
        "expires_at": "2026-12-18T16:00:00Z",
        "environment_id": "isolated-fixture-01",
        "assets": ["synthetic-app-01"],
        "techniques": ["fixture_review", "synthetic_validation", "read_only_inventory"],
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


class Ed25519AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        anchor_private, anchor_public = generate_ed25519_keypair()
        self.ledger_directory = Path(self.tmp.name) / "ledger"
        self.ledger_directory.mkdir(mode=0o700)
        self.anchor = SignedFileLedgerAnchor(
            Path(self.tmp.name) / "external" / "authorization.anchor",
            Ed25519PrivateKey.from_private_bytes(anchor_private),
            Ed25519PublicKey.from_public_bytes(anchor_public),
        )
        self.ledger = AuthorizationConsumptionLedger(
            self.ledger_directory / "ledger.sqlite3", anchor=self.anchor,
        )
        self.private_key, self.public_key = generate_ed25519_keypair()
        self.auth = authorization()
        self.signature = sign_authorization(
            self.auth, key_id="lab-owner-key-01",
            private_key_bytes=self.private_key, now=NOW,
        )
        self.keyring = Ed25519KeyringVerifier({
            "lab-owner-key-01": self.public_key,
        })

    def tearDown(self):
        self.tmp.cleanup()

    def verify(self, auth=None, signature=None, keyring=None):
        selected_auth = self.auth if auth is None else auth
        selected_signature = self.signature if signature is None else signature
        selected_keyring = self.keyring if keyring is None else keyring
        return authenticate_authorization(
            selected_auth,
            selected_keyring.verifier_for(selected_signature),
            now=NOW,
        )

    def test_valid_signature_authenticates_complete_authorization(self):
        checked = self.verify()
        self.assertEqual(checked["authorization_id"], self.auth["authorization_id"])

    def test_signature_is_deterministic_and_domain_separated(self):
        second = sign_authorization(
            self.auth, key_id="lab-owner-key-01",
            private_key_bytes=self.private_key, now=NOW,
        )
        self.assertEqual(self.signature, second)
        self.assertTrue(canonical_authorization_bytes(self.auth).startswith(
            b"CYBER_IA2_LAB_AUTHORIZATION_V1"
        ))

    def test_tampering_with_any_scope_or_limit_invalidates_signature(self):
        mutations = (
            {"assets": ["synthetic-app-02"]},
            {"techniques": ["fixture_review"]},
            {"limits": {"max_operations": 2, "max_result_bytes": 2048}},
            {"expires_at": "2026-12-18T15:30:00Z"},
            {"authorized_by": "different-operator"},
            {"isolation": {
                "isolated_environment": True,
                "synthetic_data_only": True,
                "outbound_network_disabled": False,
            }},
        )
        for mutation in mutations:
            altered = copy.deepcopy(self.auth)
            altered.update(mutation)
            with self.subTest(mutation=mutation):
                with self.assertRaises(LabAuthorizationError):
                    self.verify(auth=altered)

    def test_wrong_key_unknown_key_and_revoked_key_fail_closed(self):
        wrong_private, wrong_public = generate_ed25519_keypair()
        wrong_signature = sign_authorization(
            self.auth, key_id="lab-owner-key-01",
            private_key_bytes=wrong_private, now=NOW,
        )
        with self.assertRaises(LabAuthorizationError):
            self.verify(signature=wrong_signature)
        unknown = Ed25519KeyringVerifier({"other-key": wrong_public})
        with self.assertRaises(LabAuthorizationError):
            self.verify(keyring=unknown)
        revoked = Ed25519KeyringVerifier(
            {"lab-owner-key-01": self.public_key},
            revoked_key_ids={"lab-owner-key-01"},
        )
        with self.assertRaises(LabAuthorizationError):
            self.verify(keyring=revoked)

    def test_live_keyring_applies_revocation_without_rebuilding_verifier(self):
        state = {
            "schema": "cyber-ia2-issuer-keyring-v1",
            "revision": 1,
            "trusted_public_keys": {"lab-owner-key-01": self.public_key},
            "revoked_key_ids": set(),
        }
        live = LiveEd25519KeyringVerifier(lambda: state)
        verifier = live.verifier_for(self.signature)
        self.assertTrue(verifier(self.auth))

        state["revision"] = 2
        state["revoked_key_ids"] = {"lab-owner-key-01"}
        with self.assertRaises(AuthorizationSignatureError):
            verifier(self.auth)

    def test_live_keyring_rejects_revision_rollback(self):
        state = {
            "schema": "cyber-ia2-issuer-keyring-v1",
            "revision": 2,
            "trusted_public_keys": {"lab-owner-key-01": self.public_key},
            "revoked_key_ids": set(),
        }
        live = LiveEd25519KeyringVerifier(lambda: state)
        verifier = live.verifier_for(self.signature)
        self.assertTrue(verifier(self.auth))
        state["revision"] = 1
        with self.assertRaises(AuthorizationSignatureError):
            verifier(self.auth)

    def test_live_keyring_rejects_same_revision_content_change(self):
        state = {
            "schema": "cyber-ia2-issuer-keyring-v1",
            "revision": 1,
            "trusted_public_keys": {"lab-owner-key-01": self.public_key},
            "revoked_key_ids": set(),
        }
        live = LiveEd25519KeyringVerifier(lambda: state)
        verifier = live.verifier_for(self.signature)
        self.assertTrue(verifier(self.auth))
        state["revoked_key_ids"] = {"lab-owner-key-01"}
        with self.assertRaises(AuthorizationSignatureError):
            verifier(self.auth)

    def test_live_keyring_provider_failure_fails_closed(self):
        def unavailable():
            raise OSError("offline")
        live = LiveEd25519KeyringVerifier(unavailable)
        with self.assertRaises(AuthorizationSignatureError):
            live.verifier_for(self.signature)(self.auth)

    def test_key_id_must_match_issuer(self):
        altered = dict(self.signature, key_id="other-key")
        with self.assertRaises(LabAuthorizationError):
            self.verify(signature=altered)

    def test_rejects_malformed_signature_envelopes(self):
        malformed = (
            {},
            dict(self.signature, algorithm="RSA"),
            dict(self.signature, extra="unexpected"),
            dict(self.signature, signature="%%%"),
            dict(self.signature, signature="AA=="),
        )
        for envelope in malformed:
            with self.subTest(envelope=envelope):
                with self.assertRaises(LabAuthorizationError):
                    self.verify(signature=envelope)

    def test_signing_requires_matching_issuer_and_valid_private_key(self):
        with self.assertRaises(AuthorizationSignatureError):
            sign_authorization(
                self.auth, key_id="other-key",
                private_key_bytes=self.private_key, now=NOW,
            )
        with self.assertRaises(AuthorizationSignatureError):
            sign_authorization(
                self.auth, key_id="lab-owner-key-01",
                private_key_bytes=b"short", now=NOW,
            )

    def test_adapter_accepts_signed_authorization_and_rejects_tampering(self):
        adapter = SyntheticLabAdapter(
            {"synthetic-app-01": {"record": {"safe": True}}},
            self.keyring.verifier_for(self.signature),
            self.ledger,
        )
        result = adapter.execute(
            self.auth, asset_id="synthetic-app-01", operation="fixture.read",
            arguments={"record_id": "record"}, operation_id="signed-op-001", now=NOW,
        )
        self.assertEqual(result["record"], {"safe": True})
        altered = copy.deepcopy(self.auth)
        altered["assets"] = ["different-asset"]
        with self.assertRaises(LabAdapterError):
            adapter.execute(
                altered, asset_id="synthetic-app-01", operation="fixture.read",
                arguments={"record_id": "record"}, operation_id="signed-op-002", now=NOW,
            )


    def test_trusted_signature_key_must_match_authorization_issuer(self):
        other_private, other_public = generate_ed25519_keypair()
        wrong_key_signature = Ed25519PrivateKey.from_private_bytes(other_private).sign(
            canonical_authorization_bytes(self.auth)
        )
        envelope = {
            "algorithm": "Ed25519",
            "key_id": "other-key",
            "signature": __import__("base64").b64encode(wrong_key_signature).decode("ascii"),
        }
        keyring = Ed25519KeyringVerifier({
            "lab-owner-key-01": self.public_key,
            "other-key": other_public,
        })
        with self.assertRaisesRegex(AuthorizationSignatureError, "does not match"):
            keyring.verifier_for(envelope)(self.auth)

if __name__ == "__main__":
    unittest.main()
