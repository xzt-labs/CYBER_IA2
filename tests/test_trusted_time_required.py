"""All authorization trust constructors reject arbitrary or host-local clocks."""
import unittest

from attestor_trust import AuthenticatedAttestorTrustProvider, AttestorTrustError
from issuer_keyring_trust import AuthenticatedIssuerKeyringProvider, IssuerKeyringTrustError
from lab_authorization_trust import LabAuthorizationTrustError, LabAuthorizationTrustVerifier
from operator_registry_trust import AuthenticatedOperatorRegistryProvider, OperatorRegistryTrustError
from trusted_time import TrustedTimeClock, TrustedTimeError


class Checkpoint:
    def read(self):
        return None

    def compare_and_set(self, *args):
        return False


class TrustedTimeRequiredTests(unittest.TestCase):
    def setUp(self):
        self.checkpoint = Checkpoint()
        self.root_key = bytes(32)

    def test_clock_rejects_duck_typed_host_clock(self):
        class HostClock:
            def now(self):
                return None

        with self.assertRaisesRegex(TrustedTimeError, "actual TrustedTimeVerifier"):
            TrustedTimeClock(HostClock())

    def test_issuer_keyring_rejects_arbitrary_clock_callable(self):
        with self.assertRaisesRegex(IssuerKeyringTrustError, "TrustedTimeClock"):
            AuthenticatedIssuerKeyringProvider(
                lambda: {}, trusted_key_id="root-01",
                trusted_public_key=self.root_key,
                checkpoint_store=self.checkpoint,
                clock=lambda: None,
            )

    def test_operator_registry_rejects_arbitrary_clock_callable(self):
        with self.assertRaisesRegex(OperatorRegistryTrustError, "TrustedTimeClock"):
            AuthenticatedOperatorRegistryProvider(
                lambda: {}, trusted_key_id="root-01",
                trusted_public_key=self.root_key,
                checkpoint_store=self.checkpoint,
                clock=lambda: None,
            )

    def test_attestor_trust_rejects_arbitrary_clock_callable(self):
        with self.assertRaisesRegex(AttestorTrustError, "TrustedTimeClock"):
            AuthenticatedAttestorTrustProvider(
                lambda: {}, trusted_key_id="root-01",
                trusted_public_key=self.root_key,
                checkpoint_store=self.checkpoint,
                clock=lambda: None,
            )

    def test_lab_authorization_rejects_arbitrary_clock_callable(self):
        with self.assertRaisesRegex(LabAuthorizationTrustError, "TrustedTimeClock"):
            LabAuthorizationTrustVerifier(
                lambda _: True, lambda: {}, lambda *_: {}, lambda: {},
                clock=lambda: None,
            )


if __name__ == "__main__":
    unittest.main()
