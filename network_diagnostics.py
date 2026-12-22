"""Bounded, read-only network diagnostics for designated CYBER_IA2 agents.

The default tool reads local network state only. External connectivity probes
are opt-in and require the runtime's approval gate.
"""
from __future__ import annotations

import ipaddress
import os
import re
import selectors
import shutil
import subprocess
import time
from typing import Callable, Iterable

from tool_runtime import ToolExecutionContext, ToolRegistry, ToolSpec

MAX_OUTPUT_CHARS = 16_000
DEFAULT_TIMEOUT = 8
SAFE_PATH_DIRS = ("/usr/sbin", "/usr/bin", "/sbin", "/bin")
SAFE_PATH = ":".join(SAFE_PATH_DIRS)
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


def _resolve_executable(name: str) -> str | None:
    """Resolve diagnostic executables only from trusted system directories."""
    candidate = shutil.which(name, path=SAFE_PATH)
    if candidate is None:
        return None
    resolved = os.path.realpath(candidate)
    trusted_roots = tuple(os.path.realpath(item) for item in SAFE_PATH_DIRS)
    if not any(os.path.commonpath((resolved, root)) == root for root in trusted_roots):
        return None
    if not os.path.isfile(resolved) or not os.access(resolved, os.X_OK):
        return None
    return resolved


def _bounded_process(
    argv: list[str], *, timeout: int, context: ToolExecutionContext | None = None,
) -> dict:
    """Capture bounded output and terminate this child when cancellation is observed."""
    if context is not None:
        context.check_cancelled()
    executable = _resolve_executable(argv[0])
    if executable is None:
        return {"status": "unavailable", "error": "executable_not_found"}

    process = subprocess.Popen(
        [executable, *argv[1:]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        close_fds=True,
        env={"PATH": SAFE_PATH, "LC_ALL": "C", "SYSTEMD_COLORS": "0"},
    )
    selector = selectors.DefaultSelector()
    captured = {"stdout": bytearray(), "stderr": bytearray()}
    truncated = {"stdout": False, "stderr": False}
    for name, pipe in (("stdout", process.stdout), ("stderr", process.stderr)):
        selector.register(pipe, selectors.EVENT_READ, name)

    deadline = time.monotonic() + timeout
    if context is not None and context.deadline is not None:
        deadline = min(deadline, context.deadline)
    timed_out = False
    try:
        while selector.get_map():
            if context is not None:
                context.check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                process.kill()
                break
            for key, _ in selector.select(min(remaining, 0.25)):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                name = key.data
                available = MAX_OUTPUT_CHARS - len(captured[name])
                if available > 0:
                    captured[name].extend(chunk[:available])
                if len(chunk) > max(available, 0):
                    truncated[name] = True
        if timed_out:
            process.wait()
            for pipe in (process.stdout, process.stderr):
                if pipe and not pipe.closed:
                    pipe.close()
        returncode = process.wait(timeout=max(1, timeout))
    except Exception:
        process.kill()
        process.wait()
        raise
    finally:
        selector.close()
        for pipe in (process.stdout, process.stderr):
            if pipe is not None and not pipe.closed:
                pipe.close()

    stdout = captured["stdout"].decode("utf-8", errors="replace")
    stderr = captured["stderr"].decode("utf-8", errors="replace")
    if timed_out:
        return {
            "status": "timeout", "error": "command_timeout",
            "stdout": stdout, "stderr": stderr,
            "truncated": any(truncated.values()),
        }
    return {
        "status": "ok" if returncode == 0 else "error",
        "returncode": returncode, "stdout": stdout, "stderr": stderr,
        "truncated": any(truncated.values()),
    }


def _run_command(
    runner: Callable | None, argv: list[str], *, timeout: int,
    context: ToolExecutionContext | None = None,
) -> dict:
    """Run fixed argv with native child-process cancellation where available."""
    if context is not None:
        context.check_cancelled()
    if runner is None:
        try:
            return _bounded_process(argv, timeout=timeout, context=context)
        except FileNotFoundError:
            return {"status": "unavailable", "error": "executable_not_found"}
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "error": "command_timeout"}
        except OSError as error:
            return {"status": "error", "error": type(error).__name__}

    # Test injection only. Production uses streaming capture above, not PIPE-backed run().
    try:
        result = runner(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, timeout=timeout, check=False,
            shell=False,
            env={"PATH": SAFE_PATH, "LC_ALL": "C", "SYSTEMD_COLORS": "0"},
        )
    except FileNotFoundError:
        return {"status": "unavailable", "error": "executable_not_found"}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "error": "command_timeout"}
    except OSError as error:
        return {"status": "error", "error": type(error).__name__}

    if context is not None:
        context.check_cancelled()
    raw_stdout = result.stdout or ""
    raw_stderr = result.stderr or ""
    return {
        "status": "ok" if result.returncode == 0 else "error",
        "returncode": result.returncode,
        "stdout": raw_stdout[:MAX_OUTPUT_CHARS],
        "stderr": raw_stderr[:MAX_OUTPUT_CHARS],
        "truncated": len(raw_stdout) > MAX_OUTPUT_CHARS
        or len(raw_stderr) > MAX_OUTPUT_CHARS,
    }


def _snapshot(
    runner: Callable | None, context: ToolExecutionContext | None = None,
) -> dict:
    checks = {}
    for name, argv in SNAPSHOT_COMMANDS.items():
        if context is not None:
            context.check_cancelled()
        checks[name] = _run_command(
            runner, argv, timeout=DEFAULT_TIMEOUT, context=context,
        )
    return {
        "checks": checks,
        "scope": "local_read_only",
    }


def _connectivity(
    runner: Callable | None, context: ToolExecutionContext | None = None,
) -> dict:
    route = _run_command(
        runner, ["ip", "route", "show", "default"],
        timeout=DEFAULT_TIMEOUT, context=context,
    )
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
            runner, ["ping", "-c", "3", "-W", "2", gateway], timeout=9,
            context=context,
        )
    else:
        checks["gateway_ping"] = {
            "status": "skipped",
            "reason": "default_gateway_not_detected_or_invalid",
        }

    checks["external_ip_ping"] = _run_command(
        runner, ["ping", "-c", "3", "-W", "2", "1.1.1.1"], timeout=9,
        context=context,
    )
    checks["dns_lookup"] = _run_command(
        runner, ["dig", "+time=3", "+tries=1", "example.com"], timeout=5,
        context=context,
    )
    checks["https_head"] = _run_command(
        runner,
        ["curl", "-I", "--connect-timeout", "5", "--max-time", "10", "https://example.com"],
        timeout=12, context=context,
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
    runner: Callable | None = None,
) -> None:
    """Register fixed-command diagnostics for explicitly named agents.

    External probes are omitted unless explicitly enabled and still require
    the runtime's approval gate before any network requests are made.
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
        handler=lambda _args, *, context: _snapshot(runner, context),
        supports_cancellation=True,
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
            handler=lambda _args, *, context: _connectivity(runner, context),
            supports_cancellation=True,
            allowed_agents=allowed,
            approval_required=True,
            approval_reason="Sends bounded ICMP, DNS, and HTTPS probes to fixed diagnostic targets.",
            risk="medium",
            source="network_diagnostics",
        ))


__all__ = ["SNAPSHOT_COMMANDS", "register_network_diagnostic_tools"]
