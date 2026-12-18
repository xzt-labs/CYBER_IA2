"""Small deterministic trusted-clock fixtures for security unit tests."""
from __future__ import annotations

from typing import Callable
from trusted_time import TrustedTimeClock, TrustedTimeVerifier


class _TestTimeVerifier(TrustedTimeVerifier):
    def __init__(self, source: Callable):
        self._source = source

    def now(self):
        return self._source()


def trusted_clock(source: Callable):
    """Wrap a deterministic test time source in the production clock type."""
    return TrustedTimeClock(_TestTimeVerifier(source))
