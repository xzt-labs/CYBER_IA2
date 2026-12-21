# Extensión Chrome: captura manual ChatGPT → CYBER

Primera etapa experimental. La extensión no implementa function calling de ChatGPT ni automatiza conversaciones. Solo lee la última respuesta visible de asistente cuando el usuario pulsa **Capturar**, presenta una vista previa y la envía únicamente después de un segundo clic explícito.

## Permisos y límites

- `activeTab`: limita el acceso a la pestaña activa autorizada por la interacción del usuario.
- El content script solo se registra en `https://chatgpt.com/*`.
- Host permissions limitados a `https://chatgpt.com/*` y `http://127.0.0.1:8765/*`.
- No hay acceso a todas las páginas, historial, cookies, almacenamiento, descargas ni depuración.
- El token se introduce manualmente en el popup y se borra después de un envío aceptado.
- La captura máxima es de 20.000 caracteres y se trata como dato no confiable.

## 1. Cargar la extensión

1. Abre `chrome://extensions`.
2. Activa **Modo de desarrollador**.
3. Pulsa **Cargar descomprimida**.
4. Selecciona la carpeta `chrome_extension` de esta rama.
5. Copia el **ID** que Chrome muestra en la tarjeta de la extensión.

## 2. Iniciar el puente local

Desde la raíz del repositorio, en una terminal:

```bash
cd /home/xero/Documents/Codex/ia_workspace/CYBER_IA2-chrome-gpt-experiment || exit 1
export CYBER_CHROME_EXTENSION_ID='PEGA_AQUI_EL_ID_DE_CHROME'
export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
printf 'Token temporal para pegar en el popup: %s\n' "$CYBER_CHROME_EXTENSION_TOKEN"
python3 web_app.py --workspace "$PWD"
```

El token se genera localmente. No lo publiques ni lo envíes por chat. Si reinicias el servidor, genera otro token y vuelve a introducirlo en el popup. La recepción de capturas funciona sin `OPENAI_API_KEY` ni `OPENAI_MODEL`; esos valores solo son necesarios para ejecutar objetivos mediante la API.

## 3. Capturar una respuesta

1. Abre una conversación en `https://chatgpt.com` y espera a que termine la respuesta.
2. Pulsa el icono de la extensión.
3. Pulsa **1. Capturar respuesta visible**.
4. Revisa el texto de la vista previa.
5. Pega el token temporal.
6. Pulsa **2. Confirmar y enviar a CYBER**.

El backend valida el origen de la extensión, su ID y el token, y conserva la última captura en memoria del proceso. Se puede consultar localmente en `GET /api/capture/latest`.

## Límites conocidos

- El selector DOM de ChatGPT (`data-message-author-role="assistant"`) puede cambiar; si cambia, la captura fallará de forma visible.
- Se captura texto visible del DOM, no un protocolo interno ni una llamada a herramientas de ChatGPT.
- Este hito no ejecuta acciones a partir de la captura, no escribe archivos y no automatiza el envío de mensajes.
