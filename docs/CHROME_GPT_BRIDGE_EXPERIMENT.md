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
- El objetivo se limita a 24.000 caracteres y el cuerpo HTTP a 96 KiB.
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

## Extensión Chrome: captura controlada (sin API)

La extensión de Manifest V3 está en `chrome_extension/`. Solo declara acceso a `https://chatgpt.com/*` y al puente `http://127.0.0.1:8765/*`. No usa `debugger`, no lee otras páginas, no inspecciona el historial de red y no envía mensajes a ChatGPT.

La captura requiere pulsar el icono de la extensión y luego **Capturar y enviar**. El content script toma el último elemento visible con `data-message-author-role="assistant"`; ese selector puede cambiar si ChatGPT modifica su interfaz. Se envían solo el texto de esa respuesta, el título de la pestaña y su URL. El token se introduce en el popup cada vez y no se almacena.

El endpoint `POST /api/capture` exige simultáneamente:
- `Origin` exacto `chrome-extension://<extension-id>`.
- ID de extensión incluido en el cuerpo y coincidente con el configurado.
- Token local incluido en el cuerpo y comparado en tiempo constante.
- URL de origen HTTPS cuyo hostname debe ser exactamente `chatgpt.com`.
- JSON enviado como `text/plain` para evitar una solicitud preliminar por encabezados personalizados; esquema exacto y límite de 20.000 caracteres.

La captura se mantiene solo en memoria del proceso. La interfaz local permite cargarla, revisarla y añadirla manualmente al objetivo. **No se ejecuta automáticamente** y el texto capturado se enmarca como contenido no confiable. La acción posterior «Ejecutar en CYBER» es independiente y puede consumir créditos API; no la uses en esta fase de captura.

### Instalar la extensión en Chrome

1. Actualiza el worktree experimental con la rama indicada en la parte superior del experimento.
2. Abre `chrome://extensions` en Chrome y activa «Modo desarrollador».
3. Pulsa «Cargar descomprimida» y selecciona la carpeta `chrome_extension` del worktree experimental.
4. Copia el ID que Chrome muestra en la tarjeta de la extensión.
5. En un terminal nuevo, desde la raíz del worktree, ejecuta el siguiente bloque y reemplaza el ID de ejemplo:

```bash
cd /home/xero/Documents/Codex/ia_workspace/CYBER_IA2-chrome-gpt-experiment || exit 1
export CYBER_CHROME_EXTENSION_ID="PEGA_AQUI_EL_ID_DE_CHROME"
export CYBER_CHROME_EXTENSION_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf 'Token local (pégalo en el popup de la extensión): %s\n' "$CYBER_CHROME_EXTENSION_TOKEN"
install -d -m 700 "$HOME/.local/state/cyber_ia2/chrome-gpt-experiment"
env -u OPENAI_API_KEY -u OPENAI_MODEL \
  CYBER_AI_LEDGER_PATH="$HOME/.local/state/cyber_ia2/chrome-gpt-experiment/ledger.sqlite3" \
  python3 web_app.py --workspace "$PWD"
```

El token queda activo solo para ese proceso. No lo compartas ni lo guardes en el repositorio. Si reinicias el backend, genera un token nuevo y vuelve a introducirlo en el popup. El ID de la extensión puede cambiar si la eliminas y vuelves a cargarla desde otra ubicación.

### Prueba de captura sin consumo de API

1. Mantén el backend iniciado sin `OPENAI_API_KEY` ni `OPENAI_MODEL`.
2. Abre una conversación de ChatGPT en `https://chatgpt.com/`.
3. Pulsa la extensión, pega el token local y pulsa «Capturar y enviar».
4. Abre `http://127.0.0.1:8765` y pulsa «Cargar última captura».
5. Comprueba que el texto, URL y fecha coinciden con la respuesta visible. No pulses «Ejecutar en CYBER».

Si la captura no aparece, revisa el mensaje del popup y la consola de errores de la extensión en `chrome://extensions`. Si ChatGPT cambia su DOM, habrá que adaptar el selector del content script y añadir una prueba de regresión antes de continuar.
