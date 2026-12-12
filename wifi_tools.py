"""Bounded, read-only host Wi-Fi and network observation tools.

All commands are fixed, shell-free, time-bounded and output-limited. Wi-Fi scan
reads NetworkManager's cached scan list (no forced rescan / probe transmission).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tool_runtime import ToolRegistry, ToolSpec

_MAX_OUTPUT = 256_000
_TIMEOUT = 8
_INTERFACE = re.compile(r"^[A-Za-z0-9_.:-]{1,15}$")


class WifiToolError(RuntimeError):
    """A bounded host observation could not be collected."""


def _run(argv: list[str], *, required: bool = True) -> str:
    executable = shutil.which(argv[0])
    if executable is None:
        if required:
            raise WifiToolError(f"Required host utility is unavailable: {argv[0]}")
        return ""
    try:
        result = subprocess.run(
            [executable, *argv[1:]], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=_TIMEOUT, check=False, shell=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                 "LC_ALL": "C", "LANG": "C"},
        )
    except subprocess.TimeoutExpired as error:
        raise WifiToolError(f"Host observation timed out: {argv[0]}") from error
    except OSError as error:
        raise WifiToolError(f"Host observation failed: {argv[0]}") from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:240]
        raise WifiToolError(f"{argv[0]} exited with {result.returncode}: {detail}")
    if len(result.stdout.encode("utf-8", errors="replace")) > _MAX_OUTPUT:
        raise WifiToolError(f"Host observation output exceeded {_MAX_OUTPUT} bytes.")
    return result.stdout


def _stamp(source: str, data: Any) -> dict[str, Any]:
    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "data": data,
    }


def _interfaces(_args: dict[str, Any]) -> dict[str, Any]:
    raw = _run(["iw", "dev"])
    items = []
    current = None
    for line in raw.splitlines():
        match = re.match(r"\s*Interface\s+(\S+)", line)
        if match:
            current = {"name": match.group(1)}
            items.append(current)
            continue
        if current is None:
            continue
        match = re.match(r"\s*addr\s+(\S+)", line)
        if match:
            current["mac"] = match.group(1)
        match = re.match(r"\s*type\s+(\S+)", line)
        if match:
            current["type"] = match.group(1)
    return _stamp("iw dev", {"interfaces": items, "count": len(items)})


def _current_link(args: dict[str, Any]) -> dict[str, Any]:
    interface = args.get("interface")
    if interface is not None and (not isinstance(interface, str) or not _INTERFACE.fullmatch(interface)):
        raise WifiToolError("Invalid wireless interface name.")
    if interface is None:
        discovered = _interfaces({})["data"]["interfaces"]
        if not discovered:
            return _stamp("iw dev", {"state": "no_wireless_interface", "interface": None})
        interface = discovered[0]["name"]
    raw = _run(["iw", "dev", interface, "link"])
    if "Not connected." in raw:
        data = {"state": "not_connected", "interface": interface}
    else:
        data = {"state": "connected", "interface": interface}
        for line in raw.splitlines():
            stripped = line.strip()
            if stripped.startswith("Connected to "):
                data["bssid"] = stripped.split()[2]
            elif stripped.startswith("SSID:"):
                data["ssid"] = stripped.partition(":")[2].strip()
            elif stripped.startswith("freq:"):
                data["frequency_mhz"] = stripped.partition(":")[2].strip()
            elif stripped.startswith("signal:"):
                data["signal_dbm"] = stripped.partition(":")[2].strip()
            elif stripped.startswith("tx bitrate:"):
                data["tx_bitrate"] = stripped.partition(":")[2].strip()
    return _stamp(f"iw dev {interface} link", data)


def _split_nmcli_row(line: str) -> list[str]:
    fields, current, escaped = [], [], False
    for char in line:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\\\":
            escaped = True
        elif char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    fields.append("".join(current))
    return fields


def _scan(_args: dict[str, Any]) -> dict[str, Any]:
    raw = _run([
        "nmcli", "--terse", "--escape", "yes", "--fields",
        "SSID,BSSID,CHAN,RATE,SIGNAL,SECURITY",
        "device", "wifi", "list", "--rescan", "no",
    ])
    networks = []
    for line in raw.splitlines()[:200]:
        fields = _split_nmcli_row(line)
        if len(fields) == 6:
            networks.append(dict(zip(
                ("ssid", "bssid", "channel", "rate", "signal", "security"), fields
            )))
    return _stamp("nmcli cached scan list (rescan=no)", {
        "networks": networks, "count": len(networks), "active_rescan": False,
    })


def _json_command(argv: list[str], source: str) -> dict[str, Any]:
    raw = _run(argv)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise WifiToolError(f"{source} did not return valid JSON.") from error
    if not isinstance(data, list):
        raise WifiToolError(f"{source} returned an unexpected data shape.")
    return _stamp(source, data)


def _addresses(_args: dict[str, Any]) -> dict[str, Any]:
    return _json_command(["ip", "-j", "address", "show"], "ip -j address show")


def _routes(_args: dict[str, Any]) -> dict[str, Any]:
    return _json_command(["ip", "-j", "route", "show"], "ip -j route show")


def _dns(_args: dict[str, Any]) -> dict[str, Any]:
    path = Path("/etc/resolv.conf")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as error:
        raise WifiToolError("Could not read /etc/resolv.conf.") from error
    nameservers, search, options = [], [], []
    for line in raw.splitlines():
        parts = line.split("#", 1)[0].split()
        if not parts:
            continue
        if parts[0] == "nameserver" and len(parts) >= 2:
            nameservers.append(parts[1])
        elif parts[0] in {"search", "domain"}:
            search.extend(parts[1:])
        elif parts[0] == "options":
            options.extend(parts[1:])
    return _stamp("read-only /etc/resolv.conf", {
        "path": str(path), "nameservers": nameservers,
        "search_domains": search, "options": options,
        "symlink": path.is_symlink(),
    })


def register_wifi_tools(registry: ToolRegistry, agent_id: str) -> None:
    """Register the six fixed host observations for exactly one agent identity."""
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("A designated Wi-Fi agent_id is required.")
    allowed = frozenset({agent_id})
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    registry.register(ToolSpec(
        name="wifi.interfaces", description="List local wireless interfaces using iw dev.",
        input_schema=empty, handler=_interfaces, allowed_agents=allowed, source="host-wifi-read-only",
    ))
    registry.register(ToolSpec(
        name="wifi.current_link", description="Read the current association and signal state of one wireless interface.",
        input_schema={"type": "object", "properties": {"interface": {"type": "string", "minLength": 1, "maxLength": 15}},
                      "additionalProperties": False},
        handler=_current_link, allowed_agents=allowed, source="host-wifi-read-only",
    ))
    registry.register(ToolSpec(
        name="wifi.scan", description="Read NetworkManager's cached nearby Wi-Fi scan list without forcing a rescan.",
        input_schema=empty, handler=_scan, allowed_agents=allowed, source="host-wifi-read-only",
    ))
    registry.register(ToolSpec(
        name="network.addresses", description="Read local IP addresses using ip -j address show.",
        input_schema=empty, handler=_addresses, allowed_agents=allowed, source="host-network-read-only",
    ))
    registry.register(ToolSpec(
        name="network.routes", description="Read local routing table using ip -j route show.",
        input_schema=empty, handler=_routes, allowed_agents=allowed, source="host-network-read-only",
    ))
    registry.register(ToolSpec(
        name="network.dns", description="Read resolver configuration from /etc/resolv.conf without resolving names.",
        input_schema=empty, handler=_dns, allowed_agents=allowed, source="host-network-read-only",
    ))


def collect_wifi_snapshot(interface: str | None = None) -> dict[str, Any]:
    """Independent direct host probe; does not consume model claims or ToolRuntime output."""
    observations = {}
    errors = {}
    probes = {
        "wireless_interfaces": lambda: _interfaces({}),
        "current_link": lambda: _current_link({"interface": interface}),
        "ip_addresses": lambda: _addresses({}),
        "routes": lambda: _routes({}),
        "dns_configuration": lambda: _dns({}),
    }
    for key, probe in probes.items():
        try:
            observations[key] = probe()
        except Exception as error:
            errors[key] = {"error_type": type(error).__name__, "message": str(error)[:240]}
    required = tuple(probes)
    verified = all(key in observations for key in required)
    return {
        "verified": verified,
        "verifier_id": "cyber-ia2-live-host-wifi-probe-v1",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "required_observations": list(required),
        "observations": observations,
        "errors": errors,
        "evidence": {
            "source": "independent-local-host-probe",
            "observation_keys": sorted(observations),
            "errors": errors,
        },
    }


__all__ = ["WifiToolError", "register_wifi_tools", "collect_wifi_snapshot"]
