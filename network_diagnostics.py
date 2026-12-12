"""Bounded, read-only network diagnostics for designated CYBER_IA2 agents.

The default tool reads local network state only. External connectivity probes
are opt-in and require the runtime's approval gate.
"""
from __future__ import annotations

import ipaddress
import os
import re
import subprocess
from typing import Callable, Iterable

from tool_runtime import ToolRegistry, ToolSpec

MAX_OUTPUT_CHARS = 16_000
DEFAULT_TIMEOUT = 8
GATEWAY_PATTERN = re.compile(r"(?m)^default\s+via\s+(\S+)(?:\s|$)")

SNAPSHOT_COMMANDS = {
    "interfaces": ["ip", "-brief", "link"],
    "addresses": ["ip", "-brief", "address"],
    "routes_ipv4": ["ip", "route", "show"],
    "routes_ipv6": ["ip", "-6", "route", "show"],
    "wireless": ["iw", "dev"],
    "dns": ["resolvectl", "status"],
    "active_connections": [
        "nmcli", "-t", "-f", "NAME,TYPE,DEVICE,STATE", "connection", "show", "--active"
    ],
}


def _run_command(runner: Callable, argv: list[str], *, timeout: int) -> dict:
    """Run one fixed argv without a shell and return bounded, explicit evidence."""
    try:
        result = runner(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, timeout=timeout, check=False,
            shell=False,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                 "LC_ALL": "C", "SYSTEMD_COLORS": "0"},
        )
    except FileNotFoundError:
        return {"status": "unavailable", "error": "executable_not_found"}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "error": "command_timeout"}
    except OSError as error:
        return {"status": "error", "error": type(error).__name__}

    stdout = (result.stdout or "")[:MAX_OUTPUT_CHARS]
    stderr = (result.stderr or "")[:MAX_OUTPUT_CHARS]
    return {
        "status": "ok" if result.returncode == 0 else "error",
        "returncode": result.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": len(result.stdout or "") > MAX_OUTPUT_CHARS
        or len(result.stderr or "") > MAX_OUTPUT_CHARS,
    }


def _snapshot(runner: Callable) -> dict:
    return {
        "checks": {
            name: _run_command(runner, argv, timeout=DEFAULT_TIMEOUT)
            for name, argv in SNAPSHOT_COMMANDS.items()
        },
        "scope": "local_read_only",
    }


def _connectivity(runner: Callable) -> dict:
    route = _run_command(runner, ["ip", "route", "show", "default"], timeout=DEFAULT_TIMEOUT)
    match = GATEWAY_PATTERN.search(route.get("stdout", ""))
    checks = {"default_route": route}

    gateway = None
    if match:
        try:
            gateway = str(ipaddress.ip_address(match.group(1)))
        except ValueError:
            pass

    if gateway:
        checks["gateway_ping"] = _run_command(
            runner, ["ping", "-c", "3", "-W", "2", gateway], timeout=9
        )
    else:
        checks["gateway_ping"] = {
            "status": "skipped",
            "reason": "default_gateway_not_detected_or_invalid",
        }

    checks["external_ip_ping"] = _run_command(
        runner, ["ping", "-c", "3", "-W", "2", "1.1.1.1"], timeout=9
    )
    checks["dns_lookup"] = _run_command(
        runner, ["dig", "+time=3", "+tries=1", "example.com"], timeout=5
    )
    checks["https_head"] = _run_command(
        runner,
        ["curl", "-I", "--connect-timeout", "5", "--max-time", "10", "https://example.com"],
        timeout=12,
    )
    return {
        "checks": checks,
        "scope": "fixed_external_targets_only",
        "external_targets": ["1.1.1.1", "example.com"],
    }


def register_network_diagnostic_tools(
    registry: ToolRegistry,
    agent_ids: Iterable[str],
    *,
    include_external_probes: bool = False,
    runner: Callable = subprocess.run,
) -> None:
    """Register fixed-command network diagnostics for explicitly named agents.

    External probes are omitted unless explicitly enabled. When enabled, the
    tool still requires the runtime's approval gate before making network
    requests to the documented fixed targets.
    """
    allowed = frozenset(agent_ids)
    if not allowed or any(not isinstance(item, str) or not item.strip() for item in allowed):
        raise ValueError("At least one valid designated agent_id is required.")

    registry.register(ToolSpec(
        name="network.snapshot",
        description=(
            "Read local network interfaces, addresses, routes, wireless state, "
            "DNS configuration, and active NetworkManager connections."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        output_schema={"type": "object", "required": ["checks", "scope"]},
        handler=lambda _args: _snapshot(runner),
        allowed_agents=allowed,
        risk="low",
        source="network_diagnostics",
    ))

    if include_external_probes:
        registry.register(ToolSpec(
            name="network.connectivity",
            description=(
                "After approval, test the default gateway, fixed external IP "
                "1.1.1.1, DNS for example.com, and HTTPS HEAD to example.com."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            output_schema={"type": "object", "required": ["checks", "scope", "external_targets"]},
            handler=lambda _args: _connectivity(runner),
            allowed_agents=allowed,
            approval_required=True,
            approval_reason="Sends bounded ICMP, DNS, and HTTPS probes to fixed diagnostic targets.",
            risk="medium",
            source="network_diagnostics",
        ))


__all__ = ["SNAPSHOT_COMMANDS", "register_network_diagnostic_tools"]
