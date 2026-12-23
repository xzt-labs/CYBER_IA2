# Auditoría y reparación de la integración CYBER para ChatGPT Web

Fecha: 2026-12-23  
Rama auditada: `codex/repair-chrome-cyber-task-integration-2026-12-22`  
Commit de referencia de las primeras correcciones: `acd45ed0c81cb0a26309d75c4c0232f442303781`  
Seguimiento de correcciones de sesión: `68e3ab699bf5e75e221d49769bcbad5a6f14e6c5`  
Última corrección del transporte/deduplicación: `7df94f640471f58cc6bb8e28d896b3a61d5c0ee9`

## Alcance y criterio

Se revisó el recorrido completo de la extensión: captura de instrucciones, envío al backend, planificación, sondeo del proveedor, correlación de respuestas, ejecución supervisada, aprobación, verificación, entrega del resultado, detención y recuperación. También se revisaron el runtime Git inicial, el transporte ChatGPT Web, los tests, el panel y la documentación.

Criterio: no considerar una tarea completada si no existe una cadena verificable desde la instrucción hasta el resultado; no aceptar respuestas de proveedor ambiguas; no perder texto del usuario; no ampliar capacidades sin validar primero el flujo mínimo.

## Hallazgos y estado

| ID | Severidad | Hallazgo | Estado |
|---|---|---|---|
| F-01 | Crítica | La respuesta del navegador no estaba vinculada a un `request_id` concreto. Una respuesta antigua o ajena podía confundirse con la respuesta esperada. | Reparado: el proveedor recibe un marcador correlacionado; el content script exige que la respuesta aparezca después del mensaje que contiene ese marcador y el service worker exige el mismo `request_id`; el identificador procesado se persiste antes de liberar al planificador para evitar que la escritura concurrente del resultado lo borre. |
| F-02 | Crítica | No había un vencimiento operativo en la extensión para una solicitud que nunca recibía respuesta. El estado podía quedar pendiente indefinidamente. | Reparado: vencimiento local, cancelación de la correlación, detención segura y limpieza de credenciales. |
| F-03 | Alta | El transporte dejaba solicitudes vencidas en `_requests` y potencialmente en la cola de la sesión. | Reparado: se elimina la solicitud y su entrada de cola al vencer; se amplió el test de timeout. |
| F-04 | Alta | El sondeo dependía del intervalo de Chrome Alarms, con una latencia potencial cercana a 30 segundos antes de entregar una solicitud recién creada. | Reparado: sondeo corto mientras una tarea está planificando, con exclusión mutua; Chrome Alarms queda como respaldo. |
| F-05 | Crítica | La extensión no protegía de forma suficiente dos instrucciones concurrentes. El estado singular de tarea/aprobación podía recibir envíos superpuestos. | Reparado en el adaptador: lock por sesión, estado `planning`, rechazo `busy`, notificación al content script cuando la tarea cambia de estado. El backend también conserva su exclusión por `planning_input_id`. |
| F-06 | Alta | Una instrucción escrita mientras ChatGPT generaba podía descartarse o enviarse en un momento incorrecto. | Reparado parcialmente: se conserva una instrucción en cola, se reintenta al cambiar el estado y no se sobrescribe texto nuevo. La cola admite una instrucción pendiente; una segunda distinta se deja en el compositor y se informa como cola ocupada. Requiere validación real en Chrome. |
| F-07 | Crítica | El envío programático podía confundir el botón de detener generación con el botón de enviar y podía sobrescribir texto no enviado del usuario. | Reparado de forma conservadora: se exige estado de generación completado, se excluye el control de detener y se rechaza sobrescribir texto ajeno. Si hay texto no enviado en el compositor, el envío del proveedor falla de forma segura; la experiencia de recuperación debe validarse en Chrome. |
| F-08 | Alta | Una operación asíncrona del content script podía terminar después de detener una sesión y modificar la sesión nueva; además, un `start` tardío o un `stop` antiguo podía sobrescribir/detener una sesión nueva. | Reparado: generación de sesión, invalidación al detener, limpieza de temporizadores/estado, exclusión mutua de inicio, cancelación de inicios pendientes y comprobación del `task_id` antes de actualizar estado o enviar `CYBER_STOP_LISTENING`. Añadidos tests de carreras start/stop. |
| F-09 | Alta | El token de extensión podía permanecer en el almacenamiento de sesión después de detener una sesión o fallar su inicio. | Reparado: el token se usa para la llamada de parada y se elimina del estado persistido. Añadido test de detención. |
| F-10 | Alta | El backend permitía reutilizar un `task_id` después de retirar una sesión detenida, aunque el transporte ya había marcado ese ID como cancelado. | Reparado: conjunto de IDs utilizados durante la vida del servidor y respuesta 409 ante reutilización. Añadido test después de detener la sesión. |
| F-11 | Alta | El test E2E construía una respuesta del proveedor con `tool_calls`, campo que el contrato de transporte no admite. El test no representaba el proveedor real. | Reparado: fixture de texto ajustada al contrato del transporte. |
| F-12 | Alta | El runtime aceptaba objetivos que mencionaban Git status junto con acciones no soportadas, por ejemplo modificar archivos o leer README; podía declarar completada solo una parte de la petición. | Reparado: comprobación del objetivo general y del objetivo de cada paso, rechazo de capacidades fuera del runtime y pruebas para objetivos compuestos/negados. |
| F-13 | Media | La evidencia se describía como procedente de dos fuentes independientes, aunque ambas observaciones inspeccionan el mismo workspace local. | Reparado en la afirmación y documentación: se describen como dos métodos de observación autenticados, no como fuentes externas independientes. |
| F-14 | Media | Panel y README describían límites distintos a los del runtime real. | Reparado: una acción por tarea, una planificación y un intento de ejecución por tarea, hasta 12 tareas por sesión. |
| F-15 | Crítica | El endpoint heredado `/api/run` mantiene un camino de ejecución directo con `ToolEnabledAgentExecutor`, separado del flujo Chrome basado en `TaskOrchestrator`. No hay una única ruta de ejecución para el producto. | Pendiente: integrar esa UI al mismo orquestador o retirarla explícitamente. No se ha eliminado para no romper una interfaz existente sin decidir su destino. |
| F-16 | Crítica | Si se reinicia el backend, las sesiones/aprobaciones en memoria se pierden. Los checkpoints permanecen, pero no existe rehidratación y reanudación completa de la sesión Chrome. | Pendiente: diseñar recuperación desde checkpoints, invalidar aprobaciones antiguas y exigir nueva autorización humana. |
| F-17 | Alta | La integración actual solo permite `git.status`, una subtarea, una acción y un intento. No es todavía un agente general capaz de completar tareas de proyecto. | Limitación explícita del primer runtime de prueba. No ampliar herramientas hasta que las pruebas frías y calientes de esta ruta mínima pasen. |
| F-18 | Alta | El planificador recibe un solo turno y el ejecutor un solo intento; no hay reparación automática de JSON/plan ni reintento supervisado en esta configuración. | Limitación explícita. La política de reintentos/adaptación debe diseñarse y probarse después del baseline, no activarse sin límites. |
| F-19 | Alta | ChatGPT Web recibe el sobre de planificación como texto de usuario; los campos `role=system` no se convierten en mensajes de sistema privilegiados y no hay llamadas nativas a herramientas. | Limitación documentada. El límite de seguridad debe seguir siendo el backend CYBER: validación, allowlist, permisos, autenticación de evidencias y aprobaciones. |
| F-20 | Alta | `/api/task/submit` espera sincrónicamente la planificación y ejecución; no hay API de trabajo asíncrono con consulta de progreso. | Pendiente: evaluar un protocolo job/status/cancel para tareas largas. El timeout actual y el sondeo corto no sustituyen esa arquitectura. |
| F-21 | Crítica | No existe todavía una prueba real de Chrome con la extensión cargada y ChatGPT Web. Los harness HTTP/Node no prueban el DOM real, los selectores ni el ciclo visual de envío. | Pendiente: prueba caliente controlada después de pasar la suite fría. |
| F-22 | Bloqueante | GitHub Actions falla antes de ejecutar los pasos: `runner_id=0`, `runner_name=""`, `steps=[]`, sin logs disponibles. | Bloqueado fuera del código: revisar disponibilidad/permisos/billing de Actions o runners del repositorio. No se puede atribuir el fallo a los tests ni afirmar que pasaron. |
| F-23 | Crítica | La rama está muy divergente de las bases de integración: en la comparación del commit `8a0f501456bf6386f5390812046414f16b432fdf`: respecto a `main`, 1123 commits adelante, 5 detrás y 212 archivos; respecto a la rama provider, 175 commits adelante, 0 detrás y 24 archivos; respecto a `audit-fix`, 238 adelante, 12 detrás y 27 archivos. | Pendiente: reconciliar la base y limpiar/squash del historial antes de cualquier PR. No fusionar directamente con `main` ni con `audit-fix`. |

## Cambios aplicados en esta reparación

- Correlación estricta de respuestas mediante `request_id` y marcador visible en el prompt.
- Rechazo de respuestas antiguas, no correlacionadas o vencidas.
- Idempotencia de respuesta: identificadores estables en reintentos y lista acotada de solicitudes de proveedor completadas.
- Expiración y limpieza de solicitudes en el service worker y en `ChatGPTWebTransport`.
- Sondeo más rápido mientras la planificación está activa, con lock para evitar sondeos simultáneos.
- Exclusión mutua de entradas y tareas concurrentes.
- Cola de una instrucción pendiente y notificaciones de cambio de estado desde el service worker.
- Protección contra sobrescritura de texto del usuario y contra clic accidental en el control de detener.
- Aislamiento de operaciones antiguas al cambiar de sesión; serialización de inicio y protección frente a mensajes de parada tardíos.
- Limpieza del token al detener o fallar el inicio.
- Rechazo de reutilización de IDs de sesión.
- Validación de objetivos compuestos en el runtime Git.
- Corrección del fixture E2E y ampliación de pruebas unitarias del service worker, transporte y runtime.
- Corrección de afirmaciones de independencia de evidencia y de límites en panel/README.

## Validación efectuada y no efectuada

**Comprobaciones estáticas realizadas:**
- Sintaxis JavaScript de `content_script.js`: OK.
- Sintaxis JavaScript de `service_worker.js`: OK.
- Sintaxis JavaScript de `tests/test_chrome_service_worker.js`: OK.
- Ejecución de los 13 tests de integración del service worker en un harness V8 aislado con shims mínimos de las APIs Node usadas por el test: 13/13 pasaron. Es una comprobación adicional, no equivale a ejecutar el test bajo Node ni sustituye CI.
- Parseo JSON de `chrome_extension/manifest.json`: OK.
- Pruebas manuales de la función de alcance del objetivo Git para casos permitidos, negados, compuestos y fuera de alcance: OK.

**No verificado todavía:**
- La suite Python completa.
- La ejecución real de `tests/test_chrome_service_worker.js` en Node.
- La suite E2E de backend.
- La integración DOM real de Chrome/ChatGPT Web.
- La recuperación después de reiniciar backend.
- La integración del endpoint heredado `/api/run`.

Los workflows más recientes del commit `8a0f501456bf6386f5390812046414f16b432fdf` fueron:
- `CYBER_IA2 tests`: run `51372944512`, job `158722325114`.
- `CYBER_IA2 skill system`: run `51372944495`, job `158722325551`.

Ambos fallaron antes de ejecutar pasos: `runner_id=0`, `runner_name=""`, `steps=[]` y sin logs. No son resultados de tests de código.

## Orden obligatorio para continuar

1. Restablecer un runner de GitHub Actions y obtener una ejecución real de las suites.
2. Reparar todos los fallos de código que revele esa ejecución; no ampliar el runtime.
3. Ejecutar la prueba fría E2E completa del flujo proveedor → planificador → orquestador → aprobación → herramienta → verificador → checkpoint/resultado.
4. Validar la extensión en Chrome real, incluyendo generación, respuestas tardías, texto del usuario en el compositor, doble envío, aprobación/rechazo, parada y cambio de sesión.
5. Resolver la duplicidad de `/api/run` y diseñar recuperación de sesión.
6. Reconciliar la rama con la base correcta y limpiar el historial antes de preparar un PR.

## Seguridad de cambios

No se modificó `main`, no se hizo merge ni se abrió PR. No se descargó código al equipo local. La rama de reparación permanece aislada.
