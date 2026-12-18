"""Adversarial tests for the shared 2-of-3 revision checkpoint adapter."""
from __future__ import annotations

import threading
import unittest

from quorum_checkpoint import (
    QuorumMonotonicCheckpointError,
    QuorumMonotonicCheckpointStore,
)


FP0 = "0" * 64
FP1 = "1" * 64


class MemoryCheckpoint:
    def __init__(self, revision=1, fingerprint=FP0):
        self.value = {"revision": revision, "fingerprint": fingerprint}
        self.fail_read = False
        self.cas_result = True
        self.lock = threading.Lock()

    def read(self):
        if self.fail_read:
            raise OSError("offline")
        with self.lock:
            return dict(self.value)

    def compare_and_set(self, expected, new, fingerprint):
        with self.lock:
            if self.cas_result is not True or self.value["revision"] != expected:
                return self.cas_result if self.cas_result is not True else False
            self.value = {"revision": new, "fingerprint": fingerprint}
            return True


class QuorumMonotonicCheckpointStoreTests(unittest.TestCase):
    def stores(self):
        return [MemoryCheckpoint(), MemoryCheckpoint(), MemoryCheckpoint()]

    def test_requires_three_distinct_stores(self):
        one = MemoryCheckpoint()
        with self.assertRaises(QuorumMonotonicCheckpointError):
            QuorumMonotonicCheckpointStore([one, one, one])

    def test_reads_quorum_and_tolerates_one_unavailable_replica(self):
        stores = self.stores()
        stores[2].fail_read = True
        self.assertEqual(
            QuorumMonotonicCheckpointStore(stores).read(),
            {"revision": 1, "fingerprint": FP0},
        )

    def test_detects_minority_higher_revision_instead_of_rolling_back(self):
        stores = self.stores()
        stores[0].value = {"revision": 2, "fingerprint": FP1}
        with self.assertRaisesRegex(QuorumMonotonicCheckpointError, "lacks a matching quorum"):
            QuorumMonotonicCheckpointStore(stores).read()

    def test_rejects_same_revision_conflicting_fingerprints(self):
        stores = self.stores()
        stores[1].value = {"revision": 1, "fingerprint": FP1}
        with self.assertRaises(QuorumMonotonicCheckpointError):
            QuorumMonotonicCheckpointStore(stores).read()

    def test_rejects_malformed_successful_replica(self):
        stores = self.stores()
        stores[0].value = {"revision": True, "fingerprint": FP0}
        with self.assertRaises(QuorumMonotonicCheckpointError):
            QuorumMonotonicCheckpointStore(stores).read()

    def test_cas_advances_all_replicas_and_confirms_read_after_write(self):
        stores = self.stores()
        quorum = QuorumMonotonicCheckpointStore(stores)
        self.assertIs(quorum.compare_and_set(1, 2, FP1), True)
        self.assertEqual(quorum.read(), {"revision": 2, "fingerprint": FP1})

    def test_cas_repairs_one_stale_replica_from_quorum_confirmed_state(self):
        stores = self.stores()
        stores[0].value = {"revision": 2, "fingerprint": FP1}
        stores[1].value = {"revision": 2, "fingerprint": FP1}
        quorum = QuorumMonotonicCheckpointStore(stores)
        self.assertIs(quorum.compare_and_set(2, 3, "2" * 64), True)
        self.assertEqual([s.value["revision"] for s in stores], [3, 3, 3])

    def test_one_committed_replica_cannot_be_accepted_as_quorum(self):
        stores = self.stores()
        stores[0].cas_result = True
        stores[1].cas_result = False
        stores[2].cas_result = False
        with self.assertRaises(QuorumMonotonicCheckpointError):
            QuorumMonotonicCheckpointStore(stores).compare_and_set(1, 2, FP1)

    def test_rejects_truthy_non_boolean_cas_results(self):
        stores = self.stores()
        stores[0].cas_result = 1
        stores[1].cas_result = 1
        with self.assertRaises(QuorumMonotonicCheckpointError):
            QuorumMonotonicCheckpointStore(stores).compare_and_set(1, 2, FP1)

    def test_cas_arguments_are_strict(self):
        quorum = QuorumMonotonicCheckpointStore(self.stores())
        for args in ((True, 2, FP1), (1, False, FP1), (1, 2, "bad")):
            with self.subTest(args=args), self.assertRaises(QuorumMonotonicCheckpointError):
                quorum.compare_and_set(*args)


if __name__ == "__main__":
    unittest.main()
