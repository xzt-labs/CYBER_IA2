import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from lab_authorization_anchor import SignedFileLedgerAnchor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from lab_authorization_contract import (
    AUTHORIZATION_SCHEMA, LabAuthorizationError, authenticate_authorization,
    authorization_digest, validate_authorization,
)
from lab_authorization_ledger import AuthorizationConsumptionLedger
from synthetic_lab_adapter import LabAdapterError, SyntheticFixtureAdapter as SyntheticLabAdapter


NOW = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)


def authorization(**overrides):
    value = {
        "schema": AUTHORIZATION_SCHEMA,
        "schema_version": 1,
        "authorization_id": "AUTH-SYNTH-001",
        "issuer_id": "lab-owner",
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


def trusted_issuer(record):
    return record.get("issuer_id") == "lab-owner" and record.get("authorized_by") == "operator-001"


class LabAuthorizationContractTests(unittest.TestCase):
    def test_accepts_valid_time_bounded_contract(self):
        checked = validate_authorization(authorization(), now=NOW)
        self.assertEqual(checked["authorization_id"], "AUTH-SYNTH-001")

    def test_rejects_missing_and_unknown_fields(self):
        missing = authorization()
        del missing["authorized_by"]
        with self.assertRaises(LabAuthorizationError):
            validate_authorization(missing, now=NOW)
        extra = authorization(unbounded=True)
        with self.assertRaises(LabAuthorizationError):
            validate_authorization(extra, now=NOW)

    def test_rejects_non_integer_schema_versions(self):
        for version in (True, 1.0, "1"):
            with self.subTest(version=version):
                with self.assertRaises(LabAuthorizationError):
                    validate_authorization(authorization(schema_version=version), now=NOW)

    def test_rejects_expired_and_not_yet_valid_contracts(self):
        expired = authorization(expires_at="2026-12-18T14:59:59Z")
        future = authorization(issued_at="2026-12-18T15:00:01Z")
        with self.assertRaises(LabAuthorizationError):
            validate_authorization(expired, now=NOW)
        with self.assertRaises(LabAuthorizationError):
            validate_authorization(future, now=NOW)

    def test_rejects_validity_longer_than_one_day(self):
        value = authorization(expires_at="2026-12-19T14:00:01Z")
        with self.assertRaises(LabAuthorizationError):
            validate_authorization(value, now=NOW)

    def test_rejects_duplicate_or_unsupported_assets_and_techniques(self):
        for value in (
            authorization(assets=["synthetic-app-01", "synthetic-app-01"]),
            authorization(assets=["https://example.invalid"]),
            authorization(techniques=["fixture_review", "exploit"]),
            authorization(techniques=["fixture_review", "fixture_review"]),
        ):
            with self.subTest(value=value):
                with self.assertRaises(LabAuthorizationError):
                    validate_authorization(value, now=NOW)

    def test_requires_mandatory_stop_conditions_and_isolation_attestations(self):
        missing_stop = authorization(stop_conditions=["budget_exhausted"])
        unsafe_isolation = authorization(isolation={
            "isolated_environment": True,
            "synthetic_data_only": True,
            "outbound_network_disabled": False,
        })
        for value in (missing_stop, unsafe_isolation):
            with self.subTest(value=value):
                with self.assertRaises(LabAuthorizationError):
                    validate_authorization(value, now=NOW)

    def test_rejects_boolean_or_excessive_resource_limits(self):
        for limits in (
            {"max_operations": True, "max_result_bytes": 100},
            {"max_operations": 101, "max_result_bytes": 100},
            {"max_operations": 1, "max_result_bytes": 65537},
            {"max_operations": 1, "max_result_bytes": 100, "unbounded": True},
        ):
            with self.subTest(limits=limits):
                with self.assertRaises(LabAuthorizationError):
                    validate_authorization(authorization(limits=limits), now=NOW)

    def test_external_trust_anchor_is_mandatory_and_fail_closed(self):
        with self.assertRaises(LabAuthorizationError):
            authenticate_authorization(authorization(), None, now=NOW)
        with self.assertRaises(LabAuthorizationError):
            authenticate_authorization(authorization(), lambda _: False, now=NOW)
        with self.assertRaises(LabAuthorizationError):
            authenticate_authorization(
                authorization(), lambda _: (_ for _ in ()).throw(RuntimeError("bad signature")),
                now=NOW,
            )
        checked = authenticate_authorization(authorization(), trusted_issuer, now=NOW)
        self.assertEqual(checked["authorization_id"], "AUTH-SYNTH-001")

    def test_digest_is_stable_and_is_not_presented_as_a_signature(self):
        value = authorization()
        self.assertEqual(authorization_digest(value), authorization_digest(copy.deepcopy(value)))
        self.assertEqual(len(authorization_digest(value)), 64)


class SyntheticLabAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger_directory = Path(self.tmp.name) / "ledger"
        self.ledger_directory.mkdir(mode=0o700)
        self.ledger_path = self.ledger_directory / "ledger.sqlite3"
        self.anchor_path = Path(self.tmp.name) / "external" / "authorization.anchor"
        self.anchor_key = Ed25519PrivateKey.generate()
        self.anchor = SignedFileLedgerAnchor(
            self.anchor_path, self.anchor_key, self.anchor_key.public_key(),
        )
        self.ledger = AuthorizationConsumptionLedger(self.ledger_path, anchor=self.anchor)
        self.auth = authorization()
        self.operation_index = 0
        self.adapter = self.make_adapter()

    def tearDown(self):
        self.tmp.cleanup()

    def make_adapter(self, verifier=trusted_issuer, ledger=None):
        return SyntheticLabAdapter(
            {"synthetic-app-01": {
                "access-control-observation": {"principal": "synthetic-user", "result": "denied"},
                "metadata": {"fixture": True},
            }},
            verifier,
            self.ledger if ledger is None else ledger,
        )

    def run_operation(self, operation, arguments, *, auth=None, asset="synthetic-app-01", operation_id=None):
        self.operation_index += 1
        return self.adapter.execute(
            auth or self.auth, asset_id=asset, operation=operation,
            arguments=arguments,
            operation_id=operation_id or f"test-op-{self.operation_index}",
            now=NOW,
        )

    def test_read_and_compare_only_preloaded_fixture_data(self):
        read = self.run_operation("fixture.read", {"record_id": "metadata"})
        self.assertEqual(read["record"], {"fixture": True})
        compared = self.run_operation("fixture.compare", {
            "record_id": "access-control-observation",
            "expected": {"principal": "synthetic-user", "result": "denied"},
        })
        self.assertTrue(compared["matches"])

    def test_inventory_returns_only_fixture_record_ids(self):
        result = self.run_operation("fixture.inventory", {})
        self.assertEqual(result["record_ids"], ["access-control-observation", "metadata"])

    def test_rejects_asset_outside_scope_and_unknown_asset(self):
        for asset in ("production-app", "synthetic-app-02"):
            with self.subTest(asset=asset):
                with self.assertRaises(LabAdapterError):
                    self.run_operation("fixture.inventory", {}, asset=asset)

    def test_rejects_technique_not_granted(self):
        restricted = authorization(techniques=["fixture_review"])
        with self.assertRaises(LabAdapterError):
            self.run_operation("fixture.compare", {
                "record_id": "metadata", "expected": {"fixture": True},
            }, auth=restricted)

    def test_rejects_unknown_operation_and_malformed_arguments(self):
        with self.assertRaises(LabAdapterError):
            self.run_operation("network.scan", {})
        with self.assertRaises(LabAdapterError):
            self.run_operation("fixture.read", {"record_id": "metadata", "host": "127.0.0.1"})
        with self.assertRaises(LabAdapterError):
            self.run_operation("fixture.read", {"record_id": "../outside"})

    def test_revalidates_authentication_and_expiry_on_each_operation(self):
        with self.assertRaises(LabAdapterError):
            self.adapter.execute(
                authorization(), asset_id="synthetic-app-01",
                operation="fixture.inventory", arguments={}, operation_id="expired-op",
                now=NOW + timedelta(hours=2),
            )
        untrusted = self.make_adapter(verifier=lambda _: False)
        with self.assertRaises(LabAdapterError):
            untrusted.execute(
                self.auth, asset_id="synthetic-app-01",
                operation="fixture.inventory", arguments={}, operation_id="untrusted-op",
                now=NOW,
            )

    def test_operation_budget_is_enforced(self):
        self.run_operation("fixture.inventory", {})
        self.run_operation("fixture.inventory", {})
        self.run_operation("fixture.inventory", {})
        with self.assertRaisesRegex(LabAdapterError, "budget exhausted"):
            self.run_operation("fixture.inventory", {})

    def test_budget_survives_adapter_and_process_object_recreation(self):
        self.run_operation("fixture.inventory", {})
        self.run_operation("fixture.inventory", {})
        self.run_operation("fixture.inventory", {})
        restarted_ledger = AuthorizationConsumptionLedger(self.ledger_path, anchor=self.anchor)
        restarted_adapter = self.make_adapter(ledger=restarted_ledger)
        with self.assertRaisesRegex(LabAdapterError, "budget exhausted"):
            restarted_adapter.execute(
                self.auth, asset_id="synthetic-app-01", operation="fixture.inventory",
                arguments={}, operation_id="after-restart", now=NOW,
            )

    def test_duplicate_operation_id_is_rejected_without_extra_consumption(self):
        self.run_operation("fixture.inventory", {}, operation_id="stable-request")
        with self.assertRaisesRegex(LabAdapterError, "Duplicate or replayed"):
            self.run_operation("fixture.inventory", {}, operation_id="stable-request")
        self.run_operation("fixture.inventory", {}, operation_id="next-request")
        self.run_operation("fixture.inventory", {}, operation_id="third-request")
        with self.assertRaisesRegex(LabAdapterError, "budget exhausted"):
            self.run_operation("fixture.inventory", {}, operation_id="fourth-request")

    def test_concurrent_operations_never_exceed_budget(self):
        def attempt(index):
            try:
                self.adapter.execute(
                    self.auth, asset_id="synthetic-app-01", operation="fixture.inventory",
                    arguments={}, operation_id=f"parallel-{index}", now=NOW,
                )
                return True
            except LabAdapterError:
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(attempt, range(8)))
        self.assertEqual(sum(outcomes), self.auth["limits"]["max_operations"])
        self.assertTrue(self.ledger.verify()["valid"])

    def test_same_authorization_id_with_changed_contract_is_rejected(self):
        self.run_operation("fixture.inventory", {})
        altered = authorization(assets=["synthetic-app-01"], limits={
            "max_operations": 4, "max_result_bytes": 2048,
        })
        with self.assertRaisesRegex(LabAdapterError, "different contract"):
            self.run_operation("fixture.inventory", {}, auth=altered)

    def test_oversized_operation_arguments_are_rejected_without_consuming_budget(self):
        oversized = {
            "record_id": "metadata",
            "expected": {"payload": "x" * 70000},
        }
        with self.assertRaisesRegex(LabAdapterError, "arguments exceed"):
            self.run_operation("fixture.compare", oversized)
        self.assertEqual(
            len(self.ledger.history(namespace="cyber_ia2.lab_authorization")), 0,
        )

    def test_result_size_limit_is_enforced_without_consuming_budget(self):
        tiny = authorization(limits={"max_operations": 2, "max_result_bytes": 16})
        adapter = SyntheticLabAdapter(
            {"synthetic-app-01": {"large": {"payload": "x" * 100}}},
            trusted_issuer, self.ledger,
        )
        for index in range(2):
            with self.assertRaisesRegex(LabAdapterError, "result exceeds"):
                adapter.execute(
                    tiny, asset_id="synthetic-app-01", operation="fixture.read",
                    arguments={"record_id": "large"}, operation_id=f"too-large-{index}", now=NOW,
                )
        self.assertEqual(len(self.ledger.history(namespace="cyber_ia2.lab_authorization")), 0)

    def test_corrupted_ledger_blocks_operation(self):
        with self.ledger.connect() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        Path(f"{self.ledger.path}-wal").unlink(missing_ok=True)
        Path(f"{self.ledger.path}-shm").unlink(missing_ok=True)
        self.ledger.path.write_bytes(b"not a SQLite database")
        with self.assertRaisesRegex(LabAdapterError, "ledger unavailable"):
            self.adapter.execute(
                self.auth, asset_id="synthetic-app-01", operation="fixture.inventory",
                arguments={}, operation_id="blocked-by-corruption", now=NOW,
            )

    def _write_anchor_private_key(self):
        path = Path(self.tmp.name) / "anchor-private.pem"
        path.write_bytes(self.anchor_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        path.chmod(0o600)
        return path

    def test_committed_consumption_survives_abrupt_process_exit_and_restart(self):
        digest = authorization_digest(self.auth)
        code = """
import os, sys
from cryptography.hazmat.primitives import serialization
from lab_authorization_anchor import SignedFileLedgerAnchor
from lab_authorization_ledger import AuthorizationConsumptionLedger
key = serialization.load_pem_private_key(open(sys.argv[3], "rb").read(), password=None)
anchor = SignedFileLedgerAnchor(sys.argv[2], key, key.public_key())
ledger = AuthorizationConsumptionLedger(sys.argv[1], anchor=anchor)
ledger.consume_authorization_operation(
    authorization_id="AUTH-SYNTH-001",
    authorization_digest=sys.argv[4],
    max_operations=3,
    operation_id="committed-before-crash",
    asset_id="synthetic-app-01",
    operation="fixture.inventory",
)
os._exit(23)
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.ledger_path), str(self.anchor_path),
             str(self._write_anchor_private_key()), digest],
            cwd=str(Path(__file__).resolve().parents[1]),
            timeout=15,
        )
        self.assertEqual(result.returncode, 23)

        recovered = AuthorizationConsumptionLedger(self.ledger_path, anchor=self.anchor)
        audit = recovered.verify_authorization_history()
        self.assertTrue(audit["valid"], audit)
        self.assertEqual(audit["operations"], 1)
        with self.assertRaisesRegex(Exception, "Duplicate or replayed"):
            recovered.consume_authorization_operation(
                authorization_id="AUTH-SYNTH-001",
                authorization_digest=digest, max_operations=3,
                operation_id="committed-before-crash",
                asset_id="synthetic-app-01", operation="fixture.inventory",
            )
        next_event = recovered.consume_authorization_operation(
            authorization_id="AUTH-SYNTH-001",
            authorization_digest=digest, max_operations=3,
            operation_id="after-restart-2",
            asset_id="synthetic-app-01", operation="fixture.inventory",
        )
        self.assertEqual(next_event["consumed"], 2)
        self.assertEqual(next_event["remaining"], 1)

    def test_crash_after_external_anchor_before_sqlite_commit_fails_closed(self):
        digest = authorization_digest(self.auth)
        code = """
import os, sys
from cryptography.hazmat.primitives import serialization
from lab_authorization_anchor import SignedFileLedgerAnchor
from lab_authorization_ledger import AuthorizationConsumptionLedger

class CrashAfterAnchor(SignedFileLedgerAnchor):
    def append(self, sequence, ledger_hash):
        super().append(sequence, ledger_hash)
        os._exit(25)

key = serialization.load_pem_private_key(open(sys.argv[3], "rb").read(), password=None)
anchor = CrashAfterAnchor(sys.argv[2], key, key.public_key())
ledger = AuthorizationConsumptionLedger(sys.argv[1], anchor=anchor)
ledger.consume_authorization_operation(
    authorization_id="AUTH-SYNTH-001",
    authorization_digest=sys.argv[4],
    max_operations=3,
    operation_id="crash-between-anchor-and-sqlite",
    asset_id="synthetic-app-01",
    operation="fixture.inventory",
)
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.ledger_path), str(self.anchor_path),
             str(self._write_anchor_private_key()), digest],
            cwd=str(Path(__file__).resolve().parents[1]),
            timeout=15,
        )
        self.assertEqual(result.returncode, 25)

        recovered = AuthorizationConsumptionLedger(self.ledger_path, anchor=self.anchor)
        audit = recovered.verify_authorization_history()
        self.assertFalse(audit["valid"])
        self.assertEqual(audit["reason"], "external_anchor_mismatch")
        with self.assertRaisesRegex(LabAdapterError, "External ledger anchor"):
            self.run_operation(
                "fixture.inventory", {}, operation_id="blocked-after-anchor-crash",
            )

    def test_uncommitted_event_is_rolled_back_after_abrupt_process_exit(self):
        self.run_operation("fixture.inventory", {}, operation_id="committed-before-interruption")
        code = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("BEGIN IMMEDIATE")
db.execute('''
INSERT INTO execution_events (
 event_id,created_at,namespace,task_fingerprint,task,status,tool,tool_version,
 model,environment,duration_ms,cost_microunits,evidence_sha256,
 validator_results,metadata,previous_hash,event_hash
) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
''', (
 "uncommitted-crash-event", "2026-12-18T15:00:00+00:00",
 "cyber_ia2.lab_authorization", "f"*64, "uncommitted operation",
 "completed", "synthetic_lab_adapter", "1", "none", "synthetic_fixture",
 0, None, "e"*64, "[]",
 '{"kind":"lab_authorization_operation_v1","auth_id":"AUTH-SYNTH-001"}',
 "0"*64, "0"*64,
))
os._exit(24)
"""
        result = subprocess.run(
            [sys.executable, "-c", code, str(self.ledger_path)],
            cwd=str(Path(__file__).resolve().parents[1]),
            timeout=15,
        )
        self.assertEqual(result.returncode, 24)
        recovered = AuthorizationConsumptionLedger(self.ledger_path, anchor=self.anchor)
        audit = recovered.verify_authorization_history()
        self.assertTrue(audit["valid"], audit)
        self.assertEqual(audit["operations"], 1)
        self.assertEqual(len(recovered.history(namespace="cyber_ia2.lab_authorization")), 1)

    def test_authorization_history_detects_semantic_tampering_even_if_chain_is_rehashed(self):
        self.run_operation("fixture.inventory", {}, operation_id="semantic-tamper-test")
        with self.ledger.connect() as db:
            db.execute("DROP TRIGGER execution_events_no_update")
            row = db.execute(
                "SELECT * FROM execution_events WHERE namespace=?",
                ("cyber_ia2.lab_authorization",),
            ).fetchone()
            item = dict(row)
            metadata = json.loads(item["metadata"])
            metadata["ordinal"] = 2
            db.execute(
                "UPDATE execution_events SET metadata=? WHERE sequence=?",
                (json.dumps(metadata, sort_keys=True, separators=(",", ":")), item["sequence"]),
            )
            from execution_ledger import _canonical, _digest
            payload = {
                key: item[key] for key in (
                    "event_id", "created_at", "namespace", "task_fingerprint", "task",
                    "status", "tool", "tool_version", "model", "environment",
                    "duration_ms", "cost_microunits", "evidence_sha256", "previous_hash",
                )
            }
            payload["validator_results"] = json.loads(item["validator_results"])
            payload["metadata"] = metadata
            new_hash = _digest(item["previous_hash"], _canonical(payload))
            db.execute(
                "UPDATE execution_events SET event_hash=? WHERE sequence=?",
                (new_hash, item["sequence"]),
            )
        self.assertTrue(self.ledger.verify()["valid"])
        audit = self.ledger.verify_authorization_history()
        self.assertFalse(audit["valid"])
        self.assertEqual(audit["reason"], "authorization_event_invalid")
        with self.assertRaisesRegex(LabAdapterError, "history is malformed"):
            self.run_operation("fixture.inventory", {}, operation_id="after-tampering")

    def test_authorization_history_audit_is_idempotent_and_does_not_mutate_ledger(self):
        self.run_operation("fixture.inventory", {}, operation_id="audit-idempotent-1")
        self.run_operation("fixture.inventory", {}, operation_id="audit-idempotent-2")
        before = self.ledger.verify()
        first = self.ledger.verify_authorization_history()
        second = self.ledger.verify_authorization_history()
        after = self.ledger.verify()
        self.assertTrue(first["valid"], first)
        self.assertEqual(first, second)
        self.assertEqual(before, after)
        self.assertEqual(first["operations"], 2)

    def test_anchor_tracks_authorization_events_across_unrelated_ledger_entries(self):
        from execution_ledger import ExecutionLedger
        general = ExecutionLedger(self.ledger_path)
        general.append(
            namespace="cyber_ia2.general", task="synthetic unrelated event",
            status="completed", tool="fixture", evidence={"ok": True}, duration_ms=0,
        )
        self.run_operation("fixture.inventory", {}, operation_id="auth-after-general")
        self.assertTrue(self.ledger.verify_authorization_history()["valid"])
        general.append(
            namespace="cyber_ia2.general", task="another unrelated event",
            status="completed", tool="fixture", evidence={"ok": True}, duration_ms=0,
        )
        self.assertTrue(self.ledger.verify_authorization_history()["valid"])
        self.run_operation("fixture.inventory", {}, operation_id="auth-after-second-general")
        audit = self.ledger.verify_authorization_history()
        self.assertTrue(audit["valid"], audit)
        self.assertEqual(audit["operations"], 2)

    def test_external_anchor_ahead_of_sqlite_blocks_recovery_and_new_operations(self):
        self.anchor.append(1, "a" * 64)
        audit = self.ledger.verify_authorization_history()
        self.assertFalse(audit["valid"])
        self.assertEqual(audit["reason"], "external_anchor_mismatch")
        with self.assertRaisesRegex(LabAdapterError, "External ledger anchor"):
            self.run_operation("fixture.inventory", {}, operation_id="anchor-ahead-denied")

    def test_sqlite_rollback_against_newer_external_anchor_is_detected(self):
        import shutil
        import sqlite3
        backup_path = Path(self.tmp.name) / "empty-ledger-backup.sqlite3"
        with sqlite3.connect(self.ledger_path) as source, sqlite3.connect(backup_path) as backup:
            source.backup(backup)
        self.run_operation("fixture.inventory", {}, operation_id="anchor-rollback-test")
        with self.ledger.connect() as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        Path(f"{self.ledger_path}-wal").unlink(missing_ok=True)
        Path(f"{self.ledger_path}-shm").unlink(missing_ok=True)
        shutil.copy2(backup_path, self.ledger_path)
        audit = self.ledger.verify_authorization_history()
        self.assertFalse(audit["valid"])
        self.assertEqual(audit["reason"], "external_anchor_mismatch")
        with self.assertRaisesRegex(LabAdapterError, "External ledger anchor"):
            self.run_operation("fixture.inventory", {}, operation_id="after-sqlite-rollback")

    def test_fixture_store_is_copied_and_return_values_do_not_mutate_it(self):
        source = {"synthetic-app-01": {"metadata": {"fixture": True}}}
        adapter = SyntheticLabAdapter(source, trusted_issuer, self.ledger)
        source["synthetic-app-01"]["metadata"]["fixture"] = False
        result = adapter.execute(
            self.auth, asset_id="synthetic-app-01", operation="fixture.read",
            arguments={"record_id": "metadata"}, operation_id="copy-test-1", now=NOW,
        )
        result["record"]["fixture"] = False
        second = adapter.execute(
            self.auth, asset_id="synthetic-app-01", operation="fixture.read",
            arguments={"record_id": "metadata"}, operation_id="copy-test-2", now=NOW,
        )
        self.assertTrue(second["record"]["fixture"])


if __name__ == "__main__":
    unittest.main()
