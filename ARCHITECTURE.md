# Arquitectura base de CYBER_IA2

## Principios

- Núcleo agnóstico de modelos, proveedores y hardware.
- Interfaces explícitas entre tareas, agentes, herramientas, memoria y conocimiento.
- Evidencia persistente, trazable y verificable para cada ejecución.
- Skills y playbooks portables entre modelos.
- Aprendizaje híbrido: resultados observados no equivalen a conocimiento aprobado.
- Investigación autónoma desactivada por defecto, con cuotas, límites, revisión y trazabilidad.
- Ejecución de herramientas mediante registro explícito, permisos mínimos y aprobación.
- Cambios incrementales en ramas; `main` no recibe migraciones sin revisión y pruebas.

## Capas

1. **Core contracts**: identificadores, tareas, estados, eventos, resultados y errores.
2. **Orchestration**: planificación, delegación, continuidad y recuperación.
3. **Model gateway**: adaptadores intercambiables y capacidades declaradas.
4. **Tool runtime**: registro, descubrimiento por agente, políticas y validación.
5. **Evidence & experience**: ledger append-only, historial, evidencias y análisis de fallos.
6. **Task continuity**: checkpoints verificables, registro de modelos activos y restauración.
7. **Knowledge**: biblioteca, procedencia, licencias, indexación y recuperación.
8. **Skills**: procedimientos versionados, ejemplos, criterios de aceptación y regresiones.
9. **Learning & research**: propuestas de mejora, experimentación controlada y revisión humana.
10. **Operations**: configuración, observabilidad, cuotas, backups y pruebas.

## Estado implementado

- Ledger de ejecución SQLite con cadena SHA-256 y sanitización de secretos.
- Recorder e historial de experiencias y catálogo de playbooks.
- I/O seguro para almacenamiento privado y escritura atómica.
- Checkpoints de recuperación con validación de esquema, SHA-256 y registro de modelos activos.
- Contrato versionado de tareas `cyber-ia2-task-v1`.
- Orquestador secuencial durable con checkpoints antes/después de pasos y reanudación.
- Gateway neutral de modelos (`model_gateway.py`) y adaptador Ollama HTTP (`ollama_gateway.py`).
- Registro de herramientas (`ToolRegistry`), descubrimiento limitado al agente, validación de argumentos/resultados, política de autorización y gate de aprobación (`tool_runtime.py`).
- Ejecutor de agente (`agent_executor.py`) que conecta respuestas del gateway con el runtime gobernado de herramientas.
- Adaptadores locales iniciales (`workspace_tools.py`): listar, leer y buscar archivos dentro de un workspace configurado, además de Git de solo lectura (status, diff stat y commits recientes).
- Composición lista para usar (`agent_runtime.py`): conecta Ollama, el agente designado y el paquete de herramientas locales.

### Contrato de tareas

`task_contract.py` define identidad, objetivo, alcance, restricciones, estado, plan, progreso, decisiones, evidencias, artefactos, fallos y contexto. Incluye validación, revisiones explícitas y máquina de estados. El adaptador de persistencia guarda/restaura checkpoints y verifica SHA-256; aplica redacción de secretos antes de persistir.

### Orquestación secuencial

`task_orchestrator.py` consume el contrato mediante `StepExecutor`. Valida el plan, evita IDs duplicados, gestiona transiciones, ejecuta pasos secuencialmente y persiste checkpoints antes y después de cada llamada. Los resultados pueden completar, bloquear o fallar un paso. `resume_task` reanuda desde un checkpoint verificado.

### Gateway de modelos

`ModelGateway` normaliza respuestas de proveedores y separa la inferencia de la ejecución de herramientas. `OllamaGateway` implementa `/api/chat`, devuelve texto y llamadas a herramientas sin ejecutarlas por sí mismo, aplica timeout y límite de respuesta. El endpoint local por defecto es `http://127.0.0.1:11434`; puede configurarse otro endpoint HTTP(S).

### Herramientas y conexiones de agentes

Cada `ToolSpec` declara nombre, descripción, esquema de entrada/salida, handler, riesgo, agentes autorizados, estado habilitado y necesidad de aprobación. El agente descubre únicamente las herramientas habilitadas que su política permite. El runtime vuelve a validar permisos y argumentos en cada invocación; no confía en que el modelo respete el catálogo. Las operaciones sensibles pueden exigir aprobación humana y devuelven estado bloqueado hasta que exista un mecanismo explícito de aprobación.

`workspace_tools.py` ofrece herramientas reales conectadas al directorio local configurado: `workspace.list_files`, `workspace.read_text`, `workspace.search_text`, `git.status`, `git.diff_stat` y `git.recent_commits`. Las rutas se limitan al workspace, las lecturas tienen límite de tamaño y Git solo acepta subcomandos fijos de consulta. No se exponen escritura, shell arbitraria ni comandos Git de modificación.

`build_ollama_workspace_agent(agent_id, model, workspace, ...)` en `agent_runtime.py` ensambla el gateway Ollama, el registro, el runtime y el ejecutor para que pueda pasarse directamente a `run_task` del orquestador. El llamador debe proporcionar un workspace existente y el ID del agente designado. Los demás handlers se incorporan como adaptadores inyectados. Aún no hay conectores reales para navegación web, GitHub API, bases de datos o servicios externos, ni un puente MCP universal. Las herramientas nuevas deben aplicar límites de red, rutas permitidas, cuotas y auditoría.

### Prueba integral en frío

`tests/test_cold_end_to_end.py` verifica el recorrido completo sin cargar un modelo real: contrato de tarea -> orquestador -> ejecutor de agente -> gateway determinista -> llamada de herramienta autorizada -> resultado devuelto al modelo -> evidencia -> checkpoint SHA-256 restaurable. Utiliza un workspace temporal y no accede a servicios externos. Ejecutar con `python -m unittest discover -s tests -p 'test_cold_end_to_end.py' -v`.

La CI usa gateways y ejecutores deterministas, además de un workspace temporal real para probar el adaptador de archivos y Git. Las pruebas no acreditan que Ollama esté instalado o accesible en el equipo del usuario, ni que un modelo real produzca llamadas correctas. No se ha probado inferencia real.

Límites pendientes: adaptadores para proveedores distintos de Ollama; aprobación humana persistente y UI; conectores web/GitHub/DB; sandbox por herramienta; aislamiento de red y filesystem; cuotas globales; concurrencia/leases; recuperación exactly-once. El orquestador sigue siendo secuencial y de un solo controlador.

## Supervisor de subtareas y comparación determinista

`result_comparator.py` implementa una comparación declarativa, sin modelo ni
ejecución de código, entre el resultado estructurado del ejecutor y los criterios
`acceptance.checks` del paso. Admite rutas de campos anidadas y operadores
`equals`, `not_equals`, `contains`, `exists`, `non_empty`, `min` y `max`.
Una aceptación ausente nunca se interpreta como aprobada; los contratos inválidos
se rechazan antes de ejecutar.

`task_supervisor.py` envuelve cualquier `StepExecutor`. Para los pasos que
declaran `acceptance`, compara cada resultado completado y repite la ejecución
con retroalimentación concreta cuando no se cumplen los criterios. El límite de
intentos es explícito y acumulativo al reanudar desde un checkpoint. Si se agota,
o si el ejecutor necesita permisos/aprobación, devuelve `blocked`, no éxito.
Por defecto, un paso sin criterios queda bloqueado antes de ejecutar: la
ausencia de aceptación nunca equivale a éxito. Solo se permite el modo heredado
de una sola ejecución mediante la opción explícita `require_acceptance=False`.

El supervisor no sustituye al verificador independiente: la comparación
determinista solo demuestra que los campos declarados coinciden. No demuestra
que la evidencia sea auténtica, que el criterio sea correcto ni que una
afirmación semántica sea verdadera. Para esos casos se necesita un verificador
independiente, pruebas externas o revisión de evidencia.

Ejemplo de paso:

```json
{
  "id": "build",
  "objective": "Generar el artefacto de compilación",
  "acceptance": {
    "checks": [
      {"path": "exit_code", "operator": "equals", "value": 0},
      {"path": "artifact", "operator": "non_empty"}
    ]
  }
}
```

Uso: envolver el ejecutor antes de pasarlo a `run_task`:
`run_task(task, supervise_executor(executor, max_attempts=3))`.
La ejecución sigue usando el runtime de herramientas y sus políticas; el
supervisor no concede permisos ni amplía el alcance.

## Planificación estructurada

La planificación se separa de la ejecución. `TaskPlanner` genera una propuesta de texto/JSON sin herramientas; `plan_validator.py` valida el contrato de forma determinista e independiente del modelo. Las subtareas declaran dependencias, playbooks, capacidades, herramientas permitidas, evidencias, aceptación, presupuestos y condiciones de parada.

La ejecución actual sigue siendo secuencial. Las dependencias deben estar en orden topológico y el orquestador rechaza dependencias que no hayan aparecido antes en el plan. No hay ejecución DAG concurrente.

El ejecutor incorpora los playbooks seleccionados como procedimientos de referencia y aplica la allowlist de herramientas por subtarea además de la política por agente. Los presupuestos de subtarea no pueden ampliar los límites globales. El presupuesto temporal se comprueba entre llamadas, no interrumpe una inferencia ya iniciada.

El catálogo de playbooks no es una biblioteca de conocimiento ni evidencia de dominio. La plantilla `WEB-RESEARCH` existe, pero no hay conector web de investigación; un plan que requiera investigación se bloquea si no se configura explícitamente un adaptador de investigación. La validación determinista del plan tampoco reemplaza una verificación semántica independiente de los resultados.
