# CYBER_IA2

Plataforma agéntica modular, verificable y agnóstica de proveedores y modelos.

Estado: fundación arquitectónica en construcción. La migración desde CYBER_AI es selectiva y basada en evidencia. El repositorio original no se modifica.

## Capacidades en la rama de trabajo

- Contrato versionado de tareas y checkpoints verificables.
- Orquestación secuencial con recuperación.
- Gateway neutral de modelos con adaptador inicial para Ollama.
- Registro y descubrimiento de herramientas por agente.
- Validación de entradas/salidas, permisos y aprobación para operaciones sensibles.
- Herramientas locales para listar, leer y buscar archivos dentro de un workspace configurado.
- Herramientas Git de solo lectura: estado, resumen del diff y commits recientes.
- Composición lista para conectar un agente designado a Ollama y al workspace local (`agent_runtime.py`).
- Prueba integral en frío del ciclo tarea-agente-herramienta-evidencia-checkpoint.

Consulta [la arquitectura](docs/ARCHITECTURE.md) y la [auditoría de migración](docs/MIGRATION_AUDIT.md).

**Estado de integración:** Ollama requiere un servidor accesible y un modelo instalado para inferencia real. Los adaptadores de workspace/Git se conectan a un directorio local cuando el runtime los registra. No se han añadido aún conectores para web, GitHub API, bases de datos ni servicios externos. La CI prueba el workspace en un directorio temporal y usa dobles deterministas para el gateway; no prueba el equipo local del usuario.


### Validar el ciclo completo en frío

Antes de conectar un modelo real, ejecuta:

```bash
python -m unittest discover -s tests -p 'test_cold_end_to_end.py' -v
python -m unittest discover -s tests -v
```

La prueba integral utiliza un gateway determinista y un workspace temporal. Comprueba la invocación de una herramienta autorizada y la restauración del checkpoint. No requiere Ollama ni descarga de modelos.

### Conectar un agente local

El punto de composición es `build_ollama_workspace_agent(agent_id, model, workspace)` en `agent_runtime.py`. Devuelve un ejecutor compatible con el orquestador y registra para ese agente las herramientas de workspace y Git de solo lectura. Requiere que Ollama esté activo, que el modelo exista y que el proceso tenga acceso al directorio de trabajo.

### Supervisor y aceptación determinista

Los pasos deben declarar criterios `acceptance.checks`. `supervise_executor()` compara los resultados con un script determinista, sin otro modelo, y solicita una nueva ejecución con retroalimentación cuando no se cumplen. Sin criterios explícitos, bloquea antes de ejecutar; el modo heredado de una sola ejecución requiere opt-in. Los intentos son acotados y persistidos junto al resultado; al agotarse, la subtarea queda bloqueada para que el planificador cambie la estrategia. Esta comparación no reemplaza una verificación independiente de la autenticidad o validez de la evidencia.

### Planificador y contrato de subtareas

La rama de planificación incorpora `task_planner.py`, el contrato `cyber-ia2-plan-v1` y el validador independiente `plan_validator.py`. El planificador produce propuestas JSON sin herramientas; el validador comprueba skills del catálogo, herramientas disponibles, aceptación, dependencias y presupuestos. El ejecutor recibe los playbooks seleccionados y aplica la allowlist de herramientas por subtarea. Consulta [la documentación del planificador](docs/PLANNER.md) y sus límites.


## Independent evidence verification

Planner-produced subtasks require independent evidence verification after deterministic acceptance checks. Configure SupervisedStepExecutor with an IndependentEvidenceVerifier and a trusted source-authenticator adapter. Without that adapter, planned subtasks fail closed as blocked/indeterminate. See docs/EVIDENCE_VERIFICATION.md.
