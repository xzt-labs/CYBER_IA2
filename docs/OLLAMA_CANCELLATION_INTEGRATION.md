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

## Evidencia exigida

La prueba usa el modo streaming de Ollama únicamente para esta observación.
El gateway notifica al test cuando recibe el primer fragmento no vacío de message.thinking o message.content.
El razonamiento solo sirve como señal de actividad: nunca se copia a la
respuesta final ni se acepta como contenido del usuario. La cancelación se activa después de ese evento, no cuando
el hilo entra en el método del gateway.

Para aprobar, además se exige que:

- El primer fragmento de actividad generativa (thinking o content) se reciba antes de activar la cancelación.
- El stream termine normalmente y la respuesta completa llegue después de
  activar la cancelación.
- El executor devuelva `blocked / execution_cancelled` y no acepte salida.
- Se contabilice el turno, no se ejecuten herramientas y no queden reservas
  pendientes.

Si el modelo termina antes de que pueda activarse la cancelación, si no llega
actividad generativa observable o si no puede establecerse el orden temporal, el resultado
es `INCONCLUSO` (código 2), nunca `PASS`.

## Limitación importante

Esta prueba no demuestra que Ollama interrumpa físicamente una inferencia
ya iniciada. Comprueba que el executor descarta la respuesta tardía y
liquida el presupuesto correctamente después de la cancelación.

La prueba es de integración y requiere un servidor y modelo reales.
No debe incluirse en la suite rápida de CI como si fuera una prueba
determinista. El modo normal del gateway sigue usando respuestas no streaming;
el streaming se activa solo al proporcionar el callback de observación.
