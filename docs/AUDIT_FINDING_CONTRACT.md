# Contratos de hallazgos e informes del Equipo A

## Estado

Este módulo valida estructura y consistencia documental. No descubre vulnerabilidades, no calcula por sí solo el impacto real y no sustituye la verificación independiente de VERITAS.

## Hallazgo

El contrato `cyber-ia2-audit-finding-v1` conserva:
- Identidad del hallazgo y activo dentro del alcance.
- Descripción, precondiciones y referencias a evidencia.
- Impacto observado separado del impacto potencial.
- Severidad junto con metodología, versión y entradas usadas.
- Confianza numérica, limitaciones y recomendaciones.
- Estado y resultado de verificación independiente.

Reglas obligatorias:
- `confirmed` requiere `verification.status=verified`, identificador de verificador y SHA-256 del informe de verificación.
- `false_positive` requiere `rejected`.
- `not_reproducible` e `indeterminate` requieren `indeterminate`.
- Todo hallazgo debe referenciar al menos una evidencia.
- No se permite inferir severidad sin registrar la metodología y sus entradas.

## Informe

El contrato `cyber-ia2-audit-report-v1` exige alcance, referencia de autorización, activos incluidos y excluidos, metodología versionada, fecha con zona horaria, resumen, limitaciones y hallazgos validados.

El validador rechaza:
- Activos simultáneamente incluidos y excluidos.
- Hallazgos que apunten a activos fuera del alcance.
- IDs de hallazgo duplicados.
- Campos desconocidos o ausentes y datos malformados.

## Límites

El validador no confirma la autenticidad de los archivos referenciados; solo valida sus identificadores y el estado VERITAS declarado. La autenticación de fuentes sigue siendo responsabilidad del adaptador confiable de evidencia. La generación del informe debe conservar las referencias originales y nunca transformar un hallazgo sospechado o indeterminado en confirmado.

Las pruebas de este contrato usan exclusivamente datos sintéticos. No se ejecutan escaneos, explotación ni conexiones a sistemas reales.
