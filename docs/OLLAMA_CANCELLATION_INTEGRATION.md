# Prueba de integración: cancelación con Ollama real

Esta prueba comprueba la integración entre ToolEnabledAgentExecutor,
ResourceBudget y OllamaGateway usando un servidor Ollama real.

## Requisitos

- Ollama instalado y activo.
- Un modelo descargado localmente.
- Dependencias del proyecto instaladas.
- La prueba se ejecuta contra el servidor indicado por OLLAMA_BASE_URL.

## Ejecución

Desde la raíz del repositorio:

```bash
OLLAMA_TEST_MODEL=qwen3.5:4b-q4_K_M python3 -u tests/integration/test_ollama_cancellation.py
```

Para otro servidor:

```bash
OLLAMA_BASE_URL=http://127.0.0.1:11434 OLLAMA_TEST_MODEL=qwen3.5:4b-q4_K_M python3 -u tests/integration/test_ollama_cancellation.py
```

## Qué comprueba

- Que la petición llegue al proveedor.
- Que la cancelación se active mientras la inferencia está en curso.
- Que la respuesta llegue después de activar la cancelación.
- Que el executor devuelva blocked / execution_cancelled.
- Que no acepte una salida del modelo.
- Que contabilice el turno y no ejecute herramientas.
- Que no queden reservas pendientes.

## Limitación importante

Esta prueba no demuestra que Ollama interrumpa físicamente una inferencia
ya iniciada. Comprueba que el executor descarta la respuesta tardía y
liquida el presupuesto correctamente después de la cancelación.

La prueba es de integración y requiere un servidor y modelo reales.
No debe incluirse en la suite rápida de CI como si fuera una prueba
determinista.
