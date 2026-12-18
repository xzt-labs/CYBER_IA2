# Evidencias e informes

**ID:** `EVIDENCE_REPORTING`  
**Versión:** `0.1.0`  
**Especialista:** ECO + REPORTERO  
**Estado:** draft — inactiva y no ejecutable

Preservar evidencias y generar informes técnicos y ejecutivos trazables.

## Entradas

- alcance
- inventario
- hallazgos y revisión VERITAS
- logs, capturas y hashes
- metodología

## Procedimiento

1. Asignar ID estable a evidencia y hallazgo.
2. Registrar origen, fecha, entorno, activo, versión y alcance.
3. Calcular hashes y proteger originales.
4. Redactar secretos y datos personales innecesarios.
5. Vincular afirmaciones a evidencia primaria y revisión independiente.
6. Separar hechos, inferencias, hipótesis e impactos demostrado/potencial.
7. Generar resumen, metodología, alcance, hallazgos y recomendaciones.
8. Incluir áreas no evaluadas y riesgos residuales.
9. Comprobar coherencia entre resumen y fichas.

## Salidas

- registro de evidencias
- informe técnico
- resumen ejecutivo
- matriz de prioridades
- limitaciones

## Criterios de aceptación

- [ ] Afirmaciones tienen evidencia o etiqueta de hipótesis.
- [ ] Originales íntegros y datos sensibles minimizados.
- [ ] Impacto demostrado separado del potencial.
- [ ] Hallazgos rechazados y áreas no evaluadas documentados.

## Dependencias declaradas

- `workspace.read_text`
- `workspace.write_text`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- No incluir credenciales ni datos innecesarios.
- No alterar ni fabricar evidencias.
- No confirmar hallazgos rechazados por VERITAS.
- Restringir acceso al expediente.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
