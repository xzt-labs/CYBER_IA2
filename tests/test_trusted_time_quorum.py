"""Adversarial tests for the 2-of-3 trusted-time checkpoint register."""
from __future__ import annotations

import threading
import unittest

from trusted_time import TRUSTED_TIME_GENESIS_FINGERPRINT
from trusted_time_quorum import (
    QuorumCheckpointError,
    QuorumTrustedTimeSequenceStore,
)


GENESIS = {
    "sequence": 0,
    "utc_time": None,
    "fingerprint": TRUSTED_TIME_GENESIS_FINGERPRINT,
}


class MemoryStore:
    def __init__(self, value=None, *, fail_read=False, cas_result=True, raise_after_commit=False):
        self.value = dict(value or GENESIS)
        self.fail_read = fail_read
        self.cas_result = cas_result
        self.raise_after_commit = raise_after_commit
        self.lock = threading.Lock()

    def read(self):
        if self.fail_read:
            raise OSError("read unavailable")
        with self.lock:
            return dict(self.value)

    def compare_and_set(self, expected, new, utc_time, fingerprint):
        with self.lock:
            if self.value["sequence"] != expected:
                return False
            if self.cas_result is not True:
                return self.cas_result
            self.value = {
                "sequence": new,
                "utc_time": utc_time,
                "fingerprint": fingerprint,
            }
            if self.raise_after_commit:
                raise TimeoutError("commit response lost")
            return True


def checkpoint(sequence, utc_time, fingerprint):
    return {
        "sequence": sequence,
        "utc_time": utc_time,
        "fingerprint": fingerprint,
    }


class QuorumTrustedTimeSequenceStoreTests(unittest.TestCase):
    def stores(self):
        return [MemoryStore(), MemoryStore(), MemoryStore()]

    def test_requires_exactly_three_distinct_replicas(self):
        one = MemoryStore()
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore([one, one, one])
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore([one, MemoryStore()])

    def test_reads_genesis_from_quorum(self):
        stores = self.stores()
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertEqual(quorum.read(), GENESIS)

    def test_reads_majority_and_tolerates_one_stale_replica(self):
        stores = self.stores()
        current = checkpoint(4, "2026-12-18T20:00:00Z", "a" * 64)
        stores[0].value = dict(current)
        stores[1].value = dict(current)
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertEqual(quorum.read(), current)

    def test_rejects_minority_higher_sequence_instead_of_rolling_back(self):
        stores = self.stores()
        stores[0].value = checkpoint(9, "2026-12-18T20:00:09Z", "9" * 64)
        with self.assertRaisesRegex(QuorumCheckpointError, "lacks a matching quorum"):
            QuorumTrustedTimeSequenceStore(stores).read()

    def test_rejects_same_sequence_with_conflicting_fingerprints(self):
        stores = self.stores()
        stores[0].value = checkpoint(3, "2026-12-18T20:00:03Z", "a" * 64)
        stores[1].value = checkpoint(3, "2026-12-18T20:00:03Z", "b" * 64)
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore(stores).read()

    def test_rejects_insufficient_read_quorum(self):
        stores = self.stores()
        stores[0].fail_read = True
        stores[1].fail_read = True
        with self.assertRaisesRegex(QuorumCheckpointError, "Fewer than two"):
            QuorumTrustedTimeSequenceStore(stores).read()

    def test_rejects_malformed_replica_checkpoint(self):
        stores = self.stores()
        stores[0].value = {"sequence": True, "utc_time": None, "fingerprint": "0" * 64}
        stores[1].fail_read = True
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore(stores).read()

    def test_malformed_successful_replica_response_is_not_treated_as_outage(self):
        stores = self.stores()
        stores[0].value = {
            "sequence": 99,
            "utc_time": None,
            "fingerprint": "0" * 64,
        }
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore(stores).read()

    def test_cas_commits_to_quorum_and_verifies_read_after_write(self):
        stores = self.stores()
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertIs(
            quorum.compare_and_set(0, 1, "2026-12-18T20:00:01Z", "1" * 64),
            True,
        )
        expected = checkpoint(1, "2026-12-18T20:00:01Z", "1" * 64)
        self.assertEqual(quorum.read(), expected)

    def test_cas_succeeds_with_one_unavailable_replica(self):
        stores = self.stores()
        stores[0].fail_read = True
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertIs(
            quorum.compare_and_set(0, 1, "2026-12-18T20:00:01Z", "1" * 64),
            True,
        )
        self.assertEqual(stores[1].value["sequence"], 1)
        self.assertEqual(stores[2].value["sequence"], 1)

    def test_cas_repairs_one_stale_replica_from_confirmed_quorum(self):
        stores = self.stores()
        latest = checkpoint(5, "2026-12-18T20:00:05Z", "5" * 64)
        stores[0].value = dict(latest)
        stores[1].value = dict(latest)
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertIs(
            quorum.compare_and_set(5, 6, "2026-12-18T20:00:06Z", "6" * 64),
            True,
        )
        self.assertEqual([s.value["sequence"] for s in stores], [6, 6, 6])

    def test_cas_rechecks_quorum_before_writing_after_a_concurrent_change(self):
        stores = self.stores()

        class AdvanceOnSecondRead(MemoryStore):
            def __init__(self, value):
                super().__init__(value)
                self.read_count = 0

            def read(self):
                self.read_count += 1
                if self.read_count == 2:
                    self.value = checkpoint(
                        1, "2026-12-18T20:00:01Z", "1" * 64,
                    )
                return super().read()

        stores[0] = AdvanceOnSecondRead(GENESIS)
        quorum = QuorumTrustedTimeSequenceStore(stores)
        with self.assertRaises(QuorumCheckpointError):
            quorum.compare_and_set(
                0, 2, "2026-12-18T20:00:02Z", "2" * 64,
            )
        self.assertEqual(stores[1].value["sequence"], 0)
        self.assertEqual(stores[2].value["sequence"], 0)

    def test_cas_returns_false_for_stale_expected_sequence(self):
        stores = self.stores()
        latest = checkpoint(2, "2026-12-18T20:00:02Z", "2" * 64)
        for store in stores:
            store.value = dict(latest)
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertIs(
            quorum.compare_and_set(1, 3, "2026-12-18T20:00:03Z", "3" * 64),
            False,
        )

    def test_cas_rejects_non_boolean_truthy_replica_results(self):
        stores = self.stores()
        stores[0].cas_result = 1
        stores[1].cas_result = 1
        with self.assertRaises(QuorumCheckpointError):
            QuorumTrustedTimeSequenceStore(stores).compare_and_set(
                0, 1, "2026-12-18T20:00:01Z", "1" * 64,
            )

    def test_one_committed_replica_is_not_enough_and_blocks_reads(self):
        stores = self.stores()
        stores[0].cas_result = True
        stores[1].cas_result = False
        stores[2].cas_result = False
        quorum = QuorumTrustedTimeSequenceStore(stores)
        with self.assertRaises(QuorumCheckpointError):
            quorum.compare_and_set(0, 1, "2026-12-18T20:00:01Z", "1" * 64)

    def test_lost_response_after_commit_can_still_be_confirmed_by_quorum(self):
        stores = self.stores()
        stores[0].raise_after_commit = True
        quorum = QuorumTrustedTimeSequenceStore(stores)
        self.assertIs(
            quorum.compare_and_set(0, 1, "2026-12-18T20:00:01Z", "1" * 64),
            True,
        )

    def test_cas_arguments_are_strict(self):
        quorum = QuorumTrustedTimeSequenceStore(self.stores())
        for args in (
            (True, 1, "2026-12-18T20:00:01Z", "1" * 64),
            (0, False, "2026-12-18T20:00:01Z", "1" * 64),
            (0, 1, "", "1" * 64),
            (0, 1, "2026-12-18T20:00:01Z", "not-a-hash"),
        ):
            with self.subTest(args=args), self.assertRaises(QuorumCheckpointError):
                quorum.compare_and_set(*args)


if __name__ == "__main__":
    unittest.main()
