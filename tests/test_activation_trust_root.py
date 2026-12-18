import os
import tempfile
import unittest
from pathlib import Path

from activation_trust_root import ActivationTrustRootError, load_activation_public_key


class ActivationTrustRootTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.home())
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / "activation-ed25519.pub"
        self.key = bytes(range(32))
        self.path.write_bytes(self.key)
        self.path.chmod(0o400)
        self.owner = os.getuid()

    def test_loads_exact_raw_key_from_protected_file(self):
        self.assertEqual(
            load_activation_public_key(self.path, expected_owner_uid=self.owner),
            self.key,
        )

    def test_rejects_relative_path(self):
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key("activation-ed25519.pub", expected_owner_uid=self.owner)

    def test_rejects_parent_traversal(self):
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(
                self.directory / ".." / self.path.name,
                expected_owner_uid=self.owner,
            )

    def test_rejects_symlinked_file(self):
        target = self.directory / "target.pub"
        target.write_bytes(self.key)
        target.chmod(0o400)
        self.path.unlink()
        self.path.symlink_to(target)
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(self.path, expected_owner_uid=self.owner)

    def test_rejects_symlinked_parent_directory(self):
        real = self.directory / "real"
        real.mkdir()
        key_path = real / "activation-ed25519.pub"
        key_path.write_bytes(self.key)
        key_path.chmod(0o400)
        link = self.directory / "linked"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(link / key_path.name, expected_owner_uid=self.owner)

    def test_rejects_group_or_world_writable_file(self):
        self.path.chmod(0o406)
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(self.path, expected_owner_uid=self.owner)

    def test_rejects_wrong_owner_expectation(self):
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(self.path, expected_owner_uid=self.owner + 1)

    def test_rejects_wrong_file_size(self):
        self.path.chmod(0o600)
        self.path.write_bytes(self.key + b"x")
        self.path.chmod(0o400)
        with self.assertRaises(ActivationTrustRootError):
            load_activation_public_key(self.path, expected_owner_uid=self.owner)

    def test_rejects_group_or_world_writable_parent(self):
        self.directory.chmod(0o777)
        try:
            with self.assertRaises(ActivationTrustRootError):
                load_activation_public_key(self.path, expected_owner_uid=self.owner)
        finally:
            self.directory.chmod(0o700)

    def test_rejects_non_integer_or_boolean_owner(self):
        for value in (True, "0", -1):
            with self.subTest(value=value):
                with self.assertRaises(ActivationTrustRootError):
                    load_activation_public_key(self.path, expected_owner_uid=value)


if __name__ == "__main__":
    unittest.main()
