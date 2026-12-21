#!/usr/bin/env bash
# Sequential local validation for CYBER_IA2.
# Stops immediately when a required stage fails or is inconclusive.

set -u

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR" || {
    printf 'ERROR: no se pudo entrar al repositorio: %s\n' "$ROOT_DIR"
    exit 2
}

MODEL="${OLLAMA_TEST_MODEL:-qwen3.5:4b-q4_K_M}"
BASE_URL="${OLLAMA_BASE_URL:-http://127.0.0.1:11434}"
LOG_DIR="${CYBER_IA2_LOG_DIR:-${TMPDIR:-/tmp}/cyber-ia2-validation}"
RUN_ID="$(date +%Y%m%d-%H%M%S)"
LOG_FILE="$LOG_DIR/validation-$RUN_ID.log"

mkdir -p "$LOG_DIR" || {
    printf 'ERROR: no se pudo crear el directorio de logs: %s\n' "$LOG_DIR"
    exit 2
}

say() {
    printf '%s\n' "$*" | tee -a "$LOG_FILE"
}

run_stage() {
    local label="$1"
    shift
    local started ended elapsed status

    say ""
    say "============================================================"
    say "$label"
    say "COMANDO: $*"
    say "============================================================"

    started="$(date +%s)"
    "$@" 2>&1 | tee -a "$LOG_FILE"
    status=${PIPESTATUS[0]}
    ended="$(date +%s)"
    elapsed=$((ended - started))

    if [ "$status" -eq 0 ]; then
        say "RESULTADO: PASS | DURACION: ${elapsed}s"
    elif [ "$status" -eq 2 ]; then
        say "RESULTADO: INCONCLUSO | CODIGO: $status | DURACION: ${elapsed}s"
    else
        say "RESULTADO: FAIL | CODIGO: $status | DURACION: ${elapsed}s"
    fi

    return "$status"
}

say "CYBER_IA2 - VALIDACION LOCAL SECUENCIAL"
say "FECHA: $(date --iso-8601=seconds)"
say "COMMIT: $(git rev-parse --short HEAD 2>/dev/null || printf 'desconocido')"
say "MODELO OLLAMA: $MODEL"
say "OLLAMA BASE URL: $BASE_URL"
say "LOG: $LOG_FILE"

if ! command -v python3 >/dev/null 2>&1; then
    say "STOP: python3 no está disponible."
    exit 2
fi

if ! command -v ollama >/dev/null 2>&1; then
    say "STOP: Ollama no está instalado o no está en PATH."
    exit 2
fi

if ! ollama list 2>&1 | tee -a "$LOG_FILE" | grep -Fq "$MODEL"; then
    say "STOP: el modelo '$MODEL' no aparece en 'ollama list'."
    say "No se ejecutó ninguna prueba."
    exit 2
fi

say ""
say "ETAPA 1/3: integración real de cancelación con Ollama"
run_stage "ETAPA 1/3 - OLLAMA REAL" \
    env OLLAMA_TEST_MODEL="$MODEL" OLLAMA_BASE_URL="$BASE_URL" \
    python3 -u tests/integration/test_ollama_cancellation.py
status=$?
if [ "$status" -ne 0 ]; then
    say "CADENA DETENIDA: la integración real no pasó."
    say "No se ejecutaron las etapas posteriores."
    say "INFORME: $LOG_FILE"
    exit "$status"
fi

say ""
say "ETAPA 2/3: regresiones específicas de presupuesto, cancelación y executor"
for pattern in \
    test_execution_resource_budget.py \
    test_tool_cancellation.py \
    test_ollama_gateway.py \
    test_agent_executor.py
do
    run_stage "ETAPA 2/3 - $pattern" \
        python3 -m unittest discover -s tests -p "$pattern" -v
    status=$?
    if [ "$status" -ne 0 ]; then
        say "CADENA DETENIDA: falló $pattern."
        say "No se ejecutó la suite completa."
        say "INFORME: $LOG_FILE"
        exit "$status"
    fi
done

say ""
say "ETAPA 3/3: suite completa de regresión"
run_stage "ETAPA 3/3 - SUITE COMPLETA" \
    python3 -m unittest discover -s tests -v
status=$?
if [ "$status" -ne 0 ]; then
    say "CADENA DETENIDA: la suite completa no pasó."
    say "INFORME: $LOG_FILE"
    exit "$status"
fi

say ""
say "============================================================"
say "VALIDACION COMPLETADA: PASS"
say "Todas las etapas obligatorias pasaron."
say "INFORME: $LOG_FILE"
say "============================================================"
exit 0
