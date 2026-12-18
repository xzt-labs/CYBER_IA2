# Sistema modular de Skills

## Estado

El sistema combina plantillas del catálogo histórico con paquetes declarativos de auditoría. El catálogo histórico sigue siendo la fuente de plantillas preexistente; el catálogo de Equipo A es una colección versionada separada con control de ciclo de vida. No se ejecutan instrucciones de Skills como código.

## Separación de responsabilidades

- `task_planner.py` propone subtareas y referencias a Skills disponibles; también informa al modelo de candidatos draft que no puede seleccionar.
- `plan_validator.py` valida referencias contra el catálogo seleccionable, verifica allowlists reales y exige que las herramientas declaradas por una Skill seleccionada aparezcan en la allowlist de la subtarea. También exige que el rol de cada subtarea coincida con el especialista declarado por la Skill; las Skills multirrol solo admiten las alternativas enumeradas.
- `skill_registry.py` ofrece lectura sobre `task_playbooks/catalog.json`.
- `audit_skill_registry.py` valida manifiestos del Equipo A, contiene rutas dentro de la raíz del catálogo, conserva la asignación de especialistas y separa candidatos de Skills activas.
- `agent_executor.py` vuelve a resolver las Skills activas antes de ejecutar cada paso, incorpora sus restricciones de seguridad al contexto y bloquea la ejecución si faltan herramientas declaradas en la allowlist del paso.
- `skill_contract.py` valida definiciones declarativas versionadas.
- `skill_builder.py` genera paquetes candidatos para revisión.
- `task_orchestrator.py`, `task_supervisor.py` y el verificador independiente conservan ejecución, aceptación y verificación.

## Ciclo de vida

1. **Template:** procedimiento existente en el catálogo histórico.
2. **Draft:** paquete candidato visible para el planificador como información, no seleccionable.
3. **Validated:** pruebas en frío y regresión, revisión independiente y de seguridad, documentación y procedencia demostradas.
4. **Approved:** aprobación explícita del operador.
5. **Active:** solo entonces entra en el catálogo seleccionable.
6. **Deprecated:** deja de ofrecerse en planes nuevos.

La lectura de catálogos no activa Skills. La promoción sigue siendo una operación separada, auditable y con control de versiones.

## Integración del planificador

`AuditSkillRegistry.list_candidates()` muestra los ocho paquetes actuales con `selectable=false`. `as_active_catalog()` solo devuelve Skills cuando se cumplen simultáneamente:
- El catálogo declara `activation: approved`.
- El manifiesto y el catálogo coinciden en `lifecycle: active`.
- La entrada declara `approved: true`.
- Cada control `cold_tests_passed`, `regression_tests_passed`, `independent_review_passed`, `security_review_passed`, `documentation_complete`, `provenance_recorded` y `operator_approved` es explícitamente `true`.

El rol de especialista se conserva desde el catálogo. La validación determinista impide que el planificador asigne una Skill activa a un agente distinto del declarado; para una Skill multirrol, el rol debe ser una de las alternativas explícitas. El rol nunca concede herramientas: las allowlists del paso y del runtime siguen siendo obligatorias.

Actualmente las ocho Skills de Equipo A permanecen en `draft`, por lo que NEXO puede conocer su existencia, pero no asignarlas como capacidades activas.

## Seguridad y límites

- Las Skills son datos de procedimiento, no código, permisos ni credenciales.
- El modelo planificador no recibe herramientas.
- El runtime vuelve a validar cada invocación según el agente y la subtarea.
- Las pruebas activas requieren autorización específica y un laboratorio aislado o staging aprobado.
- Bancolombia es solo un escenario de referencia futuro; no es objetivo de pruebas.
- Si falta un adaptador, autorización o herramienta declarada, la ejecución debe bloquearse.

## Validación

CI ejecuta el contrato y constructor de Skills, pruebas del registro de auditoría, validación del planificador y regresión del planificador. Estas pruebas verifican el comportamiento del software; no demuestran que un modelo ya domine auditorías reales.

La siguiente etapa separada será la prueba integral en un laboratorio deliberadamente vulnerable, con herramientas de lectura y validación de alcance limitadas, verificación independiente y reporte reproducible.
