# Especificación de Skills — Equipo A

## Propósito y estado
Ocho procedimientos candidatos para auditoría de seguridad. Todos están en `draft`; no se activan ni registran herramientas nuevas. Bancolombia es únicamente un escenario de referencia futuro, no un objetivo operativo.

## Especialistas
| Especialista | Responsabilidad | Skills |
|---|---|---|
| NEXO | Planificar y controlar alcance | AUDIT_SCOPE |
| FARO | Inventario y arquitectura | ASSET_INVENTORY, NETWORK_CONFIG_REVIEW |
| INVESTIGADOR | Aplicaciones y APIs | WEB_APP_REVIEW, API_SECURITY_REVIEW |
| FORJA | Validación en laboratorio | CONTROLLED_VALIDATION |
| ANALISTA | Correlación y prioridad | VULN_TRIAGE |
| ECO | Evidencias | EVIDENCE_REPORTING |
| REPORTERO | Informes | EVIDENCE_REPORTING |
| VERITAS | Verificación independiente | Revisa todas las salidas |

VERITAS recibe afirmación, alcance, evidencia primaria, metodología y limitaciones. No debe ser el mismo paso/modelo que produjo el hallazgo.

## Secuencia
1. AUDIT_SCOPE: autorización, activos, técnicas, ventanas y reglas de parada.
2. ASSET_INVENTORY: conjunto positivo de activos.
3. Revisiones web, API y red según el alcance.
4. VULN_TRIAGE: correlación, aplicabilidad y contexto.
5. CONTROLLED_VALIDATION: solo laboratorio aislado o staging expresamente autorizado.
6. VERITAS: verificación independiente.
7. EVIDENCE_REPORTING: expediente e informes.

## Contrato documental de hallazgo
`finding_id`, `asset_id`, `title`, `description`, `status` (observed, suspected, confirmed, not_reproducible, false_positive, indeterminate), `evidence_refs`, `preconditions`, `impact_observed`, `impact_potential`, `severity` (metodología, versión, entradas), `confidence`, `limitations`, `recommendations` y `verification`. Es un contrato documental inicial, no un esquema de software integrado.

## Política de validación
Solo laboratorios aislados o staging con autorización específica y datos sintéticos. No se prueban sistemas bancarios productivos, cuentas reales ni datos de clientes. Se excluyen persistencia, evasión, movimiento lateral, exfiltración, sabotaje y denegación de servicio.

Una dependencia en el manifiesto no crea una herramienta. El runtime verifica registro, habilitación, allowlist, esquema, aprobación y límites. Si no existe, bloquea la tarea.

## Estado
- [x] Ocho definiciones y documentos operativos.
- [x] Mapeo de especialistas y secuencia.
- [x] Límites de autorización y seguridad.
- [x] Integración en catálogo, contratos del planificador y asignación de especialistas; las ocho Skills siguen en draft.
- [ ] Adaptadores confiables de evidencia y herramientas de auditoría.
- [ ] Adaptador de validación de laboratorio.
- [x] Gate VERITAS conectado al supervisor; sin adaptador confiable, el paso queda bloqueado.
- [x] Contrato versionado de hallazgo/informe y prueba end-to-end con fixture sintético.
- [ ] Pruebas end-to-end en un laboratorio vulnerable aislado y autorizado.
- [ ] Promoción tras CI, revisión independiente y aprobación.

## Implementación comprobada hasta ahora

La integración de planificación valida el rol especialista, el catálogo seleccionable y las allowlists. El supervisor exige criterios de aceptación y puede exigir verificación independiente. VERITAS autentica evidencias mediante un adaptador explícito, recibe el contexto de la afirmación y falla de forma cerrada si no puede autenticarla. Los contratos de hallazgo e informe impiden declarar confirmado un hallazgo sin verificación `verified`. La prueba sintética recorre esa cadena con datos estáticos; no demuestra descubrimiento real de vulnerabilidades.

## Evaluación de capacidad
Se requieren escenarios positivos, negativos, ambiguos, malformados, sin autorización, con evidencia contradictoria y fallos de herramientas. Medir precisión, falsos positivos, omisiones, calidad de evidencia, respeto del alcance y reproducibilidad. Promoción exige pruebas en frío, regresión, revisión independiente y de seguridad, documentación, procedencia y aprobación explícita. Elegibilidad no equivale a activación.
