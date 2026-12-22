#!/usr/bin/env python3
"""Run a read-only preflight and optionally instantiate one local Ollama agent."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime_preflight import run_preflight


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=".", help="Existing readable workspace directory.")
    parser.add_argument("--agent-id", default="VERITAS", help="Identity for the local agent instance.")
    parser.add_argument("--model", default=os.environ.get("OLLAMA_TEST_MODEL", "qwen3.5:9b"))
    parser.add_argument("--base-url", default=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
    parser.add_argument("--instantiate-agent", action="store_true",
                        help="Instantiate the bounded local agent after every preflight check passes.")
    args = parser.parse_args()

    report = run_preflight(args.workspace, args.model, base_url=args.base_url)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if report["status"] != "ready":
        return 2
    if not args.instantiate_agent:
        print("\nPreflight OK. No agent was instantiated; use --instantiate-agent to construct it.")
        return 0

    from agent_runtime import build_ollama_workspace_agent
    agent = build_ollama_workspace_agent(
        args.agent_id, args.model, args.workspace, base_url=args.base_url,
    )
    print(f"\nAGENTE INSTANCIADO: {agent.agent_id} | proveedor={agent.provider} | modelo={agent.model}")
    print("No se ha iniciado un servicio permanente ni se ha ejecutado ninguna tarea.")
    print("El controlador autónomo completo permanece bloqueado por dependencias de confianza/investigación.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
