# Planificador de tareas: contrato y límites

## Estado

Esta fase añade un planificador de propuestas y un validador determinista independiente. No habilita investigación web ni ejecución autónoma de investigación.

## Flujo

1. \`TaskPlanner\` recibe el objetivo, contexto no confiable, herramientas disponibles y catálogo de playbooks.
2. El modelo produce un único objeto JSON. El planificador no recibe herramientas y cualquier tool call se rechaza.
3. \`validate_plan\` comprueba el contrato, referencias a playbooks, allowlist de herramientas, criterios de aceptación y dependencias.
4. \`TaskPlanner.to_task_steps\` convierte el plan validado al formato secuencial que ya consume \`task_orchestrator\`.
5. \`SupervisedStepExecutor\` aplica el límite global de reintentos y el presupuesto menor declarado por cada subtarea.
6. \`ToolEnabledAgentExecutor\` expone solo las herramientas permitidas por la subtarea y vuelve a comprobar cada llamada. También aplica límites de turnos, llamadas y tiempo entre operaciones.
7. \`task_orchestrator\` rechaza dependencias no ordenadas antes de ejecutar.

## Contrato \`cyber-ia2-plan-v1\`

Cada plan declara:

- \`objective\`, \`assumptions\`.
- \`knowledge_assessment.available_skills\` y \`knowledge_assessment.gaps\`.
- \`research.required\` y preguntas de investigación.
- Subtareas con IDs únicos, objetivo, descripción y dependencias.
- Playbooks seleccionados y capacidades requeridas.
- Herramientas permitidas por subtarea.
- Evidencias esperadas y criterios de aceptación estructurados.
- Presupuestos de intentos, turnos, llamadas a herramientas y tiempo.
- Condiciones de parada.

La versión actual requiere que el plan esté ordenado topológicamente porque el orquestador es secuencial. El contrato expresa dependencias, pero todavía no implementa ejecución DAG concurrente.

## Ejemplo de composición

\`\`\`python
from agent_runtime import build_ollama_workspace_agent
from task_planner import TaskPlanner
from task_contract import create_task
from task_supervisor import supervise_executor
from task_orchestrator import run_task

agent = build_ollama_workspace_agent(
    agent_id="worker",
    model="MODEL_INSTALLED_IN_OLLAMA",
    workspace="/path/to/workspace",
)

available = {
    item["name"]
    for item in agent.runtime.registry.discover("worker")
}
planner = TaskPlanner(agent.gateway, available_tools=available)
proposal = planner.create_plan(
    "Inspect the source module and report verified findings",
    context={"workspace_scope": "configured workspace"},
)
task = create_task(
    "inspection-001",
    proposal["objective"],
    plan=planner.to_task_steps(proposal),
)
result = run_task(task, supervise_executor(agent, max_attempts=3))
\`\`\`

El ejemplo muestra el cableado de interfaces; requiere Ollama, modelo y workspace configurados. No se ejecuta en CI ni forma parte de las pruebas en frío.

## Investigación

El catálogo contiene \`WEB-RESEARCH\`, pero eso es una plantilla de procedimiento, no un conector. El repositorio aún no tiene un adaptador web de investigación. Por tanto, un plan que declare \`research.required=true\` se bloquea salvo que se configure explícitamente al menos una herramienta de investigación disponible y se asigne a la subtarea. No se simulan búsquedas ni fuentes.

## Qué valida y qué no

El validador independiente demuestra que el plan cumple reglas estructurales y políticas declaradas. No demuestra que:

- La descomposición sea óptima o semánticamente correcta.
- El conocimiento declarado exista realmente en una biblioteca.
- Una fuente o evidencia sea auténtica.
- Un criterio de aceptación mida correctamente el objetivo.
- Una investigación sea suficiente.

La verificación semántica/científica requiere otro componente independiente, evidencia externa y métodos adecuados al dominio. No debe confundirse con la comparación determinista existente.

## Límites de seguridad

- Los playbooks son datos de procedimiento, no permisos ni credenciales.
- El modelo planificador no recibe herramientas.
- El runtime del ejecutor valida las herramientas por agente y la lista permitida por subtarea.
- Una allowlist de subtarea no puede ampliar el catálogo habilitado para el agente.
- Los presupuestos por subtarea solo pueden reducir los límites globales del ejecutor/supervisor.
- El límite temporal se comprueba entre llamadas; no interrumpe a la fuerza una inferencia que ya está en curso.
- Una respuesta del modelo o un resultado \`completed\` no equivale por sí mismo a evidencia auténtica o verdad.
