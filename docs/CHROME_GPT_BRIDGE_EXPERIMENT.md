# Experimento: GPT mediante Chrome y CYBER_IA2

Estado: implementación inicial en rama aislada. Todavía no se considera validada hasta ejecutar las pruebas en frío y una prueba real autorizada.

## Arquitectura

Chrome carga una interfaz servida por `web_app.py` en `127.0.0.1:8765`. El backend crea un `ToolEnabledAgentExecutor` nuevo para cada tarea, con `OpenAIGateway` como proveedor y `ToolRuntime` como único mecanismo de ejecución.

El gateway usa OpenAI Responses API por HTTPS y `store: false`. Como no se delega el estado de conversación al servidor, conserva localmente y reenvía los elementos de entrada/salida de Responses, incluidos los elementos de razonamiento devueltos, y asocia cada resultado de herramienta mediante su `call_id`. Se debe crear una instancia de gateway por ejecución; no compartir una instancia entre tareas concurrentes.

## Límites activos

- El servidor solo puede enlazarse a `127.0.0.1`.
- Se valida la dirección cliente, el encabezado Host y el Origin exacto en las solicitudes POST.
- No se habilita CORS.
- La clave API solo se lee en el backend desde `OPENAI_API_KEY`; no se envía al navegador ni se incluye en el endpoint de estado.
- El contenido de archivos que GPT solicite leer se envía a OpenAI API como parte del contexto de la tarea. No ejecutar el experimento sobre workspaces con secretos, credenciales o datos sensibles.
- El modelo se selecciona mediante `OPENAI_MODEL`.
- El objetivo se limita a 2.000 caracteres y el cuerpo HTTP a 8 KiB.
- Una sola tarea puede ejecutarse a la vez.
- Límite por tarea: 4 turnos de modelo, 6 llamadas de herramientas y 120 segundos. Cada turno limita la salida a 1.200 tokens.
- Cada resultado de herramienta se limita a 32.000 bytes antes de devolverse al modelo.
- La allowlist contiene exclusivamente `workspace.list_files`, `workspace.read_text`, `workspace.search_text`, `git.status`, `git.diff_stat` y `git.recent_commits`.
- No se registra shell arbitraria, escritura de archivos, operaciones Git de escritura ni herramientas de red.
- Los resultados se anotan en un ledger local bajo `~/.local/state/cyber_ia2/chrome-gpt-bridge/ledger.sqlite3`.

Las restricciones del frontend no son la frontera de seguridad: la allowlist y el ToolRuntime del backend siguen siendo quienes gobiernan la ejecución.

## Pruebas en frío

Desde la raíz del repositorio:

```bash
python -m unittest discover -s tests -p 'test_openai_gateway.py' -v
python -m unittest discover -s tests -p 'test_web_app.py' -v
```

Estas pruebas usan respuestas simuladas. No necesitan clave API, conexión con OpenAI ni consumen créditos. La prueba web usa un workspace temporal real y un gateway falso para comprobar el recorrido herramienta → resultado → modelo.

Después, ejecutar la suite completa:

```bash
python -m unittest discover -s tests -v
```

## Configurar y abrir en Chrome

No compartas la clave API en chats, capturas, archivos del repositorio ni mensajes de error. La facturación de API es independiente de una suscripción ChatGPT.

En un terminal local, desde la raíz de este worktree:

```bash
export OPENAI_MODEL="NOMBRE_DEL_MODELO_DISPONIBLE_EN_TU_PROYECTO_API"
read -s -p "OpenAI API key: " OPENAI_API_KEY
printf '\n'
export OPENAI_API_KEY
python web_app.py --workspace "$PWD"
```

El comando `read -s` oculta la clave mientras la escribes. No la pegues en el código ni en el navegador.

Abre en Chrome:

`http://127.0.0.1:8765`

El estado del backend solo indica si hay clave y modelo configurados; nunca muestra la clave. La llamada a la API ocurre únicamente cuando se pulsa **Ejecutar en CYBER**. Cada ejecución puede generar consumo de API. Detén el servidor con `Ctrl+C`.

## Criterio de aceptación del experimento

No basta con obtener una respuesta de GPT. Debe comprobarse que:

1. La tarea se envía a GPT desde Chrome.
2. GPT solicita una herramienta registrada.
3. CYBER ejecuta solo una herramienta de la allowlist.
4. El resultado real de la herramienta vuelve a GPT.
5. GPT genera una respuesta final basada en ese resultado.
6. El resultado y la invocación quedan en el ledger.
7. Los intentos fuera de alcance son rechazados.

La implementación inicial no habilita investigación web ni acciones de escritura. No demuestra autonomía general ni verificación semántica independiente de la respuesta final.
