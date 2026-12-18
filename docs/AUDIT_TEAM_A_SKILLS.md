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
5. CONTROLLED_VALIDATION: solo laboratorio aislado y expresamente autorizado.
6. VERITAS: verificación independiente.
7. EVIDENCE_REPORTING: expediente e informes.

## Contrato documental de hallazgo
`finding_id`, `asset_id`, `title`, `description`, `status` (observed, suspected, confirmed, not_reproducible, false_positive, indeterminate), `evidence_refs`, `preconditions`, `impact_observed`, `impact_potential`, `severity` (metodología, versión, entradas), `confidence`, `limitations`, `recommendations` y `verification`.

## Política de validación
La implementación actual solo opera sobre fixtures en memoria con datos sintéticos. No se prueban sistemas bancarios productivos, cuentas reales ni datos de clientes. Se excluyen persistencia, evasión, movimiento lateral, exfiltración, sabotaje y denegación de servicio.

Una dependencia en el manifiesto no crea una herramienta. El runtime verifica registro, habilitación, allowlist, esquema, aprobación y límites. Si no existe, bloquea la tarea.

## Estado
- [x] Ocho definiciones y documentos operativos.
- [x] Mapeo de especialistas y secuencia.
- [x] Límites de autorización y seguridad.
- [x] Integración en catálogo, contratos del planificador y asignación de especialistas; las ocho Skills siguen en draft.
- [x] Contrato versionado de autorización con vigencia, activos, técnicas, límites y reglas de parada.
- [x] Adaptador sintético de solo lectura sobre fixtures en memoria.
- [ ] Adaptador de autenticación criptográfica/registro de autorizaciones y revocación.
- [ ] Adaptador de laboratorio aislado con atestación externa; no existe ejecución de red.
- [x] Gate VERITAS conectado al supervisor; sin adaptador confiable, el paso queda bloqueado.
- [x] Contrato versionado de hallazgo/informe y prueba end-to-end con fixture sintético.
- [ ] Pruebas end-to-end en un laboratorio vulnerable aislado y autorizado.
- [ ] Promoción tras CI, revisión independiente y aprobación.

## Implementación comprobada hasta ahora

La integración de planificación valida el rol especialista, el catálogo seleccionable y las allowlists. El supervisor exige criterios de aceptación y puede exigir verificación independiente. VERITAS autentica evidencias mediante un adaptador explícito, recibe el contexto de la afirmación y falla de forma cerrada si no puede autenticarla. Los contratos de hallazgo e informe impiden declarar confirmado un hallazgo sin verificación `verified`.

El nuevo adaptador no realiza actividad de red ni demuestra descubrimiento de vulnerabilidades. El verificador de autorización es una frontera de confianza externa; el test usa una función determinista de fixture, no una firma ni identidad real. Véase `docs/LAB_AUTHORIZATION_AND_SYNTHETIC_ADAPTER.md`.

## Evaluación de capacidad
Se requieren escenarios positivos, negativos, ambiguos, malformados, sin autorización, con evidencia contradictoria y fallos de herramientas. Medir precisión, falsos positivos, omisiones, calidad de evidencia, respeto del alcance y reproducibilidad. Promoción exige pruebas en frío, regresión, revisión independiente y de seguridad, documentación, procedencia y aprobación explícita. Elegibilidad no equivale a activación.


## Promoción autenticada (cierre estructural)

Los valores `approved`, `activation` y las comprobaciones booleanas son requisitos declarativos, no una autoridad de promoción. `AuditSkillRegistry` solo expone Skills activas cuando recibe una clave pública Ed25519 de promoción provisionada fuera del repositorio y valida `activation_signature` sobre el catálogo canónico. La firma incluye `package_digests`, con SHA-256 del manifiesto y del documento `SKILL.md` de cada paquete. Cambiar cualquiera de esos bytes invalida la aprobación.

La clave pública se inyecta explícitamente mediante `AuditSkillRegistry(..., activation_public_key=...)` o `load_skill_catalog(..., audit_skill_activation_public_key=...)`. Sin clave fijada, firma válida o hashes coincidentes, el catálogo activo es vacío. No se incluye una clave raíz de producción en el repositorio y esta PR no activa Equipo A. La firma usa separación de dominio `CYBER_IA2_AUDIT_SKILL_ACTIVATION_V1\\x00`; una firma creada para otro protocolo no es válida para promover Skills. El `TaskPlanner` de ejecución no expone un parámetro para inyectar esta raíz y el ejecutor vuelve a cargar el catálogo sin clave, de modo que la inyección de un catálogo de prueba no constituye una ruta de activación operativa. Sigue pendiente diseñar y auditar el aprovisionamiento administrado de la clave raíz en el deployment.
