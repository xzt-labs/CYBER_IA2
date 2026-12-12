# Auditoría inicial de migración selectiva

Fecha: 2026-12-12

## Repositorios y protección de origen

- Origen: `Xero-29/CYBER_AI`.
- Destino: `Xero-29/CYBER_IA2` (privado).
- La migración se realiza en una rama de trabajo del destino.
- No se han realizado escrituras en el repositorio de origen.

## Evidencia comparativa de ramas

La comparación GitHub de las ramas contra `main` mostró:

| Rama de origen | Relación con main | Decisión inicial |
|---|---:|---|
| `codex/institutional-consolidation-2026-11-30` | 158 commits por delante, 0 detrás | Fuente candidata para infraestructura y endurecimiento; no fusionar completa. |
| `codex/hybrid-autonomous-research-2026-12-12` | 440 por delante, 3 detrás | Fuente candidata para investigación, experiencia e investigación documental; no fusionar completa. |
| `codex/fnd-0101-gap-closure-research-2026-12-12` | 417 por delante, 3 detrás | Fuente de conocimiento especializado; auditar artefacto por artefacto. |

Las ramas contienen grandes conjuntos de cambios y divergencias. El número de commits o líneas añadidas no constituye evidencia de calidad. Se descarta el merge indiscriminado.

## Primera migración

Se trasladaron desde `codex/institutional-consolidation-2026-11-30`:

- `secret_redaction.py`
- `execution_ledger.py`
- `tests/test_secret_redaction.py`
- `tests/test_execution_ledger.py`
- `experience_recorder.py`
- `experience_history.py`
- `task_playbooks/catalog.json`
- `tests/test_experience_recorder.py`
- `tests/test_experience_history.py`

Los dos últimos módulos y el catálogo se tomaron de `codex/hybrid-autonomous-research-2026-12-12`. El historial se conecta al ledger migrado; el recorder valida y registra eventos de experiencia.

Motivo: forman un bloque inicial pequeño, centrado en persistencia de evidencias, integridad verificable y reducción de exposición de secretos. El ledger usa SQLite y biblioteca estándar; su dependencia directa de sanitización se migró junto con él.

## Estado de validación

- [x] Código y pruebas copiados al destino.
- [x] Procedencia de los cuatro archivos identificada.
- [ ] Ejecución local en el equipo del usuario (pendiente).
- [x] GitHub Actions: redacción, ledger, recorder e historial — `success`.
- [x] GitHub Actions: I/O seguro — `success`.
- [x] GitHub Actions: checkpoints de recuperación — `success`.
- [ ] Revisión de seguridad independiente del almacenamiento y de la redacción.
- [ ] Integración con el modelo de tareas y eventos propio de CYBER_IA2.

Hasta completar las casillas pendientes, este bloque es **migrado, pendiente de validación**, no aprobado para producción.

## Segundo bloque: checkpoints y recuperación

Se trasladaron desde `codex/institutional-consolidation-2026-11-30`:

- `safe_io.py`
- `recovery_checkpoint.py`
- `tests/test_safe_io.py`
- `tests/test_recovery_checkpoint.py`

El bloque guarda el objetivo, contexto, mensajes, plan, decisiones, archivos, resultados, pendientes y metadatos; calcula SHA-256, verifica después de escribir y usa almacenamiento privado con permisos restrictivos. El registro de modelos activos permite marcar una generación como pendiente y bloquear la descarga si no existe un checkpoint confirmado. Las pruebas de ambos módulos terminaron en `success` en GitHub Actions.

**Límite importante:** el gate de checkpoint está migrado y probado como módulo aislado, pero todavía no está conectado al runtime de descarga/cambio de modelos de CYBER_IA2. Tampoco se ha migrado la restauración del estado interno de `agent_runner` o de bases SQLite históricas. No se debe afirmar todavía continuidad completa entre proveedores.

## Tercer bloque: contrato central de tareas

Se implementó `task_contract.py` y `tests/test_task_contract.py` en la rama de destino. El contrato `cyber-ia2-task-v1` es agnóstico del proveedor e incluye objetivo, alcance, restricciones, estado, plan, progreso, decisiones, evidencias, artefactos, fallos y contexto. Se añadieron validación, control de revisiones y transiciones de estado, adaptadores de serialización a checkpoints y restauración con verificación SHA-256. El guardado admite registrar evidencia en el ledger append-only y redacta datos sensibles antes de persistir.

La CI incorpora el nuevo grupo de pruebas. Las pruebas cubren round-trip, cambio de metadatos de proveedor, integridad, datos incompletos, transiciones inválidas, redacción y ledger. Hasta que el workflow del commit actual finalice en `success`, este bloque debe considerarse implementado y pendiente de validación CI final.

**Límite:** el contrato y su adaptador de persistencia no equivalen a un orquestador operativo ni a continuidad automática entre modelos. No se han conectado workers, runtime de inferencia ni herramientas.

## Cuarto bloque: orquestador secuencial durable

Se añadió `task_orchestrator.py` con protocolo `StepExecutor`, ejecución secuencial por pasos, validación del plan, checkpoints antes/después de cada ejecución, registro de eventos y API `resume_task` para restaurar tareas desde checkpoints verificados. Los ejecutores retornan resultados estructurados (`completed`, `blocked`, `failed`); excepciones quedan registradas como fallo persistido. El runtime se inyecta y no está acoplado a un SDK o proveedor.

`tests/test_task_orchestrator.py` cubre ejecución de dos pasos, checkpoint parcial, reanudación con otro proveedor/modelo, bloqueo y reanudación, excepción, respuesta inválida, IDs duplicados y estados terminales. Se incorpora al workflow de CI. La portabilidad entre proveedores se prueba con ejecutores falsos deterministas; no es prueba de inferencia real.

Límites conocidos: ejecución secuencial de un solo controlador; no hay concurrencia/leases, ejecución paralela, selección automática de proveedor, adaptadores de inferencia reales ni herramientas externas. Una caída entre respuesta del ejecutor y checkpoint puede requerir reconciliación manual; no se garantiza semántica exactly-once.

## Candidatos siguientes

1. Diseñar el contrato de tarea persistente y conectar checkpoint/restore a un runtime nuevo, sin portar `agent_runner` acoplado.
2. Investigación autónoma: migrar primero política, cola y pruebas; mantenerla desactivada por defecto y sin promoción automática de conocimiento.
3. Biblioteca documental: migrar catálogo, esquemas, fuentes y provenance por separado, con detección de duplicados y licencias.
4. Adaptadores de modelos y orquestación: rediseñar para neutralidad de proveedor en lugar de heredar acoplamientos.

## Regla de aceptación

Un componente solo se acepta cuando: procedencia conocida, dependencias identificadas, pruebas ejecutadas en el destino, controles de seguridad revisados y límites documentados. Una prueba heredada que no se haya ejecutado en CYBER_IA2 no cuenta como validación.


## Quinto bloque: gateway de modelos y herramientas gobernadas

Se añadieron `model_gateway.py` (contrato neutral), `ollama_gateway.py` (adaptador HTTP `/api/chat`), `tool_runtime.py` (catálogo, descubrimiento por agente, esquemas, permisos y aprobación) y `agent_executor.py` (bucle de agente que conecta las respuestas del modelo con herramientas autorizadas). Se añadieron pruebas de gateway, runtime y conexión del ejecutor.

**Comportamiento de seguridad:** el modelo no ejecuta llamadas por sí mismo. Cada llamada se valida de nuevo contra el registro y el agente designado. Las herramientas no registradas, deshabilitadas o no autorizadas se rechazan. Las herramientas marcadas con aprobación obligatoria bloquean la tarea y exponen una solicitud pendiente; esta primera versión no contiene todavía una interfaz ni un almacén de aprobaciones humanas.

**Conexiones reales presentes:** adaptador Ollama por HTTP configurable. Se añadió `workspace_tools.py` con herramientas conectadas al directorio local configurado para listar, leer y buscar archivos, más Git de solo lectura (`status`, `diff --stat`, `log`). No se exponen escritura ni shell arbitraria. Siguen pendientes conectores concretos para navegación web, GitHub API, bases de datos y servicios externos; tampoco existe un puente MCP universal.

**Validación:** el workflow ejecuta pruebas unitarias deterministas para políticas, esquema, normalización HTTP y ciclo de llamadas. La prueba real contra el Ollama local del usuario sigue pendiente; GitHub Actions no tiene acceso al equipo local. No se debe afirmar que un modelo real ya esté conectado ni que existan herramientas externas funcionales.


## Sexto bloque: herramientas locales de workspace y Git

Se incorporó `workspace_tools.py`, que registra seis herramientas para agentes designados: listar archivos, leer texto, buscar texto, consultar el estado Git, obtener el resumen del diff y consultar commits recientes. Las rutas se resuelven y restringen al directorio configurado; las lecturas están limitadas a 1 MB y la búsqueda limita el número de archivos y resultados. Git se ejecuta sin shell y solo con subcomandos de lectura predefinidos.

Se añadieron pruebas con un workspace temporal, repositorio Git real de prueba, restricción por agente y traversal de rutas. El workflow de CI incluye este grupo. No se habilita escritura de archivos, shell arbitraria ni comandos Git mutables.

**Pendiente:** los conectores de web, GitHub API y bases de datos todavía no están implementados. El adaptador Ollama no se ha probado contra el servidor local del usuario.


## Séptimo bloque: composición del agente designado

Se añadió `agent_runtime.py` con `build_ollama_workspace_agent(agent_id, model, workspace, ...)`. Esta función conecta en una sola composición el adaptador Ollama, el registro de herramientas, el runtime gobernado, los adaptadores de workspace/Git y el ejecutor compatible con `StepExecutor`. El resultado puede entregarse a `run_task` o `resume_task` del orquestador. La allowlist se valida para incluir al agente designado. Las pruebas verifican composición y aislamiento del catálogo por agente; no ejecutan inferencia contra Ollama.
