import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lab_authorization_anchor import LedgerAnchorError, SignedFileLedgerAnchor


class SignedFileLedgerAnchorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "separate" / "authorization.anchor"
        self.key = Ed25519PrivateKey.generate()
        self.anchor = SignedFileLedgerAnchor(self.path, self.key, self.key.public_key())

    def tearDown(self):
        self.tmp.cleanup()

    def test_signed_checkpoints_are_monotonic_and_verify(self):
        self.assertTrue(self.anchor.verify_matches(0, "0" * 64)["valid"])
        first = self.anchor.append(1, "a" * 64)
        self.assertEqual(self.anchor.verify_matches(1, "a" * 64)["anchor_hash"], first["anchor_hash"])
        self.anchor.append(2, "b" * 64)
        self.assertTrue(self.anchor.verify_matches(2, "b" * 64)["valid"])
        with self.assertRaises(LedgerAnchorError):
            self.anchor.verify_matches(1, "a" * 64)

    def test_rejects_non_monotonic_append(self):
        self.anchor.append(4, "b" * 64)
        with self.assertRaises(LedgerAnchorError):
            self.anchor.append(4, "c" * 64)
        with self.assertRaises(LedgerAnchorError):
            self.anchor.append(3, "d" * 64)

    def test_rejects_signature_tampering(self):
        self.anchor.append(1, "a" * 64)
        data = self.path.read_bytes()
        self.path.write_bytes(data.replace(b'"signature":"', b'"signature":"A', 1))
        self.path.chmod(0o600)
        with self.assertRaises(LedgerAnchorError):
            self.anchor.verify_matches(1, "a" * 64)

    def test_rejects_wrong_trusted_public_key(self):
        with self.assertRaises(LedgerAnchorError):
            SignedFileLedgerAnchor(
                self.path, self.key, Ed25519PrivateKey.generate().public_key(),
            )

    def test_nonempty_ledger_requires_an_existing_anchor(self):
        with self.assertRaises(LedgerAnchorError):
            self.anchor.verify_matches(1, "a" * 64)


if __name__ == "__main__":
    unittest.main()
