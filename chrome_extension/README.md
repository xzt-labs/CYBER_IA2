# Extensión Chrome: captura manual ChatGPT → CYBER

Versión experimental 0.2.0. La extensión no implementa function calling de ChatGPT ni automatiza conversaciones. Solo lee la última respuesta visible cuando el usuario pulsa **Capturar**, presenta una vista previa y la envía únicamente después de un segundo clic explícito.

## Permisos y límites

- `activeTab`: acceso a la pestaña activa después de que el usuario abre la extensión.
- `scripting`: permite inyectar el lector únicamente al pulsar el botón de captura.
- No se registra un content script permanente; la ausencia de `content_script.js` en DevTools antes de capturar es normal.
- Host permissions limitados a `https://chatgpt.com/*` y `http://127.0.0.1:8765/*`.
- No hay acceso a todas las páginas, historial, cookies, almacenamiento, descargas ni depuración.
- El token se introduce manualmente en el popup y se borra después de un envío aceptado.
- La captura máxima es de 20.000 caracteres y se trata como dato no confiable.

## 1. Cargar o actualizar la extensión

1. Abre `chrome://extensions`.
2. Activa **Modo de desarrollador**.
3. Pulsa **Cargar descomprimida** o **Recargar** en la extensión existente.
4. Selecciona la carpeta `chrome_extension` de esta rama si la cargas por primera vez.
5. Copia el **ID** que Chrome muestra en la tarjeta de la extensión. El ID depende de la instalación local y puede ser distinto al de otra instalación.

## 2. Iniciar o reiniciar el puente local

Si el servidor anterior sigue activo, detenlo con Ctrl+C en su terminal. Después, desde la raíz del repositorio:

```bash
cd /home/xero/Documents/Codex/ia_workspace/CYBER_IA2-chrome-gpt-experiment || exit 1
export CYBER_CHROME_EXTENSION_ID='PEGA_AQUI_EL_ID_ACTUAL_DE_CHROME'
export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
printf 'Token temporal para pegar en el popup: %s\n' "$CYBER_CHROME_EXTENSION_TOKEN"
python3 web_app.py --workspace "$PWD"
```

**Importante:** el ID debe coincidir exactamente con el ID actual que aparece en `chrome://extensions`. Para esta instalación el ID comunicado fue `ejhbaigkomnfgiamijnjnddjhcbamlfl`. Si cambias la extensión o su instalación y Chrome genera otro ID, reinicia el servidor con ese nuevo ID. El token se genera localmente; no lo publiques ni lo envíes por chat. Si reinicias el servidor, genera otro token y vuelve a introducirlo en el popup.

La recepción de capturas funciona sin `OPENAI_API_KEY` ni `OPENAI_MODEL`; esos valores solo son necesarios para ejecutar objetivos mediante la API.

La recepción de órdenes `/api/command` está **deshabilitada por defecto**. Para una prueba local explícita de la única acción permitida (`git.status`), inicia el backend con `export CYBER_CHROME_COMMANDS_ENABLED=1` antes de ejecutar `python3 web_app.py`. Si omites esa variable, el backend rechazará las órdenes aunque la autenticación sea válida. No habilites esta variable en sesiones donde no estés realizando la prueba.

## 3. Capturar una respuesta

1. Abre una conversación en `https://chatgpt.com` y espera a que termine la respuesta.
2. Pulsa el icono de la extensión.
3. Pulsa **1. Capturar respuesta visible**. El popup inyecta el lector en esa pestaña en ese momento.
4. Revisa el texto de la vista previa.
5. Pega el token temporal.
6. Pulsa **2. Confirmar y enviar a CYBER**.

El backend valida el origen de la extensión, su ID y el token, y conserva la última captura en memoria del proceso. Se puede consultar localmente en `GET /api/capture/latest`.

## Diagnóstico

- Si el popup informa que no pudo inyectar el lector, comprueba que la URL sea `https://chatgpt.com/`, que la extensión esté habilitada y que el acceso al sitio permita esa página.
- Si indica que el lector se inyectó pero no respondió, cierra y vuelve a abrir el popup; si persiste, revisa la consola del popup.
- Si la captura funciona pero el envío devuelve `Extension origin rejected`, el ID configurado en `CYBER_CHROME_EXTENSION_ID` no coincide con el ID de Chrome.
- Si devuelve error de autenticación, el token del popup no coincide con el token del proceso servidor.

## Límites conocidos

- El selector DOM de ChatGPT (`data-chatgpt-assistant-response` / `data-response-body`, con fallback anterior) puede cambiar; si cambia, la captura fallará de forma visible.
- Se captura texto visible del DOM, no un protocolo interno ni una llamada a herramientas de ChatGPT.
- Este hito no ejecuta acciones a partir de la captura, no escribe archivos y no automatiza el envío de mensajes.
