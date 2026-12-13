# Planificador principal: contrato y límites

## Estado de esta fase

Se añade el contrato cyber-ia2-plan-v1 y un adaptador basado en ModelGateway.
El planificador devuelve un DAG propuesto; no ejecuta herramientas, no concede
permisos y no modifica el estado de una tarea.

## Conocimiento y Skills

El llamador proporciona inventarios explícitos de capacidades con referencias
de evidencia, Skills y herramientas disponibles. El modelo solo puede referenciar
capacidades incluidas, seleccionar Skills con estado validated y solicitar
herramientas incluidas en la allowlist.

El inventario es entrada confiable del runtime, no una afirmación libre del
modelo. Esta rama todavía no contiene un registro productivo de competencias,
un gestor de Skills auditadas ni una biblioteca RAG conectada. Esta fase no
simula esas capacidades. Sin evidencia suficiente no se permite declarar
capacidad suficiente.

Una brecha activa research_required y exige preguntas investigables. La
ejecución real de investigación es una fase posterior.

## Contrato de subtarea

Cada subtarea declara ID, objetivo, dependencias, alcance, restricciones,
herramientas permitidas, acceptance.checks, evidencias, límite de intentos,
timeout, riesgo, condiciones de parada y dos métodos independientes de
verificación. El validador rechaza dependencias inexistentes, IDs duplicados
y ciclos.

Dos métodos declarados no prueban por sí mismos independencia real; la futura
capa de evidencia deberá comprobar procedencia y dependencia entre fuentes.

## Frontera de confianza

La propuesta del modelo es dato no confiable. validate_plan comprueba estructura,
inventarios, DAG, criterios y límites. La autorización final permanece en
ToolRuntime y en las políticas del runtime, en cada invocación. Una Skill no
concede permisos.

ModelTaskPlanner llama al gateway sin herramientas. La salida debe ser JSON
estricto; respuestas inválidas se rechazan sin ejecutar.

## Integración pendiente

El orquestador actual ejecuta secuencialmente el primer paso pendiente y no
interpreta depends_on. No se debe pasar un DAG a run_task hasta implementar
y probar selección de nodos listos, persistencia por nodo, reconciliación,
bloqueo de descendientes, replanificación y persistencia de cada intento del
supervisor. La primera integración será secuencial; no implica paralelismo.

## Pruebas

tests/test_task_planner.py cubre DAG, inventarios, herramientas, Skills,
aceptación, verificación multisource y frontera de salida del modelo. No
prueba inferencia real de Ollama ni investigación web real.
