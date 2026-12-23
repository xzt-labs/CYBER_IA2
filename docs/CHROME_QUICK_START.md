# Inicio rápido: CYBER para Chrome

Este iniciador reduce el uso cotidiano a un acceso directo de escritorio. Mantiene el backend local en `127.0.0.1:8765`, abre ChatGPT y ofrece comandos para detener y consultar el servicio.

## Requisitos

- Ubuntu/Linux con Chrome 116 o posterior.
- Python 3 y el entorno virtual del proyecto (si existe, se reutiliza).
- Worktree de esta rama con `web_app.py` y `chrome_extension/`.
- No necesita una clave API de OpenAI: el proveedor de esta integración es ChatGPT Web.

## Primera instalación (una sola vez)

1. En Chrome abre `chrome://extensions`.
2. Activa **Modo de desarrollador**.
3. Pulsa **Cargar descomprimida** y selecciona la carpeta `chrome_extension` de este worktree.
4. Copia el ID de 32 letras que Chrome muestra en la tarjeta de CYBER.
5. Desde la raíz del repositorio ejecuta:

   ```bash
   bash scripts/cyber-chrome.sh setup
   ```

6. Pega el ID cuando lo solicite. El asistente genera un token local, lo guarda con permisos `600` fuera del repositorio y crea el acceso directo **Iniciar CYBER para Chrome** en el menú de aplicaciones.
7. Copia el token mostrado por el asistente. En el panel lateral de CYBER, pégalo en **Token local de CYBER** al iniciar la primera sesión.

El ID y el token no se escriben en Git ni en el directorio del proyecto. No compartas el token.

## Uso diario

- Abre **Iniciar CYBER para Chrome** desde el menú de aplicaciones; o ejecuta `bash scripts/cyber-chrome.sh start`.
- El iniciador levanta el backend, espera a que `/api/status` responda y abre `https://chatgpt.com/`.
- Pulsa el icono de CYBER en Chrome para abrir el panel lateral. Si Chrome no muestra el icono, abre el menú de extensiones y fija CYBER.
- Si el panel solicita el token (por ejemplo, después de reiniciar Chrome), pégalo desde tu gestor local seguro o vuelve a ejecutar `bash scripts/cyber-chrome.sh show-token` solo si esa operación está disponible en una futura versión. No se almacena el token de forma persistente dentro de la extensión.
- Completa el objetivo y pulsa **Iniciar sesión y enviar contrato a ChatGPT**.
- Para activar el protocolo en la conversación, envía `NEXUS-7 ACTIVAR CYBER` como mensaje independiente. Después, las instrucciones para CYBER deben comenzar con `CYBER:`.

## Control desde terminal

```bash
bash scripts/cyber-chrome.sh status
bash scripts/cyber-chrome.sh stop
bash scripts/cyber-chrome.sh start
```

Los registros y el estado del proceso se guardan en `~/.local/state/cyber_ia2/chrome_gpt/`. La configuración privada está en `~/.config/cyber_ia2/chrome.env`.

## Seguridad y límites

- El backend escucha solo en loopback; no se expone a la red local.
- El acceso directo no omite la activación, el contrato, las aprobaciones ni la verificación de CYBER.
- La extensión debe instalarse/actualizarse manualmente desde `chrome://extensions`; Chrome no permite que un script ordinario instale silenciosamente una extensión desempaquetada.
- El modo inicial sigue limitado a `git.status` de solo lectura. No habilita shell, escritura de archivos ni herramientas de red.
- Detener el backend invalida las sesiones en memoria. No se reanuda automáticamente una sesión tras reiniciar el servicio.
- El iniciador no prueba por sí mismo la integración DOM; la primera sesión real sigue siendo una validación controlada.

## Diagnóstico

- `status` indica si el backend responde.
- Si el backend no inicia, consulta `~/.local/state/cyber_ia2/chrome_gpt/server.log`.
- Si la extensión no conecta, verifica que el ID de Chrome coincide con el guardado por `setup` y que el backend está activo.
