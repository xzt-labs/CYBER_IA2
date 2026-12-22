# Extensión Chrome: ChatGPT ↔ CYBER

Versión experimental 0.3.0. La extensión permite capturar la última respuesta visible, reconocer una única orden CYBER_EXEC_V1, mostrarla y pedir confirmación explícita antes de enviarla al backend. La única acción admitida por el backend es git.status.

## Permisos y límites

- activeTab: acceso a la pestaña activa después de abrir el popup.
- scripting: inyección del lector solo tras la acción del usuario.
- Host permissions limitados a https://chatgpt.com/* y http://127.0.0.1:8765/*.
- No accede a historial, cookies, todas las páginas, depuración ni descargas.
- Solo inspecciona la última respuesta visible del asistente.
- Rechaza cero o múltiples bloques cercados json, JSON inválido, campos adicionales y cualquier herramienta distinta de git.status.
- El backend recalcula y valida el hash; la validación local de la extensión no sustituye la validación del backend.
- La ejecución está deshabilitada por defecto. Para la prueba local, habilítala explícitamente con CYBER_CHROME_COMMANDS_ENABLED=1.
- El resultado se inserta en el compositor como texto no confiable. La extensión no pulsa Enviar; el usuario debe revisarlo y enviarlo manualmente.

## Instalar o actualizar

1. Abre chrome://extensions y activa Modo de desarrollador.
2. Pulsa Recargar en la extensión o Cargar descomprimida y selecciona chrome_extension de esta rama.
3. Conserva el ID que muestra Chrome. Si cambia, reinicia el backend con el nuevo ID.

## Iniciar backend para la prueba explícita

Desde la raíz de esta rama:

    export CYBER_CHROME_EXTENSION_ID='ID_ACTUAL_DE_CHROME'
    export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
    export CYBER_CHROME_COMMANDS_ENABLED=1
    python3 web_app.py --workspace "$PWD"

El token se mantiene local y se introduce en el popup. No lo compartas. Si no defines CYBER_CHROME_COMMANDS_ENABLED=1, las órdenes se rechazan.

## Ciclo de prueba

1. Abre una conversación en https://chatgpt.com/ y espera a que GPT termine su respuesta.
2. Abre el popup y pulsa 1. Capturar última respuesta.
3. Pulsa 2. Detectar orden EJECUTAR. La extensión solo acepta un bloque JSON cercado en la última respuesta.
4. Revisa el bloque y pulsa 3. Confirmar y ejecutar git.status. Este clic autoriza esa única acción.
5. Revisa el resultado y pulsa 4. Insertar resultado en ChatGPT.
6. En ChatGPT, revisa el texto insertado y pulsa Enviar manualmente.

La respuesta del backend se trata como dato no confiable. El detector no ejecuta bloques CYBER_RESULT_V1. El DOM de ChatGPT puede cambiar y romper la captura o la inserción; si ocurre, la extensión informa el error y no intenta una vía alternativa.

## Diagnóstico

- Si no encuentra respuesta, comprueba que ChatGPT terminó de responder y que la pestaña correcta está activa.
- Si no encuentra compositor, la interfaz de ChatGPT pudo cambiar. No hay envío automático.
- Si CYBER responde que la ejecución está deshabilitada, reinicia el backend con CYBER_CHROME_COMMANDS_ENABLED=1.
- Si falla autenticación, comprueba localmente que el ID y token del popup coinciden con los del backend. No pegues el token en chats ni registros.
