# Priorización de vulnerabilidades

**ID:** `VULN_TRIAGE`  
**Versión:** `0.1.0`  
**Especialista:** ANALISTA  
**Estado:** draft — inactiva y no ejecutable

Correlacionar observaciones con advisories y estándares, estimar severidad y reducir falsos positivos.

## Entradas

- observaciones y evidencias
- inventario y criticidad
- versiones exactas
- advisories
- contexto y controles

## Procedimiento

1. Normalizar observaciones y agrupar duplicados conservando fuentes.
2. Verificar componente, versión y condiciones afectadas.
3. Clasificar CVE aplicable, probable, no aplicable o indeterminado.
4. Relacionar CWE/OWASP solo con sustento.
5. Estimar CVSS con versión y entradas registradas.
6. Separar riesgo empresarial e impacto demostrado.
7. Clasificar confirmado, probable, no reproducible, falso positivo o indeterminado.
8. Priorizar con justificación y evidencia faltante.

## Salidas

- hallazgos normalizados
- matriz CVE/CWE
- severidad y riesgo
- confianza y brechas
- prioridad

## Criterios de aceptación

- [ ] No asignar CVE por similitud superficial.
- [ ] Registrar versión y entradas CVSS.
- [ ] Separar severidad técnica y riesgo empresarial.
- [ ] Datos ausentes producen indeterminado.

## Dependencias declaradas

- `workspace.read_text`
- `workspace.search_text`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- No afirmar explotación sin evidencia.
- No inventar puntuaciones o versiones.
- Preferir advisories primarios.
- No exponer secretos.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
