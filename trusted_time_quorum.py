"""Two-of-three quorum wrapper for trusted-time sequence checkpoints.

This is a client-side safety layer. It assumes three independently operated,
linearizable checkpoint stores. It does not turn replicas backed by one shared
administrative/database failure domain into independent witnesses.
"""
from __future__ import annotations
import re
import threading
from datetime import datetime
from collections import Counter
from typing import Any, Mapping, Sequence

from trust_infrastructure_contracts import TrustedTimeSequenceStore
from trusted_time import TRUSTED_TIME_GENESIS_FINGERPRINT


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_QUORUM = 2
_REPLICA_COUNT = 3


class QuorumCheckpointError(RuntimeError):
    """A quorum checkpoint state is missing, divergent, or ambiguous."""


def _validate_checkpoint(value: Any) -> tuple[int, str | None, str]:
    if not isinstance(value, Mapping) or set(value) != {
        "sequence", "utc_time", "fingerprint",
    }:
        raise QuorumCheckpointError("Replica checkpoint is absent or malformed.")
    sequence = value["sequence"]
    utc_time = value["utc_time"]
    fingerprint = value["fingerprint"]
    if (
        isinstance(sequence, bool) or not isinstance(sequence, int)
        or sequence < 0
        or (utc_time is not None and not isinstance(utc_time, str))
        or not isinstance(fingerprint, str)
        or not _SHA256.fullmatch(fingerprint)
    ):
        raise QuorumCheckpointError("Replica checkpoint fields are invalid.")
    if sequence == 0:
        if utc_time is not None or fingerprint != TRUSTED_TIME_GENESIS_FINGERPRINT:
            raise QuorumCheckpointError("Replica genesis checkpoint is invalid.")
    else:
        if utc_time is None:
            raise QuorumCheckpointError("Non-genesis checkpoint must contain UTC time.")
        try:
            parsed = datetime.fromisoformat(utc_time.replace("Z", "+00:00"))
        except ValueError as error:
            raise QuorumCheckpointError("Replica checkpoint UTC value is malformed.") from error
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise QuorumCheckpointError("Replica checkpoint UTC value must include a timezone.")
    return sequence, utc_time, fingerprint


def _record(value: tuple[int, str | None, str]) -> dict[str, Any]:
    return {"sequence": value[0], "utc_time": value[1], "fingerprint": value[2]}


class QuorumTrustedTimeSequenceStore:
    """A 2-of-3 monotonic register over independent CAS stores.

    Reads require a quorum agreeing on the highest observed sequence. A
    minority higher value is never ignored: it causes a fail-closed error.
    Writes are attempted against all replicas and are accepted only after
    read-after-write confirms the exact new record on at least two replicas.

    A partial write that leaves one replica ahead of two others intentionally
    blocks subsequent reads. Recovery then requires audited out-of-band
    reconciliation; this wrapper will not guess which side is authoritative.
    """

    def __init__(self, replicas: Sequence[TrustedTimeSequenceStore]):
        if (
            isinstance(replicas, (str, bytes))
            or not isinstance(replicas, Sequence)
            or len(replicas) != _REPLICA_COUNT
        ):
            raise QuorumCheckpointError("Exactly three independent replicas are required.")
        if len({id(replica) for replica in replicas}) != _REPLICA_COUNT:
            raise QuorumCheckpointError("Each quorum replica must be a distinct instance.")
        for replica in replicas:
            if not callable(getattr(replica, "read", None)) or not callable(
                getattr(replica, "compare_and_set", None)
            ):
                raise QuorumCheckpointError("Every replica must implement read and compare_and_set.")
        self._replicas = tuple(replicas)
        self._lock = threading.RLock()

    def _read_all(self) -> list[tuple[int, str | None, str] | None]:
        states: list[tuple[int, str | None, str] | None] = []
        for replica in self._replicas:
            try:
                raw_checkpoint = replica.read()
            except Exception:
                # Transport/unavailability can consume one replica of the quorum.
                states.append(None)
                continue
            # A successful but malformed response is not an outage: it is a
            # trust-integrity failure and must never be silently discarded.
            states.append(_validate_checkpoint(raw_checkpoint))
        return states

    def _quorum_value(
        self, states: Sequence[tuple[int, str | None, str] | None],
    ) -> tuple[int, str | None, str]:
        available = [state for state in states if state is not None]
        if len(available) < _QUORUM:
            raise QuorumCheckpointError("Fewer than two checkpoint replicas are readable.")
        highest = max(state[0] for state in available)
        highest_values = [state for state in available if state[0] == highest]
        counts = Counter(highest_values)
        if len(counts) != 1 or next(iter(counts.values())) < _QUORUM:
            raise QuorumCheckpointError(
                "Highest checkpoint lacks a matching quorum; possible partial write or rollback."
            )
        selected = highest_values[0]
        # A higher value must never be discarded in favor of a lower majority.
        if len(highest_values) < _QUORUM:
            raise QuorumCheckpointError("Highest checkpoint is not confirmed by a quorum.")
        return selected

    def read(self) -> Mapping[str, Any]:
        with self._lock:
            return _record(self._quorum_value(self._read_all()))

    def compare_and_set(
        self,
        expected_sequence: int,
        new_sequence: int,
        utc_time: str,
        fingerprint: str,
    ) -> bool:
        if (
            isinstance(expected_sequence, bool) or not isinstance(expected_sequence, int)
            or expected_sequence < 0
            or isinstance(new_sequence, bool) or not isinstance(new_sequence, int)
            or new_sequence <= expected_sequence
            or not isinstance(utc_time, str) or not utc_time
            or not isinstance(fingerprint, str) or not _SHA256.fullmatch(fingerprint)
        ):
            raise QuorumCheckpointError("Quorum CAS arguments are malformed.")
        try:
            parsed_utc = datetime.fromisoformat(utc_time.replace("Z", "+00:00"))
        except ValueError as error:
            raise QuorumCheckpointError("Quorum CAS UTC value is malformed.") from error
        if parsed_utc.tzinfo is None or parsed_utc.utcoffset() is None:
            raise QuorumCheckpointError("Quorum CAS UTC value must include a timezone.")
        target = (new_sequence, utc_time, fingerprint)
        with self._lock:
            current = self._quorum_value(self._read_all())
            if current[0] != expected_sequence:
                return False

            before = self._read_all()
            # Revalidate immediately before writes. A replica may have advanced
            # after the first quorum read; never write over a newly divergent view.
            if self._quorum_value(before) != current:
                return False
            for replica, state in zip(self._replicas, before):
                if state is None or state[0] > expected_sequence:
                    continue
                if state[0] == expected_sequence and state != current:
                    continue
                try:
                    accepted = replica.compare_and_set(
                        state[0], new_sequence, utc_time, fingerprint,
                    )
                except Exception:
                    # A lost response is ambiguous. Only quorum read-after-write
                    # can establish whether the operation committed.
                    continue
                if type(accepted) is not bool:
                    raise QuorumCheckpointError("Replica CAS result must be a literal boolean.")
                if not accepted:
                    continue

            after = self._read_all()
            try:
                committed = self._quorum_value(after)
            except QuorumCheckpointError:
                raise
            if committed == target:
                return True
            if committed[0] > new_sequence:
                return False
            if committed[0] == expected_sequence:
                return False
            raise QuorumCheckpointError(
                "Quorum CAS outcome is ambiguous; audited reconciliation is required."
            )


__all__ = ["QuorumCheckpointError", "QuorumTrustedTimeSequenceStore"]
