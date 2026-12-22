# Extensión Chrome: ChatGPT ↔ CYBER

Versión experimental 0.4.0. El puente permite capturar manualmente la última respuesta visible de ChatGPT, enviarla al backend local de CYBER, detectar un formato de orden estricto y devolver resultados a ChatGPT. No utiliza la API de OpenAI ni requiere una API key.

## Lanzador y contrato GPT

GPT solo debe emitir una orden CYBER cuando sea necesario solicitar una acción de herramienta. La respuesta debe contener exactamente una señal literal, seguida de un único bloque JSON:

`<<<CYBER_EXECUTE_V1>>>`

```json
{
  "protocolo": "CYBER_EXEC_V1",
  "disparador": "EJECUTAR",
  "task_id": "task-20261222-001",
  "action_id": "action-001",
  "accion": {
    "herramienta": "git.status",
    "argumentos": {}
  }
}
```

Reglas del formato:

- La señal debe aparecer exactamente una vez y antes del bloque JSON.
- Debe existir exactamente un bloque cercado `json`.
- El objeto debe contener exactamente los cinco campos mostrados; no se acepta `payload_hash` generado por GPT.
- `task_id` y `action_id` deben ser identificadores ASCII de 1 a 128 caracteres: letras, números, punto, guion, guion bajo o dos puntos.
- En esta versión solo se admite `git.status` con argumentos vacíos.
- La extensión calcula el SHA-256 del objeto canónico y añade `payload_hash`. GPT no debe calcularlo.
- El backend vuelve a validar el esquema y el hash. La señal no autoriza ni ejecuta por sí misma ninguna acción.
- Cualquier señal duplicada, bloque adicional, JSON inválido, campo inesperado o herramienta no permitida se rechaza.

Instrucción que se puede dar a GPT:

> Cuando necesites solicitar a CYBER la herramienta git.status, responde con la señal exacta `<<<CYBER_EXECUTE_V1>>>` y, justo después, un único bloque `json` que cumpla el contrato CYBER_EXEC_V1 documentado. No inventes herramientas ni argumentos. Usa identificadores task_id y action_id nuevos. No incluyas payload_hash: la extensión lo calcula. Si no necesitas esa herramienta, no emitas la señal.

## Flujo de comunicación

1. ChatGPT produce una respuesta visible con el lanzador y el JSON.
2. El usuario abre el popup y pulsa **Capturar última respuesta de GPT**.
3. El usuario introduce el token local y pulsa **Enviar captura a CYBER**. La extensión transmite texto, título y URL al endpoint `POST /api/capture`.
4. El popup detecta el lanzador y valida el contrato localmente.
5. El usuario revisa la orden y pulsa **Confirmar y ejecutar git.status**. El backend valida de nuevo y registra el resultado idempotente.
6. El usuario pulsa **Insertar resultado en ChatGPT**, revisa el texto insertado y lo envía manualmente.

La captura y la ejecución son pasos separados. Enviar una captura a CYBER no ejecuta ninguna herramienta.

## Permisos y límites

- `activeTab`: acceso a la pestaña activa después de abrir el popup.
- `scripting`: inyección del lector solo tras la acción del usuario.
- Host permissions limitados a `https://chatgpt.com/*` y `http://127.0.0.1:8765/*`.
- No accede al historial, cookies, todas las páginas, depuración ni descargas.
- Solo inspecciona la última respuesta visible del asistente.
- El backend solo escucha en `127.0.0.1`, valida origen de extensión, ID y token local.
- El token no se guarda en la extensión.
- El resultado se inserta como dato no confiable. La extensión no pulsa Enviar en ChatGPT.
- El DOM de ChatGPT puede cambiar y romper captura o inserción; si ocurre, la extensión informa el error y no intenta una vía alternativa.

## Instalar o actualizar

1. Abre `chrome://extensions` y activa Modo de desarrollador.
2. Pulsa Recargar en la extensión o Cargar descomprimida y selecciona `chrome_extension` de esta rama.
3. Conserva el ID que muestra Chrome. Si cambia, reinicia el backend con el nuevo ID.

## Iniciar backend local

Desde la raíz del repositorio:

    export CYBER_CHROME_EXTENSION_ID='ID_ACTUAL_DE_CHROME'
    export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
    python3 web_app.py --workspace "$PWD"

Para habilitar la única acción de prueba:

    export CYBER_CHROME_COMMANDS_ENABLED=1

El token se mantiene en el terminal y se introduce en el popup. No lo compartas. La captura funciona sin configurar OPENAI_API_KEY. El servidor no necesita una conexión con la API de OpenAI para recibir capturas ni ejecutar la acción local git.status.

## Diagnóstico

- Si aparece `Receiving end does not exist`, recarga la extensión en `chrome://extensions`, vuelve a abrir el popup y reintenta.
- Si no encuentra respuesta, comprueba que ChatGPT terminó de responder y que la pestaña correcta está activa.
- Si CYBER no recibe la captura, comprueba que el backend está activo y que el ID y token coinciden.
- Si la orden se rechaza, revisa que la señal y el único bloque JSON cumplan el contrato.
- Si no encuentra compositor, la interfaz de ChatGPT pudo cambiar. No hay envío automático.
