import unittest
from unittest.mock import patch

from tools.environment_inventory import collect_inventory, _version


class EnvironmentInventoryTests(unittest.TestCase):
    @patch("tools.environment_inventory.shutil.which")
    @patch("tools.environment_inventory._version")
    def test_reports_available_and_missing_tools(self, version, which):
        which.side_effect = lambda name: "/usr/bin/" + name if name == "ip" else None
        version.return_value = "ip utility, iproute2"
        report = collect_inventory(".")
        network = {item["name"]: item for item in report["tools"]["network_diagnostics"]}
        self.assertTrue(network["ip"]["available"])
        self.assertEqual(network["ip"]["version"], "ip utility, iproute2")
        self.assertFalse(network["iw"]["available"])
        self.assertIsNone(network["iw"]["version"])

    @patch("tools.environment_inventory.subprocess.run")
    def test_version_uses_executable_specific_argument(self, run):
        run.return_value.stdout = "ip utility, iproute2-6.7.0"
        run.return_value.returncode = 0
        self.assertEqual(_version("/usr/sbin/ip"), "ip utility, iproute2-6.7.0")
        self.assertEqual(run.call_args.args[0], ["/usr/sbin/ip", "-V"])

    @patch("tools.environment_inventory.subprocess.run")
    def test_unknown_version_syntax_is_not_guessed(self, run):
        self.assertIsNone(_version("/usr/bin/nslookup"))
        run.assert_not_called()

    @patch("tools.environment_inventory.subprocess.run")
    def test_failed_version_command_is_not_reported_as_version(self, run):
        run.return_value.stdout = "Invalid option: --version"
        run.return_value.returncode = 1
        self.assertIsNone(_version("/usr/bin/dig"))

    def test_inventory_declares_read_only_scope(self):
        report = collect_inventory(".")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["scope"], "local_host_read_only")
        self.assertTrue(report["limitations"])
        self.assertIn("python_modules", report)
        self.assertIn("resources", report)


if __name__ == "__main__":
    unittest.main()
