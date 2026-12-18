"""Provider-neutral contracts for external trust infrastructure.

These protocols describe required semantics only. They deliberately contain no
cloud, HSM, database, identity-provider, NTP, or attestation-vendor integration.
"""
from __future__ import annotations

from typing import Any, Mapping, Protocol


class ExternalMonotonicCheckpointStore(Protocol):
    """Durable external checkpoint used by signed operator registries.

    read() must be authenticated, linearizable, and return the latest committed
    value across processes/hosts/restarts. compare_and_set() must be atomic and
    durable. Implementations must use an isolated namespace per trust domain.
    Genesis is provisioned out of band; read() returning None is never bootstrap.
    """

    def read(self) -> Mapping[str, Any] | None: ...

    def compare_and_set(
        self, expected_revision: int, new_revision: int, fingerprint: str,
    ) -> bool: ...


class TrustedTimeSequenceStore(Protocol):
    """Separate durable anti-rollback ledger for a trusted time authority.

    Genesis must be provisioned out of band with sequence=0, utc_time=None and
    TRUSTED_TIME_GENESIS_FINGERPRINT. Reads are authenticated/linearizable;
    compare_and_set is atomic/durable across process and host restarts.
    """

    def read(self) -> Mapping[str, Any] | None: ...

    def compare_and_set(
        self,
        expected_sequence: int,
        new_sequence: int,
        utc_time: str,
        fingerprint: str,
    ) -> bool: ...


class TrustedTimeSampleProvider(Protocol):
    """Return a signed sample bound to the caller's fresh challenge."""

    def __call__(self, challenge: str) -> Mapping[str, Any]: ...
