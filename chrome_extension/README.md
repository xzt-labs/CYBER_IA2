# Extensión Chrome: CYBER para ChatGPT

Versión experimental 0.6.0. Usa un panel lateral persistente para mantener la escucha aunque el panel se cierre. No utiliza la API de OpenAI ni requiere una API key: trabaja sobre la conversación visible de ChatGPT Web.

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
- Las respuestas capturadas se vinculan al `request_id` del proveedor y al mensaje de usuario que contiene ese identificador; respuestas anteriores, ajenas o vencidas se rechazan. Los identificadores de respuesta se conservan durante reintentos para evitar duplicados.
- Los pasos que invoquen herramientas aparecen en el panel lateral y quedan bloqueados hasta que el usuario los autoriza.
- Tras la autorización, CYBER ejecuta el paso mediante su orquestador, ejecutor por rol y ToolRuntime; el resultado verificado vuelve a ChatGPT.

### Autónomo
- Comparte el mismo contrato y protocolo.
- Las instrucciones válidas se envían a TaskPlanner y TaskOrchestrator de CYBER.
- El núcleo vuelve a comprobar el contrato, allowlist, presupuesto y verificación antes de finalizar.
- Los resultados se devuelven a ChatGPT como datos no confiables.
- La sesión se detiene con el botón del panel, al cerrar la pestaña o al agotar los límites.

## Contrato y política inicial

El endpoint local `POST /api/session` crea un contrato versionado `CYBER_GPT_SESSION_V1` con:
- Objetivo y `task_id`.
- Roles de ChatGPT, CYBER y usuario.
- Capacidades y protocolo de solicitud.
- Política del modo, límites y formato de respuesta.
- Estado y requisito de evidencia.

**Política inicial estricta:** solo `git.status` sin argumentos y de lectura; una acción por tarea, una planificación por tarea y un máximo de 12 tareas por sesión. No están habilitados shell, escritura de archivos, red, instalación de paquetes ni control general del navegador. La lista permitida está fijada en el backend; el contrato que recibe GPT no puede ampliarla.

En modo supervisado, el backend exige aprobación humana antes de ejecutar cada paso que invoque herramientas, mediante `POST /api/task/approve`. Rechazar un paso cancela el checkpoint de esa tarea y permite iniciar otra. Si la verificación bloquea una tarea sin dejar una aprobación pendiente, se puede enviar una nueva instrucción únicamente porque la allowlist actual es de solo lectura. En modo autónomo, el núcleo puede ejecutar esos pasos sin aprobación humana, pero mantiene exactamente la misma allowlist, presupuestos, checkpoints y verificación. Ambos modos requieren `CYBER_CHROME_TASKS_ENABLED=1` y una fábrica runtime local válida.

ChatGPT Web no emite órdenes de herramientas ni marcadores de ejecución. Responde únicamente a solicitudes estructuradas del proveedor `CYBER_MODEL_EXCHANGE_V1`. La extensión transporta la respuesta al backend; TaskPlanner valida el plan y TaskOrchestrator decide si puede ejecutarse.

## Transporte de proveedor ChatGPT Web (experimental)

El backend incorpora un canal autenticado de solicitud/respuesta para el contrato neutral `ModelGateway`:

- CYBER encola una petición ligada a un `task_id` y un `request_id` únicos.
- La extensión consulta las solicitudes pendientes mediante `/api/model/poll`, envía el sobre al compositor de ChatGPT y captura la respuesta terminada.
- La extensión devuelve la respuesta a `/api/model/respond` con ambos identificadores. El backend rechaza respuestas duplicadas, no solicitadas, de otra tarea o recibidas después de detener la sesión.
- Detener la sesión cancela y despierta las peticiones que estén esperando. El intercambio tiene timeout y presupuesto por tarea.
- El sondeo usa Chrome Alarms (intervalo mínimo de 30 segundos en las versiones compatibles); no requiere permisos de host adicionales. Cada solicitud tiene un vencimiento local; si no llega una respuesta correlacionada, la sesión se detiene para evitar reutilizar una respuesta tardía.

La composición local puede obtener un gateway ligado a una sesión con `server.chatgpt_web_transport.gateway_for_task(task_id)`. Este adaptador es de texto únicamente: rechaza herramientas nativas y opciones de muestreo que la interfaz web no puede garantizar. La respuesta vuelve como texto del proveedor y debe pasar por el núcleo y sus políticas.

**Flujo de ejecución actual:** una entrada `CYBER:` se registra en la sesión y la extensión la envía a `POST /api/task/submit`. El backend no ejecuta un plan por su cuenta: crea un `ChromeTaskService` mediante la fábrica local configurada. Ese servicio usa:

1. `ChatGPTWebGateway` como adaptador de planificación, solo texto y sin herramientas nativas.
2. `TaskPlanner` para generar y validar el plan contra la allowlist de la sesión.
3. `TaskOrchestrator` para crear la tarea, conservar checkpoints y ejecutar pasos secuenciales.
4. `RoleBasedStepExecutor` para dirigir cada paso al ejecutor CYBER configurado.
5. `SupervisedStepExecutor` y un verificador independiente para comprobar aceptación y evidencia.
6. `ToolRuntime` de CYBER para ejecutar las herramientas autorizadas.

En modo supervisado, cada paso que invoque herramientas queda bloqueado hasta recibir autorización humana mediante `POST /api/task/approve`. El modo autónomo omite esa aprobación humana, pero mantiene la allowlist, los presupuestos y la verificación. La extensión solo transporta solicitudes y respuestas del proveedor; no interpreta una respuesta del modelo como autorización ni ejecuta herramientas directamente.

**Configuración obligatoria del runtime local:** la ejecución permanece desactivada si falta cualquiera de estos requisitos:

- `CYBER_CHROME_TASKS_ENABLED=1`.
- `CYBER_CHROME_TASK_RUNTIME_FACTORY=modulo:funcion`, apuntando a una fábrica Python local.
- La fábrica debe devolver una instancia de `ChromeTaskService`, con ejecutores por rol y un verificador que implemente `verify(result)` y exija al menos dos fuentes independientes.
- La allowlist entregada a la fábrica procede del contrato de sesión; la fábrica no puede ampliarla.

La fábrica integrada por defecto es `chrome_task_runtime:build_chrome_task_service`. Solo admite objetivos de inspección del estado Git y la herramienta `git.status`: ejecuta una observación mediante ToolRuntime y la contrasta con una segunda inspección Git CLI de solo lectura; `IndependentEvidenceVerifier` autentica ambas rutas antes de aceptar el paso. Son dos métodos de observación del mismo workspace local, no dos fuentes externas independientes; no se debe presentar esta prueba como corroboración externa. Cada tarea admite como máximo una subtarea y una llamada a herramienta. Los objetivos que requieran modificar archivos, ejecutar comandos generales, red u otras capacidades se bloquean, no se declaran completados. La fábrica recibe `planner_gateway`, `workspace`, `session_task_id`, `mode`, `allowed_tools`, `checkpoint_root` y `ledger_path`. Puedes sustituirla mediante `CYBER_CHROME_TASK_RUNTIME_FACTORY=modulo:funcion`, pero la nueva fábrica debe devolver `ChromeTaskService` y aportar un autenticador real con al menos dos grupos de evidencia autenticados. No se permite ampliar la allowlist sin un autenticador específico y pruebas frías nuevas.

## Pruebas en frío antes de instalar

La CI ejecuta estas capas por separado:

- `test_chrome_task_service.py`: planificación, orquestación, aprobación, rechazo y cancelación.
- `test_chrome_task_runtime.py`: ejecución Git de solo lectura, autenticación de evidencias, detección de cambios entre observación y verificación, y rechazo de objetivos fuera de alcance.
- `test_chrome_task_e2e.py`: recorrido HTTP completo desde la entrada del proveedor ChatGPT Web hasta TaskPlanner, TaskOrchestrator, aprobación, ToolRuntime, verificador y checkpoint.
- `test_chrome_service_worker.js`: mensajes de la extensión, correlación de tareas, aprobación/rechazo y filtrado de datos privados.
- Pruebas generales de backend, sintaxis JavaScript y manifiesto.

Estas pruebas son frías y no requieren instalar la extensión ni ejecutar modelos locales. Las pruebas HTTP y el harness Node simulan el transporte del navegador; **no sustituyen todavía una prueba visual en Chrome real**. No considero la integración validada hasta que la CI complete todos los pasos y, después, se supere una prueba controlada en Chrome.

## Instalar o actualizar

1. Abre `chrome://extensions` y activa **Modo de desarrollador**.
2. Pulsa **Cargar descomprimida** o **Recargar** y selecciona la carpeta `chrome_extension` de esta rama.
3. Abre ChatGPT en `https://chatgpt.com/`.
4. Pulsa el icono de CYBER para ChatGPT para abrir el panel lateral.
5. El panel lateral requiere Chrome 116 o posterior.

## Iniciar el backend

Desde la raíz del repositorio:

```bash
export CYBER_CHROME_EXTENSION_ID='ID_ACTUAL_DE_CHROME'
export CYBER_CHROME_EXTENSION_TOKEN="$(openssl rand -hex 32)"
export CYBER_CHROME_TASKS_ENABLED=1
export CYBER_CHROME_TASK_RUNTIME_FACTORY='chrome_task_runtime:build_chrome_task_service'
python3 web_app.py --workspace "$PWD"
```

Introduce el token en el panel lateral al iniciar una sesión. El token se conserva solo en `chrome.storage.session` durante la sesión del navegador; no se escribe en el almacenamiento local persistente de la extensión. No lo compartas.

El servidor escucha únicamente en `127.0.0.1:8765`. Las rutas de sesión, proveedor y tareas validan origen de extensión, ID y token. El servidor necesita reiniciarse con el ID que muestra Chrome si ese ID cambia.

## Escucha y envío

- El lector se ejecuta en la pestaña ChatGPT mientras esa pestaña permanece abierta.
- Para activar CYBER, envía el mensaje independiente `NEXUS-7 ACTIVAR CYBER`. Después, dirige cada instrucción a CYBER con el prefijo `CYBER:`, por ejemplo: `CYBER: comprueba el estado del repositorio`. No detengas ni reinicies la sesión.
- Los mensajes normales sin el prefijo `CYBER:` se ignoran. Las instrucciones CYBER se registran con el `task_id` activo; la allowlist y los límites del contrato no cambian.
- La activación se reinicia al detener la sesión, cerrar la pestaña o cambiar de conversación.
- El panel lateral puede cerrarse sin detener la escucha.
- Cerrar la pestaña de ChatGPT detiene la sesión.
- El lector espera a que la última respuesta visible permanezca estable y, además, exige una señal positiva de interfaz inactiva (control de envío visible) antes de procesarla.
- Mientras aparece el control de detener generación, el lector no captura ni procesa el contenido.
- Si el usuario pulsa detener generación o Escape, la respuesta parcial se descarta, pero la sesión CYBER permanece activa. Una nueva instrucción enviada en el chat reactiva la escucha de respuestas.
- Si los selectores de estado de ChatGPT cambian, el lector no adivina: deja la respuesta sin procesar hasta adaptar y probar el detector.
- En el ciclo de sesión, el puente inserta y envía el contrato inicial y los resultados de CYBER para que GPT pueda continuar.
- El envío automático está limitado al contrato y a las solicitudes/respuestas del proveedor. No se habilita el envío automático de mensajes arbitrarios del usuario.
- El DOM de ChatGPT puede cambiar; si los selectores dejan de funcionar, el puente puede fallar y debe detenerse, no intentar métodos alternativos.

## Seguridad y límites conocidos

- ChatGPT Web recibe el sobre de planificación como un mensaje visible de usuario. Los campos `role=system` del sobre no se convierten en mensajes de sistema privilegiados de la plataforma. El adaptador no ofrece llamadas nativas a herramientas; la seguridad depende de la validación del plan, allowlists, aprobaciones y verificaciones del backend CYBER.
- El planificador permite un único turno y el runtime experimental un único intento de ejecución por tarea. No hay reparación automática de un plan malformado ni reintentos del ejecutor en esta configuración; el fallo debe bloquear la tarea.
- El endpoint local heredado `/api/run` todavía utiliza un ejecutor directo distinto del flujo Chrome con `TaskOrchestrator`. No debe confundirse con la ruta oficial de la extensión; esta duplicidad debe resolverse antes de considerar un producto unificado.
- `/api/task/submit` espera sincrónicamente la planificación y ejecución. Todavía no existe una API de trabajo asíncrono con consulta de progreso/estado; esto limita la robustez para operaciones largas.
- Los resultados de CYBER y el contenido de la conversación se tratan como datos no confiables.
- El backend vuelve a validar cada orden; la validación del navegador no es suficiente por sí sola.
- La sesión activa y las aprobaciones pendientes residen en memoria del backend; reiniciarlo invalida esas sesiones y aprobaciones. Los checkpoints se conservan para auditoría, pero la reanudación de una sesión Chrome después de reiniciar el backend todavía no está integrada. Un paso marcado como in-flight no se repite automáticamente.
- El estado y el token de la extensión usan almacenamiento de sesión de Chrome, no almacenamiento permanente.
- El runtime inicial permite 1 acción por tarea y hasta 12 tareas por sesión. Cada tarea usa como máximo 1 turno de planificación de ChatGPT.
- El botón **Detener sesión** bloquea nuevas acciones y desactiva la escucha.
- La primera versión no concede capacidades de escritura, terminal ni red.
- Esto es una integración experimental; la prueba fría de extremo a extremo no sustituye la prueba real en Chrome; no debe considerarse operativa hasta superar ambas.

## Diagnóstico

- Si no aparece el panel, recarga la extensión y vuelve a abrirlo.
- Si no se conecta con CYBER, comprueba que el backend está activo, que el ID coincide y que el token es el mismo. Si la tarea se bloquea por runtime no configurado, revisa la fábrica y el verificador local.
- Si no detecta una respuesta, comprueba que ChatGPT terminó de generar y que la pestaña correcta está activa.
- Si no encuentra el compositor o el botón Enviar, la interfaz de ChatGPT puede haber cambiado.
- Si CYBER rechaza una orden, revisa el modo, la sesión activa y el contrato. No amplíes la allowlist para resolver un rechazo.
