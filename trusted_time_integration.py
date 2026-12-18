"""Explicit composition of trusted time across the authorization trust chain.

Every call to TrustedTimeClock obtains a new signed sample. This module
provides a composition gate that rejects providers constructed with different
or host-local clocks before an authorization verifier can be assembled.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Mapping

from attestor_trust import AuthenticatedAttestorTrustProvider
from issuer_keyring_trust import AuthenticatedIssuerKeyringProvider
from lab_authorization_crypto import LiveEd25519KeyringVerifier
from lab_authorization_trust import LabAuthorizationTrustVerifier
from operator_registry_trust import AuthenticatedOperatorRegistryProvider
from trusted_time import TrustedTimeClock
from quorum_checkpoint import QuorumMonotonicCheckpointStore
from synthetic_lab_adapter import _TRUSTED_COMPOSITION_SEAL


class TrustedTimeIntegrationError(RuntimeError):
    """The authorization chain is not consistently bound to trusted time."""


def build_trusted_time_lab_authorization_verifier(
    *,
    clock: TrustedTimeClock,
    issuer_keyring_provider: Any,
    live_issuer_keyring_verifier: Any,
    signature_envelope: Any,
    operator_registry_provider: Any,
    environment_attestation_provider: Callable[[str, str, str], Mapping[str, Any]],
    attestor_trust_provider: Any,
    monotonic: Callable[[], float] = time.monotonic,
    max_provider_elapsed_seconds: float = 20.0,
) -> LabAuthorizationTrustVerifier:
    """Build the full verifier only when every temporal trust provider shares clock.

    The issuer, operator-registry, and attestor providers must already have
    been constructed with this exact TrustedTimeClock instance. The live issuer
    verifier must wrap that issuer provider. The returned authorization
    verifier uses the same clock for its initial and final validity checks.
    """
    if not isinstance(clock, TrustedTimeClock):
        raise TrustedTimeIntegrationError("The shared TrustedTimeClock is required.")

    # Attribute-compatible callables are not trust providers. Require the
    # repository's authenticated implementations so a fake object cannot pass
    # composition checks with decorative clock/checkpoint attributes.
    required_types = (
        ("issuer keyring", issuer_keyring_provider, AuthenticatedIssuerKeyringProvider),
        ("live issuer verifier", live_issuer_keyring_verifier, LiveEd25519KeyringVerifier),
        ("operator registry", operator_registry_provider, AuthenticatedOperatorRegistryProvider),
        ("attestor trust", attestor_trust_provider, AuthenticatedAttestorTrustProvider),
    )
    for label, value, expected_type in required_types:
        if type(value) is not expected_type:
            raise TrustedTimeIntegrationError(
                f"{label} must use the exact authenticated implementation {expected_type.__name__}."
            )

    expected = (
        ("issuer keyring", issuer_keyring_provider, "clock"),
        ("operator registry", operator_registry_provider, "_clock"),
        ("attestor trust", attestor_trust_provider, "_clock"),
    )
    for label, provider, attribute in expected:
        if getattr(provider, attribute, None) is not clock:
            raise TrustedTimeIntegrationError(
                f"{label} provider is not bound to the shared TrustedTimeClock."
            )

    if getattr(live_issuer_keyring_verifier, "trust_provider", None) is not issuer_keyring_provider:
        raise TrustedTimeIntegrationError(
            "Live issuer verifier is not backed by the trusted-time issuer keyring provider."
        )

    # All three authorization trust domains must use the same quorum safety
    # contract, but each must have a separately provisioned namespace/checkpoint.
    checkpoint_specs = (
        ("issuer keyring", issuer_keyring_provider, "cp"),
        ("operator registry", operator_registry_provider, "_checkpoint"),
        ("attestor trust", attestor_trust_provider, "_checkpoint"),
    )
    checkpoint_stores = []
    for label, provider, attribute in checkpoint_specs:
        store = getattr(provider, attribute, None)
        if not isinstance(store, QuorumMonotonicCheckpointStore):
            raise TrustedTimeIntegrationError(
                f"{label} checkpoint must use QuorumMonotonicCheckpointStore."
            )
        checkpoint_stores.append(store)
    if len({id(store) for store in checkpoint_stores}) != len(checkpoint_stores):
        raise TrustedTimeIntegrationError(
            "Issuer, operator and attestor checkpoints must use separate quorum instances."
        )
    replica_instances = [
        replica for store in checkpoint_stores for replica in store.replicas
    ]
    if len({id(replica) for replica in replica_instances}) != 9:
        raise TrustedTimeIntegrationError(
            "Each authorization trust domain must use three distinct checkpoint replica instances."
        )
    verifier_for = getattr(live_issuer_keyring_verifier, "verifier_for", None)
    if not callable(verifier_for):
        raise TrustedTimeIntegrationError("A live issuer-keyring verifier is required.")
    if not callable(environment_attestation_provider):
        raise TrustedTimeIntegrationError("An environment attestation provider is required.")

    try:
        signature_verifier = verifier_for(signature_envelope)
        verifier = LabAuthorizationTrustVerifier(
            signature_verifier,
            operator_registry_provider,
            environment_attestation_provider,
            attestor_trust_provider,
            clock=clock,
            monotonic=monotonic,
            max_provider_elapsed_seconds=max_provider_elapsed_seconds,
        )
        # Only this composition root may mark a verifier suitable for the
        # protected synthetic adapter. Direct construction remains untrusted.
        verifier._trusted_composition_seal = _TRUSTED_COMPOSITION_SEAL
        return verifier
    except TrustedTimeIntegrationError:
        raise
    except Exception as error:
        raise TrustedTimeIntegrationError(
            "Could not assemble the trusted-time authorization chain."
        ) from error


__all__ = [
    "TrustedTimeClock",
    "TrustedTimeIntegrationError",
    "build_trusted_time_lab_authorization_verifier",
]
