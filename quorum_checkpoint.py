"""Quorum-backed revision/fingerprint checkpoints for authorization trust domains.

Each trust domain (issuer keys, operators, attestors) must receive its own
namespace/configuration backed by three independently administered stores.
This client-side quorum assumes each backend CAS is durable and linearizable.
"""
from __future__ import annotations

import re
import threading
from collections import Counter
from typing import Any, Mapping, Sequence

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REPLICA_COUNT = 3
_QUORUM = 2


class QuorumMonotonicCheckpointError(RuntimeError):
    """A revision checkpoint is missing, divergent, malformed, or ambiguous."""


def _validate(value: Any) -> tuple[int, str]:
    if not isinstance(value, Mapping) or set(value) != {"revision", "fingerprint"}:
        raise QuorumMonotonicCheckpointError("Replica checkpoint is absent or malformed.")
    revision, fingerprint = value["revision"], value["fingerprint"]
    if (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1
            or not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint)):
        raise QuorumMonotonicCheckpointError("Replica checkpoint fields are invalid.")
    return revision, fingerprint


class QuorumMonotonicCheckpointStore:
    """2-of-3 monotonic revision register implementing ExternalMonotonicCheckpointStore."""

    def __init__(self, replicas: Sequence[Any]):
        if (isinstance(replicas, (str, bytes)) or not isinstance(replicas, Sequence)
                or len(replicas) != _REPLICA_COUNT):
            raise QuorumMonotonicCheckpointError("Exactly three checkpoint replicas are required.")
        if len({id(replica) for replica in replicas}) != _REPLICA_COUNT:
            raise QuorumMonotonicCheckpointError("Checkpoint replicas must be distinct instances.")
        for replica in replicas:
            if not callable(getattr(replica, "read", None)) or not callable(
                getattr(replica, "compare_and_set", None)
            ):
                raise QuorumMonotonicCheckpointError("Every replica must implement read and compare_and_set.")
        self._replicas = tuple(replicas)
        self._lock = threading.RLock()

    @property
    def replicas(self) -> tuple[Any, ...]:
        """Read-only replica instances for composition-level separation checks."""
        return self._replicas

    def _read_all(self):
        states = []
        for replica in self._replicas:
            try:
                raw = replica.read()
            except Exception:
                states.append(None)
                continue
            # A malformed successful response is an integrity failure, not an outage.
            states.append(_validate(raw))
        return states

    @staticmethod
    def _select(states):
        available = [state for state in states if state is not None]
        if len(available) < _QUORUM:
            raise QuorumMonotonicCheckpointError("Fewer than two checkpoint replicas are readable.")
        highest = max(state[0] for state in available)
        highest_states = [state for state in available if state[0] == highest]
        counts = Counter(highest_states)
        if len(counts) != 1 or next(iter(counts.values())) < _QUORUM:
            raise QuorumMonotonicCheckpointError(
                "Highest checkpoint lacks a matching quorum; rollback or partial write suspected."
            )
        return highest_states[0]

    def read(self) -> Mapping[str, Any]:
        with self._lock:
            revision, fingerprint = self._select(self._read_all())
            return {"revision": revision, "fingerprint": fingerprint}

    def compare_and_set(self, expected_revision: int, new_revision: int, fingerprint: str) -> bool:
        if (isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                or expected_revision < 1 or isinstance(new_revision, bool)
                or not isinstance(new_revision, int) or new_revision <= expected_revision
                or not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint)):
            raise QuorumMonotonicCheckpointError("Checkpoint CAS arguments are malformed.")
        target = (new_revision, fingerprint)
        with self._lock:
            current = self._select(self._read_all())
            if current[0] != expected_revision:
                return False
            before = self._read_all()
            if self._select(before) != current:
                return False
            for replica, state in zip(self._replicas, before):
                if state is None or state[0] > expected_revision:
                    continue
                if state[0] == expected_revision and state != current:
                    continue
                try:
                    accepted = replica.compare_and_set(state[0], new_revision, fingerprint)
                except Exception:
                    # An ambiguous response is resolved only by quorum read-after-write.
                    continue
                if type(accepted) is not bool:
                    raise QuorumMonotonicCheckpointError(
                        "Replica CAS result must be a literal boolean."
                    )
                if not accepted:
                    continue
            committed = self._select(self._read_all())
            if committed == target:
                return True
            if committed[0] == expected_revision or committed[0] > new_revision:
                return False
            raise QuorumMonotonicCheckpointError(
                "Checkpoint CAS outcome is ambiguous; audited reconciliation is required."
            )


__all__ = [
    "QuorumMonotonicCheckpointError",
    "QuorumMonotonicCheckpointStore",
]
