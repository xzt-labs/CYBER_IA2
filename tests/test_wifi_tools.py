import unittest
from unittest.mock import patch

import wifi_tools
from tool_runtime import ToolPermissionError, ToolRegistry, ToolRuntime


class WifiToolTests(unittest.TestCase):
    def test_registers_exact_allowlist_for_one_agent(self):
        registry = ToolRegistry()
        wifi_tools.register_wifi_tools(registry, "wifi-reader")
        runtime = ToolRuntime(registry)
        names = {item["name"] for item in registry.discover("wifi-reader")}
        self.assertEqual(names, {
            "wifi.scan", "wifi.interfaces", "wifi.current_link",
            "network.addresses", "network.routes", "network.dns",
        })
        self.assertEqual(registry.discover("wifi-planner"), [])
        with self.assertRaises(ToolPermissionError):
            runtime.invoke("wifi-planner", "wifi.interfaces", {})

    def test_scan_reads_cache_and_never_forces_rescan(self):
        registry = ToolRegistry()
        wifi_tools.register_wifi_tools(registry, "wifi-reader")
        with patch.object(wifi_tools, "_run", return_value="Home:AA\\\\:BB\\\\:CC\\\\:DD\\\\:EE\\\\:FF:6:130 Mbit/s:78:WPA2\n") as run:
            result = ToolRuntime(registry).invoke("wifi-reader", "wifi.scan", {})
        self.assertFalse(result["data"]["active_rescan"])
        self.assertEqual(result["data"]["count"], 1)
        self.assertIn("--rescan", run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-1], "no")

    def test_current_link_rejects_shell_metacharacters(self):
        with self.assertRaises(wifi_tools.WifiToolError):
            wifi_tools._current_link({"interface": "wlan0;reboot"})

    def test_current_link_parses_disconnected_state(self):
        with patch.object(wifi_tools, "_run", return_value="Not connected.\n"):
            result = wifi_tools._current_link({"interface": "wlan0"})
        self.assertEqual(result["data"]["state"], "not_connected")

    def test_network_tools_parse_json_and_dns_without_network_queries(self):
        with patch.object(wifi_tools, "_run", return_value='[{"ifname":"wlan0","addr_info":[]}]'):
            addresses = wifi_tools._addresses({})
        self.assertEqual(addresses["data"][0]["ifname"], "wlan0")
        with patch.object(wifi_tools, "_run", return_value='[{"dst":"default","gateway":"192.0.2.1"}]'):
            routes = wifi_tools._routes({})
        self.assertEqual(routes["data"][0]["dst"], "default")
        with patch.object(wifi_tools.Path, "read_text", return_value=(
            "nameserver 192.0.2.53\nsearch example.test\noptions timeout:1\n"
        )):
            dns = wifi_tools._dns({})
        self.assertEqual(dns["data"]["nameservers"], ["192.0.2.53"])
        self.assertEqual(dns["data"]["search_domains"], ["example.test"])

    def test_independent_snapshot_requires_every_live_observation(self):
        successful = {
            "wireless_interfaces": {"source": "iw dev", "data": {"interfaces": []}},
            "current_link": {"source": "iw link", "data": {"state": "not_connected"}},
            "ip_addresses": {"source": "ip address", "data": []},
            "routes": {"source": "ip route", "data": []},
            "dns_configuration": {"source": "resolv.conf", "data": {"nameservers": []}},
        }
        with patch.object(wifi_tools, "_interfaces", return_value=successful["wireless_interfaces"]), \
             patch.object(wifi_tools, "_current_link", return_value=successful["current_link"]), \
             patch.object(wifi_tools, "_addresses", return_value=successful["ip_addresses"]), \
             patch.object(wifi_tools, "_routes", return_value=successful["routes"]), \
             patch.object(wifi_tools, "_dns", return_value=successful["dns_configuration"]):
            snapshot = wifi_tools.collect_wifi_snapshot()
        self.assertTrue(snapshot["verified"])
        self.assertEqual(snapshot["verifier_id"], "cyber-ia2-live-host-wifi-probe-v1")

        with patch.object(wifi_tools, "_interfaces", side_effect=wifi_tools.WifiToolError("missing iw")):
            failed = wifi_tools.collect_wifi_snapshot()
        self.assertFalse(failed["verified"])
        self.assertIn("wireless_interfaces", failed["errors"])


if __name__ == "__main__":
    unittest.main()
