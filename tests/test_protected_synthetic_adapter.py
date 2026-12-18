"""Regression tests for the protected synthetic adapter composition boundary."""
import unittest

from lab_authorization_trust import LabAuthorizationTrustVerifier
from synthetic_lab_adapter import LabAdapterError, SyntheticLabAdapter


class ProtectedSyntheticAdapterTests(unittest.TestCase):
    def test_rejects_arbitrary_callable_verifier(self):
        with self.assertRaisesRegex(LabAdapterError, "trusted-time composition root"):
            SyntheticLabAdapter({"asset": {"record": {}}}, lambda value: True, None)

    def test_rejects_directly_constructed_or_unsealed_verifier(self):
        verifier = object.__new__(LabAuthorizationTrustVerifier)
        with self.assertRaisesRegex(LabAdapterError, "trusted-time composition root"):
            SyntheticLabAdapter({"asset": {"record": {}}}, verifier, None)


if __name__ == "__main__":
    unittest.main()
