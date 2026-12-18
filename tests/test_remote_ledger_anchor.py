import tempfile
import threading
import unittest
from pathlib import Path

from lab_authorization_anchor import LedgerAnchorError
from lab_authorization_ledger import AuthorizationConsumptionLedger
from remote_ledger_anchor import RemoteMonotonicLedgerAnchor


_GENESIS = "0" * 64


class FakeLinearizableAnchorService:
    """Test double only; not a production security boundary."""

    def __init__(self):
        self.lock = threading.Lock()
        self.states = {}

    def read_checkpoint(self, anchor_id):
        with self.lock:
            return dict(self.states.get(anchor_id, {
                "anchor_id": anchor_id,
                "version": 0,
                "checkpoint_sequence": 0,
                "ledger_sequence": 0,
                "ledger_hash": _GENESIS,
                "operation_id": None,
            }))

    def compare_and_swap(
        self, anchor_id, *, expected_version, expected_sequence,
        expected_hash, new_checkpoint,
    ):
        with self.lock:
            current = self.states.get(anchor_id, {
                "anchor_id": anchor_id,
                "version": 0,
                "checkpoint_sequence": 0,
                "ledger_sequence": 0,
                "ledger_hash": _GENESIS,
                "operation_id": None,
            })
            if (current["version"] != expected_version
                    or current["ledger_sequence"] != expected_sequence
                    or current["ledger_hash"] != expected_hash):
                return False
            self.states[anchor_id] = {
                **new_checkpoint, "version": current["version"] + 1,
            }
            return True


class LostAcknowledgementService(FakeLinearizableAnchorService):
    def __init__(self):
        super().__init__()
        self.lose_next_ack = True

    def compare_and_swap(self, *args, **kwargs):
        result = super().compare_and_swap(*args, **kwargs)
        if result and self.lose_next_ack:
            self.lose_next_ack = False
            raise TimeoutError("simulated response lost after durable CAS")
        return result


class RemoteMonotonicLedgerAnchorTests(unittest.TestCase):
    def setUp(self):
        self.service = FakeLinearizableAnchorService()
        self.anchor = RemoteMonotonicLedgerAnchor(
            anchor_id="cyber-ia2/test-ledger", backend=self.service,
        )

    def test_genesis_is_provisioned_and_verified(self):
        self.assertTrue(self.anchor.verify_matches(0, _GENESIS)["valid"])

    def test_atomic_cas_advances_monotonic_checkpoint(self):
        first = self.anchor.append(4, "a" * 64, operation_id="op-1")
        self.assertEqual(first["sequence"], 1)
        self.assertTrue(self.anchor.verify_matches(4, "a" * 64)["valid"])
        second = self.anchor.append(9, "b" * 64, operation_id="op-2")
        self.assertEqual(second["sequence"], 2)
        with self.assertRaises(LedgerAnchorError):
            self.anchor.verify_matches(4, "a" * 64)

    def test_stale_or_rollback_write_is_rejected(self):
        self.anchor.append(7, "a" * 64, operation_id="op-1")
        with self.assertRaises(LedgerAnchorError):
            self.anchor.append(6, "b" * 64, operation_id="rollback")

    def test_lost_acknowledgement_is_resolved_by_authoritative_read(self):
        service = LostAcknowledgementService()
        anchor = RemoteMonotonicLedgerAnchor(
            anchor_id="cyber-ia2/lost-ack", backend=service,
        )
        result = anchor.append(1, "c" * 64, operation_id="same-operation")
        self.assertTrue(result["idempotent"])
        self.assertTrue(anchor.verify_matches(1, "c" * 64)["valid"])

    def test_compare_and_swap_allows_only_one_concurrent_writer(self):
        barrier = threading.Barrier(2)
        results = []
        lock = threading.Lock()

        def writer(sequence, digest, operation_id):
            barrier.wait()
            try:
                result = self.anchor.append(sequence, digest, operation_id=operation_id)
                value = ("accepted", result)
            except LedgerAnchorError as error:
                value = ("rejected", str(error))
            with lock:
                results.append(value)

        threads = [
            threading.Thread(target=writer, args=(1, "d" * 64, "writer-a")),
            threading.Thread(target=writer, args=(1, "e" * 64, "writer-b")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(sum(result[0] == "accepted" for result in results), 1)
        self.assertEqual(sum(result[0] == "rejected" for result in results), 1)

    def test_wrong_anchor_identity_and_malformed_remote_state_fail_closed(self):
        state = self.service.states
        state["cyber-ia2/test-ledger"] = {
            "anchor_id": "another-ledger", "version": 0,
            "checkpoint_sequence": 0, "ledger_sequence": 0,
            "ledger_hash": _GENESIS, "operation_id": None,
        }
        with self.assertRaises(LedgerAnchorError):
            self.anchor.verify_matches(0, _GENESIS)

    def test_authorization_ledger_consumes_against_remote_monotonic_anchor(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = AuthorizationConsumptionLedger(
                Path(directory) / "ledger.sqlite3", anchor=self.anchor,
            )
            result = ledger.consume_authorization_operation(
                authorization_id="AUTH-REMOTE-SYNTHETIC",
                authorization_digest="1" * 64,
                max_operations=2,
                operation_id="remote-ledger-operation-1",
                asset_id="synthetic-asset-1",
                operation="fixture.inventory",
            )
            self.assertEqual(result["remaining"], 1)
            audit = ledger.verify_authorization_history()
            self.assertTrue(audit["valid"], audit)
            self.assertEqual(audit["operations"], 1)
            self.assertTrue(self.anchor.verify_matches(
                result["sequence"], result["event_hash"],
            )["valid"])

    def test_missing_operation_id_is_rejected(self):
        with self.assertRaises(LedgerAnchorError):
            self.anchor.append(1, "f" * 64)


if __name__ == "__main__":
    unittest.main()
