# Recuperación del controlador autónomo

## Estado persistido

`AutonomousTaskController` mantiene un checkpoint separado del checkpoint de cada tarea/iteración. Se conserva:

- Identidad y objetivo del proceso autónomo.
- Contexto base y contexto acumulado de replanificación (con redacción de secretos).
- Iteración actual, historial de iteraciones e investigaciones.
- Huellas de planes ya intentados para impedir repeticiones después de reiniciar.
- Presupuesto acumulado de invocaciones de ejecutores y tiempo de ejecución contabilizado.
- Fase del controlador y, durante ejecución, el ID de la tarea activa.

Los checkpoints usan el formato íntegro de `recovery_checkpoint` y se guardan bajo `<checkpoint_root>/autonomous_controller/`, separados de los checkpoints de tareas.

## Reanudación

En un límite seguro entre iteraciones:

```python
result = controller.resume("task-id")
```

El controlador restaura el contexto, las investigaciones, los planes vistos y el presupuesto de invocaciones. No vuelve a ejecutar iteraciones ya terminadas.

Una interrupción durante planificación puede repetir la generación de texto: el planificador no dispone de herramientas y no realiza efectos externos.

## Adopción de una tarea hija ya confirmada

Si el checkpoint exterior conserva `phase=executing`, `resume()` inspecciona
el checkpoint de la tarea hija activa. Solo adopta automáticamente el resultado
cuando el checkpoint interno está íntegro y terminal `completed`, sin paso en
vuelo, y sus bindings coinciden con el padre, la iteración, el objetivo y el
fingerprint SHA-256 del plan.

Además, cada paso debe figurar como completado, tener aceptación supervisada
`passed`, historial de intentos coherente y verificación independiente final
`verified`. El controlador reconstruye el registro de iteración, suma al
presupuesto cada invocación reflejada en el historial de intentos y persiste un
checkpoint exterior terminal. El fingerprint del plan debe coincidir con ambos
checkpoints. No llama al planner, al investigador ni al ejecutor durante esta
adopción.

Si se suministró un ledger, los eventos de experiencia por paso se reconcilian
usando IDs deterministas antes de confirmar el checkpoint exterior. Una
reanudación posterior consulta el ledger y registra solo los eventos ausentes,
evitando duplicarlos cuando el registro de experiencia se completó antes de
otra caída.

Un checkpoint hijo ausente, corrupto, incompleto, con bindings distintos,
plan modificado, intentos malformados o verificación insuficiente se rechaza.
La adopción solo cubre una tarea hija completamente completada y verificada;
los estados fallidos, bloqueados o con pasos en vuelo siguen requiriendo
reconciliación explícita. Esta ruta no demuestra autenticidad externa del
verificador: confía en la verificación ya persistida por el orquestador y en la
integridad local del checkpoint.

## Validación semántica durante adopción

La adopción no confía únicamente en que el archivo tenga un hash íntegro.
También valida la forma de los contadores e historiales del checkpoint exterior,
la unidad del presupuesto de ejecutores, la consistencia de la iteración y los
límites de tiempo finitos. Para cada paso, vuelve a calcular los criterios de
aceptación deterministas sobre el resultado del ejecutor y los compara con el
registro persistido; exige que el resumen de aceptación y la verificación
independiente coincidan con el último intento. Un indicador `passed` aislado
no basta para adoptar una tarea.

Estas comprobaciones detectan inconsistencias internas accidentales o
estructurales. No autentican un checkpoint si un actor puede reescribir tanto
el contenido como su hash; tampoco autentican por sí solas las fuentes del
verificador.

## Límites de recuperación aún abiertos

- La adopción automática cubre solo una tarea hija completamente completada y
  verificada. Una hija `failed`, `blocked` o con un paso en vuelo no se
  incorpora al historial exterior; requiere reconciliación/manual recovery.
- Una caída durante la llamada al investigador deja el controlador en una
  fase no adoptable de forma automática. No se debe reintentar esa llamada sin
  definir antes su semántica de idempotencia y recuperación.
- El registro de experiencia consulta una ventana acotada del ledger. La
  garantía actual de deduplicación cubre reintentos dentro de esa ventana y en
  ejecución secuencial; no constituye una clave de idempotencia transaccional
  frente a concurrencia o historiales que excedan el límite consultado.
- No hay todavía un medidor unificado de tokens, turnos de modelo y llamadas a
  herramientas, ni un watchdog que interrumpa una inferencia que exceda el
  presupuesto temporal.

## Investigación interrumpida: intención durable y no replay

Antes de llamar al investigador, el controlador persiste una intención con ID
determinista, iteración, tarea hija e hash de la entrada, y cambia la fase a
`investigating`. Si el proceso cae durante la llamada o después de que el
investigador haya producido un resultado pero antes de confirmarlo, `resume()`
rechaza la repetición automática e informa el ID de intención. La recuperación
requiere reconciliar explícitamente el resultado con el adaptador/investigador
correspondiente. El ID correlaciona la operación; no garantiza idempotencia del
proveedor ni demuestra que un efecto externo ocurrió una sola vez.

Las tareas hijas terminales `failed` y `blocked` tampoco se vuelven a ejecutar
ni se convierten automáticamente en una nueva planificación. El controlador
rechaza su adopción y exige reconciliar el resultado registrado. Una tarea con
un paso en vuelo conserva la frontera de reconciliación del orquestador. Solo
una hija `completed` que supere las validaciones de adopción anteriores puede
cerrar automáticamente la iteración.

## Ejecución interrumpida: no replay automático

Si el checkpoint registra la fase `executing`, `resume()` se niega a continuar automáticamente. El checkpoint de la tarea puede conservar un `inflight_step` cuyo resultado sea incierto. Primero debe usarse el procedimiento de reconciliación del orquestador, con un verificador explícito vinculado al task ID, step ID y hash del checkpoint. No se permite inferir que la operación no ocurrió ni volver a invocarla.

Esta es una frontera intencional de seguridad: la recuperación automática solo ocurre cuando el controlador sabe que está entre iteraciones. La reconciliación de una operación externa requiere evidencia independiente.

## Límites de presupuesto

- `max_actions` cuenta invocaciones del ejecutor, incluidos fallos y reintentos del supervisor.
- `max_iterations` limita ciclos de planificación y, por tanto, las oportunidades de investigación/replanificación.
- `max_attempts` limita intentos por subtarea.
- Los turnos de modelo y llamadas a herramientas siguen bajo los límites declarados por cada ejecutor especialista y los adaptadores que usa.

No existe todavía un contador global común de tokens, turnos de modelo o llamadas a herramientas que abarque planificador, investigador y todos los proveedores. Los contadores de llamadas anteriores son unidades distintas y no deben sumarse como si fueran tokens o turnos. No se debe interpretar `action_count` como ese contador.

## Garantías y límites

- Los checkpoints detectan corrupción accidental mediante hash; no son un anclaje anti-rollback frente a un administrador local hostil.
- La redacción reduce el riesgo de persistir credenciales, pero los consumidores deben seguir evitando incluir secretos en objetivos o contexto.
- El presupuesto de tiempo contabiliza los segmentos de ejecución confirmados en checkpoints; no es un reloj confiable ni un límite de seguridad temporal.
- La recuperación no habilita Skills, proveedores de confianza ni adaptadores de laboratorio.

## Persistencia y reanudación de intentos supervisados

El orquestador persiste una reserva `active_attempt` antes de cada invocación
del especialista y confirma el resultado estructurado, la comparación y la
verificación después de recibirlo. Si la caída ocurre entre dos intentos, con
el último intento confirmado y sin una llamada activa, el supervisor continúa
desde el siguiente número de intento. Si `active_attempt` permanece presente,
el resultado es incierto y la reanudación automática se rechaza.

El controlador restaura el presupuesto global contando los intentos durables
del checkpoint hijo antes de reanudarlo. Si la continuación termina en estado
fallido o bloqueado, el controlador queda bloqueado y exige reconciliación;
no inventa una investigación ni inicia una nueva planificación desde un estado
hijo terminal.

## Idempotencia transaccional del ledger

Los eventos que reciben un `event_id` explícito ahora son idempotentes dentro
de una transacción SQLite `BEGIN IMMEDIATE`: una repetición con el mismo
identificador y el mismo payload devuelve el evento ya guardado; reutilizar
el identificador con un payload distinto se rechaza. La experiencia autónoma
deriva IDs estables del namespace y del ID de tarea de experiencia. La
reconciliación de pasos usa también un ID determinista. Esto elimina la
dependencia de consultar una ventana de los últimos 1000 eventos y evita la
carrera de deduplicación entre procesos concurrentes.

Esta garantía cubre el ledger SQLite local. No convierte el almacenamiento
local en un anclaje externo anti-rollback ni garantiza idempotencia del
proveedor que ejecuta efectos externos.

## Excepción durante un intento supervisado

Si el especialista lanza una excepción después de que el supervisor haya
persistido `active_attempt`, el orquestador ya no convierte esa situación en
un fallo ordinario con el paso pendiente desbloqueado. Conserva `inflight_step`,
marca la tarea como `blocked` y registra el evento como `interrupted`. Una
excepción no demuestra que el proveedor no haya aplicado un efecto externo.

La reconciliación `confirmed_not_applied` cierra el intento incierto como un
intento fallido y permite al supervisor avanzar al siguiente intento. La
reconciliación `confirmed_applied` solo adopta el resultado si vuelve a pasar
el contrato de aceptación y, cuando la política lo exige, incluye una
verificación independiente con identidad y umbral suficientes. En ambos casos
se conserva la decisión y la evidencia vinculadas al hash del checkpoint.

## Reconciliación explícita de investigaciones

El intent record conserva ahora el input de investigación (sujeto a redacción),
su hash y un ID determinista. `reconcile_investigation(task_id, resolver)`
permite continuar solo cuando un resolver confiable aporta evidencia vinculada
al ID y al hash exactos. Puede confirmar que el resultado ya existe, confirmar
que la llamada nunca comenzó o declarar el resultado desconocido.

- `confirmed_completed`: adopta los findings devueltos por el resolver sin
  volver a invocar al investigador.
- `confirmed_not_started`: persiste nuevamente la intención y permite invocar
  al investigador una vez, porque el resolver acreditó que la operación previa
  no comenzó.
- `unknown`: bloquea definitivamente ese controlador; no se repite la llamada.

El resolver debe consultar una fuente de estado fiable del proveedor o un
registro correlacionado por intent ID. Un simple booleano local no es prueba
suficiente. Si el proveedor no ofrece consulta por ID ni idempotency keys, la
reconciliación puede quedar bloqueada y requerir decisión del operador.

## Reconciliación de una tarea terminal fallida

Una tarea `failed` sin paso en vuelo puede reabrirse únicamente mediante
`reconcile_terminal_task()`, que exige un verificador con identidad estable y
una prueba ligada al ID de tarea, paso pendiente y hash exacto del checkpoint.
La prueba debe resolver el efecto como `confirmed_not_applied`,
`confirmed_applied` o `unknown`.

- `confirmed_not_applied`: la tarea pasa a `blocked` con una decisión durable
  y un intento fallido sintético; `resume_task()` puede continuar desde el
  siguiente intento supervisado.
- `confirmed_applied`: el resultado recuperado debe pasar de nuevo los
  criterios de aceptación y, si corresponde, incluir verificación independiente
  suficiente. Se registra como paso completado sin repetir el efecto.
- `unknown`: se registra la evidencia de reconciliación, pero la tarea
  permanece terminal y no puede reanudarse.

Las tareas `blocked` por aprobación, falta de adaptador o evidencia
indeterminada no se desbloquean con este mecanismo. Requieren resolver primero
la precondición que originó el bloqueo; una prueba de que no hubo efecto no
concede autorización.

## Límites temporales y presupuestos

El deadline restante del controlador se transmite al planificador cuando su
método acepta `timeout_seconds`. Los especialistas transmiten el tiempo
restante del paso a gateways que implementan `generate_with_timeout()`;
`OllamaGateway` aplica el menor entre su timeout configurado y el deadline
recibido. Los gateways de terceros que no implementen ese contrato solo reciben
una comprobación cooperativa entre llamadas. Los handlers de herramientas
personalizados también deben aplicar sus propios timeouts; el runtime no puede
interrumpir de forma segura una función Python arbitraria.

Los presupuestos continúan midiendo unidades distintas: planner calls,
investigator calls, invocaciones del ejecutor, model turns y tool calls. Los
turnos y llamadas de herramientas están limitados por especialista/paso, pero
todavía no existe un medidor global persistente de turnos, tool calls y tokens
compartido por planner, investigadores y todos los especialistas. No se deben
interpretar los contadores actuales como un presupuesto unificado de tokens.

## Validación semántica del checkpoint y experiencia

`validate_task()` comprueba ahora la estructura anidada relevante: IDs únicos
de pasos, dependencias ordenadas, partición entre pasos completados y pendientes,
paso en vuelo, referencias de resultados, estructuras de supervisión, decisiones,
fallos, mensajes y timestamps ISO con zona horaria. Una tarea marcada completed
debe tener todo el plan completado y ningún paso pendiente.

El resumen de experiencia solo clasifica una ejecución como éxito validado si
el ledger conserva, dentro del registro de experiencia, aceptación pasada,
estado de verificación `verified`, identidad del verificador y hash del informe
de verificación. El hash del ledger protege la integridad del registro; no
sustituye la validación criptográfica de la fuente externa.
