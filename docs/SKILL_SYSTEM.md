# Sistema modular de Skills

## Estado

Primera base del sistema: contrato declarativo, adaptador de lectura del catálogo
existente y constructor de paquetes candidatos. No implementa todavía activación,
ejecución dinámica, distribución ni aprendizaje automático de Skills.

## Separación de responsabilidades

- `task_planner.py` propone subtareas y referencias a Skills conocidas.
- `plan_validator.py` valida referencias contra el catálogo y aplica la allowlist
  real de herramientas del agente.
- `skill_registry.py` ofrece una interfaz de lectura sobre
  `task_playbooks/catalog.json`. No mantiene una segunda copia del catálogo.
- `skill_contract.py` valida definiciones declarativas versionadas.
- `skill_builder.py` genera paquetes candidatos para revisión.
- `task_orchestrator.py`, `task_supervisor.py` y el verificador independiente
  conservan la ejecución, aceptación y verificación.

## Ciclo de vida previsto

1. **Template:** procedimiento existente en el catálogo; no acredita capacidad.
2. **Draft:** paquete candidato generado y todavía inactivo.
3. **Validated:** contrato, pruebas, regresión, revisión independiente y seguridad
   superados con evidencia trazable.
4. **Approved:** operador autoriza expresamente su incorporación.
5. **Active:** se registra para que el planificador pueda seleccionarlo, siempre
   sujeto a herramientas disponibles y permisos del agente.
6. **Deprecated:** deja de ofrecerse para planes nuevos, conservando historial.

Esta entrega implementa Template y Draft, y evalúa los requisitos de promoción.
No implementa la transición a Active. La elegibilidad no activa una Skill.

## Contrato declarativo

El esquema `cyber-ia2-skill-v1` exige identidad y versión, objetivo, entradas,
pasos, salidas, aceptación, herramientas declaradas y restricciones de seguridad.
Rechaza campos desconocidos, identificadores inseguros, versiones no semánticas,
listas vacías, duplicados y herramientas fuera de la allowlist suministrada.

Las Skills no contienen código ejecutable. Los nombres de herramientas describen
dependencias, pero nunca otorgan permisos. El runtime sigue siendo la autoridad
para cada invocación.

## Construcción de candidatos

`build_candidate` escribe una carpeta inmutable bajo una raíz elegida por el
operador con:

- `manifest.json`: contrato y estado draft.
- `SKILL.md`: procedimiento legible.
- `VALIDATION.json`: estado inicial candidate_only.

No sobrescribe candidatos existentes. El constructor no modifica el catálogo
activo ni carga módulos, scripts, comandos o plugins de la Skill.

## Promoción

La evaluación exige booleanos explícitos para pruebas en frío, regresión, revisión
independiente, revisión de seguridad, documentación, procedencia y aprobación
del operador. Un dato ausente no se considera aprobado.

Incluso cuando todos los controles pasan, el resultado es
`eligible_for_operator_review`; no activa ni registra la Skill. La futura
integración de promoción debe actualizar el catálogo mediante una operación
separada, auditable y con control de versiones.

## Limitaciones y siguiente fase

- El planificador actual consume plantillas del catálogo existente; los drafts no
  aparecen automáticamente como Skills disponibles.
- No se ejecutan instrucciones de una Skill como código.
- No se conceden permisos desde metadatos de Skill o salida del modelo.
- La evaluación de promoción es un gate lógico, no sustituye CI ni una revisión real.
- El sistema de secuencias continúa siendo secuencial; no añade DAG ni concurrencia.
- La reanudación del controlador padre después de una caída sigue siendo una
  limitación documentada en `docs/AUTONOMOUS_CONTROL.md`.

La siguiente fase deberá integrar activación aprobada, referencias a Skills en
contratos de tareas y una prueba de extremo a extremo que planifique, ejecute,
verifique y conserve una Skill de ejemplo sin saltarse los límites existentes.
