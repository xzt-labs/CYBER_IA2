#!/usr/bin/env python3
"""Read-only inventory of local cybersecurity tooling and runtime prerequisites.

This module never installs packages, invokes a shell, scans networks, or changes
system configuration. It only checks executable presence, bounded version
commands, Python import availability, and basic host resource metadata.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

TOOL_GROUPS: dict[str, tuple[str, ...]] = {
    "network_diagnostics": (
        "ip", "iw", "nmcli", "rfkill", "ping", "traceroute",
        "tracepath", "mtr", "dig", "nslookup", "resolvectl",
        "curl", "wget", "openssl", "nc", "socat",
    ),
    "wireless_audit": (
        "aircrack-ng", "airmon-ng", "airodump-ng", "aireplay-ng",
    ),
    "network_security": (
        "nmap", "masscan", "tcpdump", "tshark", "wireshark",
    ),
    "web_security": ("nikto", "sqlmap", "gobuster", "ffuf", "whatweb"),
    "credential_audit": ("john", "hashcat", "hydra"),
    "forensics_and_malware": (
        "file", "strings", " yara", "volatility", "foremost", "binwalk",
    ),
    "runtime_and_development": ("python3", "git", "docker", "ollama"),
}

PYTHON_MODULES = (
    "scapy", "requests", "yaml", "pytest", "cryptography",
    "paramiko", "impacket", "psutil", "bs4", "playwright",
)

VERSION_FLAGS = ("--version", "-V", "version")


def _version(executable: str) -> str | None:
    for flag in VERSION_FLAGS:
        try:
            result = subprocess.run(
                [executable, flag],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        output = (result.stdout or "").strip().splitlines()
        if output:
            return output[0][:240]
    return None


def collect_inventory(root: str | Path = ".") -> dict[str, Any]:
    """Collect a deterministic, read-only inventory for the given workspace."""
    tools: dict[str, list[dict[str, Any]]] = {}
    for group, names in TOOL_GROUPS.items():
        entries = []
        for name in names:
            normalized = name.strip()
            path = shutil.which(normalized)
            entries.append({
                "name": normalized,
                "available": path is not None,
                "path": path,
                "version": _version(path) if path else None,
            })
        tools[group] = entries

    modules = {}
    for name in PYTHON_MODULES:
        try:
            from importlib.util import find_spec
            available = find_spec(name) is not None
        except (ImportError, ValueError, ModuleNotFoundError):
            available = False
        modules[name] = {"available": available}

    root_path = Path(root).expanduser().resolve()
    disk = None
    try:
        usage = shutil.disk_usage(root_path)
        disk = {
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
        }
    except OSError:
        pass

    memory = None
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            values = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                key, _, rest = line.partition(":")
                if key in {"MemTotal", "MemAvailable"}:
                    values[key] = int(rest.strip().split()[0]) * 1024
            if values:
                memory = {
                    "total_bytes": values.get("MemTotal"),
                    "available_bytes": values.get("MemAvailable"),
                }
        except (OSError, ValueError, IndexError):
            pass

    return {
        "schema_version": 1,
        "scope": "local_host_read_only",
        "host": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
        },
        "resources": {"memory": memory, "workspace_disk": disk},
        "tools": tools,
        "python_modules": modules,
        "limitations": [
            "Presence does not prove that a tool works correctly or has required privileges.",
            "No network discovery, packet capture, exploitation, installation, or configuration changes are performed.",
            "Version output may be unavailable when a tool uses an unsupported version flag.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Workspace used for disk-space reporting.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args()
    report = collect_inventory(args.root)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    print("CYBER_IA2 — INVENTARIO LOCAL DE HERRAMIENTAS")
    print(f"Sistema: {report['host']['system']} {report['host']['release']}")
    print(f"Python: {report['host']['python']} | CPU lógicas: {report['host']['cpu_count']}")
    for group, entries in report["tools"].items():
        print(f"\n[{group}]")
        for item in entries:
            status = "DISPONIBLE" if item["available"] else "NO DISPONIBLE"
            version = f" — {item['version']}" if item["version"] else ""
            print(f"  {item['name']}: {status}{version}")
    print("\n[python_modules]")
    for name, item in report["python_modules"].items():
        print(f"  {name}: {'DISPONIBLE' if item['available'] else 'NO DISPONIBLE'}")
    print("\nInventario de solo lectura; disponibilidad no equivale a validación funcional.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
