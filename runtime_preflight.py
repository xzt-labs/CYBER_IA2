"""Read-only checks for the explicitly configured local Ollama runtime.

The preflight does not load a model, execute tools, probe external networks,
write files, or construct an autonomous controller.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def _check_python() -> dict[str, Any]:
    ok = sys.version_info >= (3, 12)
    return {
        "status": "ready" if ok else "blocked",
        "version": sys.version.split()[0],
        "detail": "Python 3.12 or newer is required." if not ok else "Supported Python version.",
    }


def _check_dependencies() -> dict[str, Any]:
    required = ("cryptography",)
    missing = []
    for name in required:
        try:
            if importlib.util.find_spec(name) is None:
                missing.append(name)
        except (ImportError, ValueError, ModuleNotFoundError):
            missing.append(name)
    return {
        "status": "blocked" if missing else "ready",
        "required": list(required),
        "missing": missing,
    }


def _check_workspace(workspace: str | Path) -> dict[str, Any]:
    path = Path(workspace).expanduser()
    try:
        resolved = path.resolve(strict=True)
        ok = resolved.is_dir()
        readable = ok and os.access(resolved, os.R_OK)
    except (OSError, RuntimeError):
        resolved, ok, readable = path, False, False
    return {
        "status": "ready" if ok and readable else "blocked",
        "path": str(resolved),
        "detail": "Directory exists and is readable." if ok and readable
                  else "Workspace must exist and be a readable directory.",
    }


def _check_ollama(base_url: str, model: str, *, opener=None, timeout: float = 3.0) -> dict[str, Any]:
    if not isinstance(base_url, str):
        return {"status": "blocked", "detail": "OLLAMA_BASE_URL must be a local HTTP(S) URL."}
    try:
        parsed = urllib.parse.urlsplit(base_url)
        local_host = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        valid_url = parsed.scheme in {"http", "https"} and local_host and not parsed.username
    except ValueError:
        valid_url = False
    if not valid_url:
        return {
            "status": "blocked",
            "detail": "Only a loopback Ollama URL is allowed by the local startup preflight.",
        }
    if not isinstance(model, str) or not model.strip():
        return {"status": "blocked", "detail": "An explicit Ollama model name is required."}
    request = urllib.request.Request(base_url.rstrip("/") + "/api/tags", method="GET")
    try:
        open_url = opener or urllib.request.urlopen
        with open_url(request, timeout=timeout) as response:
            body = response.read(2_000_001)
        if len(body) > 2_000_000:
            raise ValueError("Ollama model list exceeds the response limit.")
        payload = json.loads(body.decode("utf-8"))
        models = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(models, list):
            raise ValueError("Invalid Ollama model-list response.")
        names = {
            item.get("name") for item in models
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        normalized = model.strip()
        available = normalized in names
        return {
            "status": "ready" if available else "blocked",
            "base_url": base_url.rstrip("/"),
            "model": normalized,
            "installed_models": sorted(names),
            "detail": "Ollama reachable and model installed." if available
                      else f"Model '{normalized}' is not installed in Ollama.",
        }
    except (urllib.error.URLError, TimeoutError, OSError):
        return {
            "status": "blocked", "base_url": base_url.rstrip("/"),
            "model": model.strip(), "detail": "Ollama is not reachable at the configured URL.",
        }
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError):
        return {
            "status": "blocked", "base_url": base_url.rstrip("/"),
            "model": model.strip(), "detail": "Ollama returned an invalid model-list response.",
        }


def run_preflight(
    workspace: str | Path,
    model: str,
    *,
    base_url: str = "http://127.0.0.1:11434",
    opener=None,
) -> dict[str, Any]:
    """Return explicit local readiness and full-controller blockers."""
    checks = {
        "python": _check_python(),
        "dependencies": _check_dependencies(),
        "workspace": _check_workspace(workspace),
        "ollama": _check_ollama(base_url, model, opener=opener),
    }
    local_ready = all(item["status"] == "ready" for item in checks.values())
    return {
        "schema_version": 1,
        "mode": "local_agent_preflight",
        "status": "ready" if local_ready else "blocked",
        "checks": checks,
        "local_agent": {
            "status": "available_to_instantiate" if local_ready else "blocked",
            "factory": "agent_runtime.build_ollama_workspace_agent",
            "note": "Instantiation does not start a daemon or execute a task.",
        },
        "autonomous_controller": {
            "status": "blocked",
            "missing_dependencies": [
                "production source-authenticator adapter",
                "operational investigator/research adapter",
            ],
            "note": "No placeholder dependencies are created; full autonomy fails closed.",
        },
        "side_effects": "No model load, tool execution, external network probe, or filesystem write.",
    }


__all__ = ["run_preflight"]
