import json
import os
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from agent_executor import ToolEnabledAgentExecutor
from execution_resource_budget import ResourceBudget
from ollama_gateway import OllamaGateway
from tool_runtime import ToolRegistry, ToolRuntime

MODEL = os.environ.get("OLLAMA_TEST_MODEL", "qwen3.5:4b-q4_K_M")

def main():
    started = threading.Event()
    returned = threading.Event()
    cancelled = threading.Event()
    times = {}
    results = []
    failures = []

    delegate = OllamaGateway(
        MODEL,
        base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        timeout=180,
    )

    class ObservedGateway:
        provider = "ollama"
        model = MODEL

        def generate_with_timeout(self, messages, *, tools=None,
                                  options=None, timeout_seconds=180):
            times["started"] = time.monotonic_ns()
            started.set()
            try:
                response = delegate.generate_with_timeout(
                    messages, tools=tools,
                    options=options or {"num_predict": 48, "temperature": 0},
                    timeout_seconds=timeout_seconds
                )
            except Exception as exc:
                times["provider_exception"] = time.monotonic_ns()
                failures.append("EXCEPCION DEL PROVEEDOR: " + repr(exc))
                returned.set()
                raise
            times["returned"] = time.monotonic_ns()
            returned.set()
            return response

        def generate(self, messages, *, tools=None, options=None):
            return self.generate_with_timeout(
                messages, tools=tools, options=options
            )

    state_dir = Path.home() / ".cache" / "cyber-pr75-integration"
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_dir.chmod(0o700)

    budget = ResourceBudget(
        f"pr75-ollama-cancel-{time.time_ns()}",
        {"model_turns": 2, "tool_calls": 2, "tokens": None},
        path=state_dir / f"resource-budget-{time.time_ns()}.sqlite3"
    )

    executor = ToolEnabledAgentExecutor(
        "ollama-cancel-test",
        ObservedGateway(),
        ToolRuntime(ToolRegistry()),
        resource_budget=budget,
        cancellation_event=cancelled,
        system_prompt=(
            "Responde en español con una explicación extensa y detallada "
            "del funcionamiento interno de un sistema operativo. "
            "No solicites ni ejecutes herramientas."
        )
    )

    task = {
        "task_id": "pr75-real-ollama-cancellation",
        "objective": "Explicar detalladamente cómo funciona un sistema operativo.",
        "scope": {},
        "constraints": ["No usar herramientas."]
    }
    step = {
        "id": "real-ollama-cancel",
        "description": "Generar una explicación extensa.",
        "allowed_tools": [],
        "budget": {"max_model_turns": 1, "max_tool_calls": 0}
    }

    def worker():
        try:
            results.append(executor.execute(task, step))
        except Exception as exc:
            failures.append(repr(exc))

    print("PRUEBA DE INTEGRACION OLLAMA", flush=True)
    print("MODELO:", MODEL, flush=True)
    print("Iniciando inferencia real...", flush=True)

    thread = threading.Thread(target=worker)
    thread.start()

    if not started.wait(20):
        raise RuntimeError("No comenzó la petición a Ollama.")

    time.sleep(0.35)

    if returned.is_set():
        thread.join()
        print("INCONCLUSO: Ollama respondió antes de cancelar.", flush=True)
        return 2

    times["cancelled"] = time.monotonic_ns()
    cancelled.set()
    print("Cancelación activada durante la inferencia.", flush=True)

    thread.join(240)
    if thread.is_alive():
        raise RuntimeError("Ollama no terminó dentro de 240 segundos.")
    if failures:
        raise RuntimeError("; ".join(failures))
    if not returned.is_set() or len(results) != 1:
        raise RuntimeError("No se observó un retorno normal de la inferencia.")

    result = results[0]
    snapshot = budget.snapshot()

    checks = {
        "respuesta_llego_despues_de_cancelar":
            times["returned"] > times["cancelled"],
        "resultado_bloqueado": result.get("status") == "blocked",
        "motivo_cancelacion":
            result.get("reason") == "execution_cancelled",
        "sin_salida_aceptada": "output" not in result,
        "un_turno_cobrado":
            snapshot["used"]["model_turns"] == 1,
        "cero_herramientas":
            snapshot["used"]["tool_calls"] == 0,
        "sin_reservas_pendientes":
            snapshot["inflight"] == []
    }

    print("\n=== EVIDENCIA ===", flush=True)
    print(json.dumps({
        "result": result,
        "budget": snapshot,
        "times_ns": times,
        "checks": checks
    }, ensure_ascii=False, indent=2, default=str), flush=True)

    if all(checks.values()):
        print("\nPRUEBA REAL OLLAMA: PASS", flush=True)
        return 0

    print("\nPRUEBA REAL OLLAMA: FAIL", flush=True)
    return 1

if __name__ == "__main__":
    try:
        code = main()
    except Exception as exc:
        print("ERROR:", repr(exc), flush=True)
        code = 1
    print("CODIGO FINAL:", code, flush=True)
    raise SystemExit(code)
