import unittest
from unittest.mock import patch

from tools.environment_inventory import collect_inventory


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

    def test_inventory_declares_read_only_scope(self):
        report = collect_inventory(".")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["scope"], "local_host_read_only")
        self.assertTrue(report["limitations"])
        self.assertIn("python_modules", report)
        self.assertIn("resources", report)


if __name__ == "__main__":
    unittest.main()
