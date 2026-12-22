# Extensión Chrome: CYBER Bridge for ChatGPT

Versión experimental 0.5.0. Usa un panel lateral persistente para mantener la escucha aunque el panel se cierre. No utiliza la API de OpenAI ni requiere una API key: trabaja sobre la conversación visible de ChatGPT Web.

## Modos

### Supervisado
- CYBER envía a ChatGPT el contrato inicial de sesión.
- El lector solo entrega respuestas cuando el DOM confirma un estado de generación completada; una pausa de mutaciones no se considera finalización.
- La sesión comienza desactivada. Para habilitar la escucha de órdenes CYBER, el usuario debe enviar exactamente `NEXUS-7 ACTIVAR CYBER` como mensaje independiente.
- Tras la activación, solo se registran mensajes nuevos que comiencen con `CYBER:`; el resto de la conversación se ignora. El prefijo se elimina antes de registrar la instrucción en la sesión CYBER existente.
- La activación y las instrucciones se deduplican por nodo de mensaje de la conversación y por identificador de entrada; la activación no amplía permisos ni reinicia el contrato.
- Las respuestas del asistente solo entran al protocolo cuando existe una instrucción CYBER pendiente. Las respuestas a conversación normal se muestran en el panel, pero no pueden disparar herramientas ni continuaciones automáticas. Si el usuario intercala un mensaje normal mientras espera una respuesta CYBER, esa respuesta pendiente se invalida.
- ChatGPT ve los mensajes en la conversación normal y produce la respuesta visible. El endpoint de entrada del backend registra el texto y su identificador; no debe confundirse ese registro con la ejecución de una tarea autónoma de CYBER.
- ChatGPT reevalúa la tarea con el nuevo contexto y CYBER sigue validando cualquier acción contra la política vigente.
- Si el estado de ChatGPT no puede identificarse, el lector falla de forma cerrada y no procesa el texto.
- Las respuestas capturadas llevan un identificador único para impedir que una misma respuesta active dos veces el ciclo.
- La orden aparece en el panel lateral.
- CYBER no ejecuta hasta que el usuario pulsa **Autorizar y ejecutar esta acción**.
- El resultado se devuelve a ChatGPT y se envía para continuar el ciclo.

### Autónomo
- Comparte el mismo contrato y protocolo.
- Las órdenes válidas se envían automáticamente a CYBER.
- El backend vuelve a comprobar la sesión y la política antes de ejecutar.
- Los resultados se devuelven y se envían automáticamente a ChatGPT.
- La sesión se detiene con el botón del panel, al cerrar la pestaña o al agotar los límites.

## Contrato y política inicial

El endpoint local `POST /api/session` crea un contrato versionado `CYBER_GPT_SESSION_V1` con:
- Objetivo y `task_id`.
- Roles de ChatGPT, CYBER y usuario.
- Capacidades y protocolo de solicitud.
- Política del modo, límites y formato de respuesta.
- Estado y requisito de evidencia.

**Política inicial estricta:** solo `git.status` sin argumentos, lectura, máximo 12 acciones y 12 turnos de ChatGPT por sesión. No están habilitados shell, escritura de archivos, red, instalación de paquetes ni control general del navegador. La lista permitida está fijada en el backend; el contrato que recibe GPT no puede ampliarla.

En modo supervisado, el backend registra la autorización humana mediante `POST /api/session/approve` y exige esa aprobación antes de aceptar `POST /api/command`. En modo autónomo, el backend acepta órdenes solo para una sesión autónoma activa. Ambos modos requieren además `CYBER_CHROME_COMMANDS_ENABLED=1`.

GPT debe terminar su respuesta final con el marcador literal `<<<CYBER_DONE_V1>>>`. Solo una respuesta que haya alcanzado el estado de generación completada puede activar el protocolo. Si una respuesta completa no incluye el marcador ni una solicitud de herramienta, el puente solicita continuar, con un límite de 12 turnos. Una cancelación no activa continuaciones.

## Protocolo de acción

Cuando GPT necesite `git.status`, debe emitir exactamente un lanzador:

`<<<CYBER_EXECUTE_V1>>>`

seguido de un único bloque JSON:

```json
{
  "protocolo": "CYBER_EXEC_V1",
  "disparador": "EJECUTAR",
  "task_id": "task-id-del-contrato",
  "action_id": "action-id-unico",
  "accion": {
    "herramienta": "git.status",
    "argumentos": {}
  }
}
```

GPT no incluye `payload_hash`; la extensión lo calcula y CYBER lo verifica. Cada `action_id` debe ser único dentro de la tarea. Cualquier herramienta, argumento, campo o identificador fuera del contrato se rechaza.

## Transporte de proveedor ChatGPT Web (experimental)

El backend incorpora un canal autenticado de solicitud/respuesta para el contrato neutral `ModelGateway`:

- CYBER encola una petición ligada a un `task_id` y un `request_id` únicos.
- La extensión consulta las solicitudes pendientes mediante `/api/model/poll`, envía el sobre al compositor de ChatGPT y captura la respuesta terminada.
- La extensión devuelve la respuesta a `/api/model/respond` con ambos identificadores. El backend rechaza respuestas duplicadas, no solicitadas, de otra tarea o recibidas después de detener la sesión.
- Detener la sesión cancela y despierta las peticiones que estén esperando. El intercambio tiene timeout y presupuesto por tarea.
- El sondeo usa Chrome Alarms (intervalo mínimo de 30 segundos en las versiones compatibles); no requiere permisos de host adicionales.

La composición local puede obtener un gateway ligado a una sesión con `server.chatgpt_web_transport.gateway_for_task(task_id)`. Este adaptador es de texto únicamente: rechaza herramientas nativas y opciones de muestreo que la interfaz web no puede garantizar. La respuesta vuelve como texto del proveedor y debe pasar por el núcleo y sus políticas.

**Modo actual:** una entrada `CYBER:` se intercepta en el compositor antes de enviarse como mensaje normal a ChatGPT; solo se acepta cuando la generación anterior terminó y la interfaz está en estado inactivo reconocido. La extensión la envía a `/api/model/plan`, que construye `TaskPlanner` con el gateway de la sesión y un allowlist vacío. El plan debe pasar `validate_plan` y `to_task_steps`; se guardan el plan y sus pasos y se muestran en el panel, pero `execution_started` permanece en `false`. Se limita a 12 subtareas, un turno de planificación, cero llamadas a herramientas y un presupuesto máximo de 300 segundos por paso. Una petición de herramientas, investigación externa o un plan inválido queda bloqueado; no se activa ningún ejecutor.

**Límite actual:** la integración alcanza `TaskPlanner` en modo exclusivamente de planificación. No conecta todavía `TaskOrchestrator`, ejecutores por rol, investigador ni verificador independiente. Por tanto, Chrome puede solicitar y recibir un plan validado, pero todavía no ejecuta tareas del núcleo CYBER. Esa integración requiere una etapa separada y pruebas propias.

## Instalar o actualizar

1. Abre `chrome://extensions` y activa **Modo de desarrollador**.
2. Pulsa **Cargar descomprimida** o **Recargar** y selecciona la carpeta `chrome_extension` de esta rama.
3. Abre ChatGPT en `https://chatgpt.com/`.
4. Pulsa el icono de CYBER Bridge para abrir el panel lateral.
5. El panel lateral requiere Chrome 116 o posterior.

## Iniciar el backend

Desde la raíz del repositorio:

```bash
export CYBER_CHROME_EXTENSION_ID='ID_ACTUAL_DE_CHROME'
export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
export CYBER_CHROME_COMMANDS_ENABLED=1
python3 web_app.py --workspace "$PWD"
```

Introduce el token en el panel lateral al iniciar una sesión. El token se conserva solo en `chrome.storage.session` durante la sesión del navegador; no se escribe en el almacenamiento local persistente de la extensión. No lo compartas.

El servidor escucha únicamente en `127.0.0.1:8765`. Las rutas de sesión y comandos validan origen de extensión, ID y token. El servidor necesita reiniciarse con el ID que muestra Chrome si ese ID cambia.

## Escucha y envío

- El lector se ejecuta en la pestaña ChatGPT mientras esa pestaña permanece abierta.
- Para activar CYBER, envía el mensaje independiente `NEXUS-7 ACTIVAR CYBER`. Después, dirige cada instrucción al Bridge con el prefijo `CYBER:`, por ejemplo: `CYBER: comprueba el estado del repositorio`. No detengas ni reinicies el Bridge.
- Los mensajes normales sin el prefijo `CYBER:` se ignoran. Las instrucciones CYBER se registran con el `task_id` activo; la allowlist y los límites del contrato no cambian.
- La activación se reinicia al detener la sesión, cerrar la pestaña o cambiar de conversación.
- El panel lateral puede cerrarse sin detener la escucha.
- Cerrar la pestaña de ChatGPT detiene la sesión.
- El lector espera a que la última respuesta visible permanezca estable y, además, exige una señal positiva de interfaz inactiva (control de envío visible) antes de procesarla.
- Mientras aparece el control de detener generación, el lector no captura ni procesa el contenido.
- Si el usuario pulsa detener generación o Escape, la respuesta parcial se descarta, pero la sesión CYBER permanece activa. Una nueva instrucción enviada en el chat reactiva la escucha de respuestas.
- Si los selectores de estado de ChatGPT cambian, el lector no adivina: deja la respuesta sin procesar hasta adaptar y probar el detector.
- En el ciclo de sesión, el puente inserta y envía el contrato inicial y los resultados de CYBER para que GPT pueda continuar.
- El envío automático está limitado a esos mensajes de sesión. No se habilita el envío automático de mensajes arbitrarios del usuario.
- El DOM de ChatGPT puede cambiar; si los selectores dejan de funcionar, el puente puede fallar y debe detenerse, no intentar métodos alternativos.

## Seguridad y límites conocidos

- Los resultados de CYBER y el contenido de la conversación se tratan como datos no confiables.
- El backend vuelve a validar cada orden; la validación del navegador no es suficiente por sí sola.
- La sesión y su política residen en memoria del backend; reiniciar el backend invalida las sesiones anteriores.
- El estado y el token de la extensión usan almacenamiento de sesión de Chrome, no almacenamiento permanente.
- El límite de acciones es 12 por tarea. El límite de turnos de ChatGPT también es 12.
- El botón **Detener sesión inmediatamente** bloquea nuevas acciones y desactiva la escucha.
- La primera versión no concede capacidades de escritura, terminal ni red.
- Esto es una integración experimental; todavía requiere pruebas reales en Chrome antes de considerarse operativa.

## Diagnóstico

- Si no aparece el panel, recarga la extensión y vuelve a abrirlo.
- Si no se conecta con CYBER, comprueba que el backend está activo, que el ID coincide y que el token es el mismo.
- Si no detecta una respuesta, comprueba que ChatGPT terminó de generar y que la pestaña correcta está activa.
- Si no encuentra el compositor o el botón Enviar, la interfaz de ChatGPT puede haber cambiado.
- Si CYBER rechaza una orden, revisa el modo, la sesión activa y el contrato. No amplíes la allowlist para resolver un rechazo.
