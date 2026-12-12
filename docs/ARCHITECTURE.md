# Arquitectura base de CYBER_IA2

## Principios

- Núcleo agnóstico de modelos, proveedores y hardware.
- Interfaces explícitas entre tareas, agentes, herramientas, memoria y conocimiento.
- Evidencia persistente, trazable y verificable para cada ejecución.
- Skills y playbooks portables entre modelos.
- Aprendizaje híbrido: resultados observados no equivalen a conocimiento aprobado.
- Investigación autónoma desactivada por defecto, con cuotas, límites, revisión y trazabilidad.
- Ejecución de herramientas aislada y con permisos mínimos.
- Cambios incrementales en ramas; `main` no recibe migraciones sin revisión y pruebas.

## Capas previstas

1. **Core contracts**: identificadores, tareas, estados, eventos, resultados y errores.
2. **Orchestration**: planificación, delegación, continuidad y recuperación.
3. **Model gateway**: adaptadores intercambiables y capacidades declaradas.
4. **Tool runtime**: registro, políticas, sandbox y validación de resultados.
5. **Evidence & experience**: ledger append-only, historial, evidencias y análisis de fallos.
6. **Task continuity**: checkpoints verificables, registro de modelos activos, barrera fail-closed antes de descargar modelos y restauración del estado.
6. **Knowledge**: biblioteca, procedencia, licencias, indexación y recuperación.
7. **Skills**: procedimientos versionados, ejemplos, criterios de aceptación y regresiones.
8. **Learning & research**: propuestas de mejora, experimentación controlada y revisión humana.
9. **Operations**: configuración, observabilidad, cuotas, backups y pruebas.

## Estado real

Implementado y probado en CI en la rama de migración:

- Ledger de ejecución SQLite con cadena SHA-256 y sanitización de secretos.
- Recorder e historial de experiencias y catálogo de playbooks.
- I/O seguro para almacenamiento privado y escritura atómica.
- Checkpoints de recuperación con validación de esquema, SHA-256 y registro de modelos activos; barrera fail-closed antes de una descarga.

### Contrato de tareas (primera implementación)

`task_contract.py` define un contrato versionado (`cyber-ia2-task-v1`) independiente del proveedor: identidad, objetivo, alcance, restricciones, estado, plan, pasos completados/pendientes, decisiones, referencias de evidencia, artefactos, fallos, contexto, resultados y metadatos de ejecución. Incluye validación estricta, revisiones explícitas y máquina de estados que bloquea transiciones ilegales y cambios desde estados terminales.

El adaptador convierte el contrato al formato requerido por `recovery_checkpoint.py`, guarda y restaura el estado completo y verifica el hash SHA-256 existente. Antes de persistir, aplica la redacción de secretos. De forma opcional, el guardado añade un evento al ledger append-only; el ledger registra evidencia del checkpoint y no se usa como almacén mutable del estado.

Validación CI añadida para el contrato: creación, esquema, transiciones, revisiones, round-trip, cambio de proveedor, integridad, identidad, redacción y ledger.

**Límites del contrato aislado:** no incluye por sí mismo un runtime de modelos ni recuperación automática de workers.

### Orquestación secuencial durable (primera integración)

`task_orchestrator.py` consume el contrato central mediante un protocolo de ejecutor inyectable (`execute(task, step)`). No importa SDKs ni presupone un proveedor: el runtime concreto debe implementar ese protocolo. El orquestador valida el plan, evita IDs duplicados, gestiona transiciones, ejecuta pasos secuencialmente y persiste checkpoints antes y después de cada paso. Un ejecutor puede completar, bloquear o fallar un paso; las tareas bloqueadas pueden reanudarse desde el último checkpoint verificado mediante `resume_task`. Se registran eventos de ciclo de vida y resultados en el ledger append-only.

La CI prueba ejecución completa con ejecutores deterministas, pausa por límite de pasos, reanudación con metadatos de otro proveedor, bloqueo y reanudación, excepción del ejecutor, resultado inválido, IDs duplicados y rechazo de reanudación de estados terminales.

**Límites:** no se incluyen adaptadores de inferencia reales, selección automática de proveedor, concurrencia, ejecución paralela, leases/locks multiworker, herramientas externas ni recuperación tras una muerte abrupta entre la respuesta del ejecutor y su checkpoint. La semántica es secuencial y de un solo controlador. El protocolo permite integrar esos runtimes después, pero no acredita que ya existan.

