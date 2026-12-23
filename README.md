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
- Contrato declarativo, registro de solo lectura y constructor de candidatos de Skills.

Consulta [la arquitectura](docs/ARCHITECTURE.md), la [auditoría de migración](docs/MIGRATION_AUDIT.md), el [planificador](docs/PLANNER.md) y el [sistema modular de Skills](docs/SKILL_SYSTEM.md).

**Estado de integración:** Ollama requiere un servidor accesible y un modelo instalado para inferencia real. Los adaptadores de workspace/Git se conectan a un directorio local cuando el runtime los registra. No se han añadido aún conectores para web, GitHub API, bases de datos ni servicios externos. La CI prueba el workspace en un directorio temporal y usa dobles deterministas para el gateway; no prueba el equipo local del usuario.

### Validar el ciclo completo en frío

Antes de conectar un modelo real, ejecuta:

```bash
python -m unittest discover -s tests -p 'test_cold_end_to_end.py' -v
python -m unittest discover -s tests -p 'test_skill_system.py' -v
python -m unittest discover -s tests -v
```

La prueba integral utiliza un gateway determinista y un workspace temporal. Comprueba la invocación de una herramienta autorizada y la restauración del checkpoint. No requiere Ollama ni descarga de modelos.

### Conectar un agente local

El punto de composición es `build_ollama_workspace_agent(agent_id, model, workspace)` en `agent_runtime.py`. Devuelve un ejecutor compatible con el orquestador y registra para ese agente las herramientas de workspace y Git de solo lectura. Requiere que Ollama esté activo, que el modelo exista y que el proceso tenga acceso al directorio de trabajo.

### Supervisor y aceptación determinista

Los pasos deben declarar criterios `acceptance.checks`. `supervise_executor()` compara los resultados con un script determinista, sin otro modelo, y solicita una nueva ejecución con retroalimentación cuando no se cumplen. Sin criterios explícitos, bloquea antes de ejecutar; el modo heredado de una sola ejecución requiere opt-in. Los intentos son acotados y persistidos junto al resultado; al agotarse, la subtarea queda bloqueada para que el planificador cambie la estrategia. Esta comparación no reemplaza una verificación independiente de la autenticidad o validez de la evidencia.

### Planificador y contrato de subtareas

La rama de planificación incorpora `task_planner.py`, el contrato `cyber-ia2-plan-v1` y el validador independiente `plan_validator.py`. El planificador produce propuestas JSON sin herramientas; el validador comprueba Skills del catálogo, allowlists, aceptación, dependencias y presupuestos. Consulta [la documentación del planificador](docs/PLANNER.md).

### Verificación independiente de evidencias

Las subtareas planificadas requieren verificación independiente después de los criterios deterministas de aceptación. Debe configurarse `SupervisedStepExecutor` con un verificador y un adaptador autenticador de fuentes confiable. Sin ese adaptador, las subtareas planificadas quedan bloqueadas/indeterminadas. Consulta `docs/EVIDENCE_VERIFICATION.md`.

### Sistema modular de Skills

La primera fase añade un contrato versionado, un registro que reutiliza el catálogo existente y un constructor de paquetes candidatos. Los candidatos quedan en estado draft, no ejecutan código, no reciben permisos y no se incorporan automáticamente al catálogo. La activación requiere una fase posterior y aprobación explícita. Consulta [docs/SKILL_SYSTEM.md](docs/SKILL_SYSTEM.md).

### Composición multi-especialista

La composición de tareas autónomas está disponible en `system_composition.py` mediante `build_autonomous_controller()`. Recibe un mapa explícito de roles a ejecutores ya configurados; `agent_router.py` dirige cada subtarea al ejecutor de su `agent_role` y bloquea los roles desconocidos sin fallback implícito. El presupuesto global contabiliza cada invocación del ejecutor, incluidos los reintentos. La salida estructurada `claims` se entrega al verificador independiente, que sigue requiriendo un autenticador de fuentes externo.

Los resultados de supervisión se registran en el historial append-only mediante `experience_integration.py`. Solo se registra como éxito validado una subtarea que supera aceptación determinista y verificación independiente. Esto no modifica Skills ni entrena modelos.

Consulta [el flujo de composición y sus límites](docs/SYSTEM_COMPOSITION_AND_RUNTIME_INTEGRATION.md). La composición no provisiona modelos, autenticadores de fuentes, servicios de confianza persistentes ni activa Equipo A.

### Prueba de cancelación con Ollama real

Existe una prueba de integración opcional que utiliza un servidor y un modelo Ollama reales. Comprueba el descarte de respuestas tardías después de cancelar una ejecución y la liquidación del presupuesto.

No forma parte de la suite rápida de CI porque requiere Ollama y un modelo instalado. Consulta [la documentación de la prueba](docs/OLLAMA_CANCELLATION_INTEGRATION.md) para conocer los requisitos y el procedimiento de ejecución.

Esta prueba no demuestra la interrupción física de una inferencia que ya ha comenzado en Ollama.

### Inicio rápido de CYBER para Chrome

Se añadió un iniciador local con acceso directo de escritorio, comprobación de salud, arranque y parada del backend. La instalación inicial de la extensión sigue siendo manual por las restricciones de Chrome. Consulta [Inicio rápido](docs/CHROME_QUICK_START.md) y ejecuta `bash scripts/cyber-chrome.sh setup` una sola vez.

### Experimento GPT mediante Chrome

La rama experimental `codex/chrome-gpt-bridge-experiment-2026-12-21` añade un gateway OpenAI Responses API y una interfaz local para Chrome. La interfaz se enlaza solo a loopback y expone únicamente herramientas de workspace/Git de solo lectura. No reemplaza el gateway Ollama ni amplía sus permisos.

El experimento aún requiere pruebas locales en frío y una prueba real autorizada. Consulta [CHROME_GPT_BRIDGE_EXPERIMENT.md](docs/CHROME_GPT_BRIDGE_EXPERIMENT.md) para arquitectura, límites, configuración y criterios de aceptación.

### Validación local secuencial

Para ejecutar automáticamente las pruebas por etapas, deteniéndose ante el primer fallo o resultado inconcluso:

```bash
bash scripts/run_local_validation.sh
```

El ejecutor comprueba primero la integración con Ollama real, después las regresiones específicas de presupuesto/cancelación/executor y finalmente la suite completa. Registra la salida y los resultados en `/tmp/cyber-ia2-validation/` (o en `CYBER_IA2_LOG_DIR` si se configura). El modelo predeterminado es `qwen3.5:4b-q4_K_M`; puede cambiarse con `OLLAMA_TEST_MODEL`.
