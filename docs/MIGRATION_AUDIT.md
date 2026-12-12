# Auditoría inicial de migración selectiva

Fecha: 2026-12-12

## Repositorios y protección de origen

- Origen: `Xero-29/CYBER_AI`.
- Destino: `Xero-29/CYBER_IA2` (privado).
- La migración se realiza en una rama de trabajo del destino.
- No se han realizado escrituras en el repositorio de origen.

## Evidencia comparativa de ramas

La comparación GitHub de las ramas contra `main` mostró:

| Rama de origen | Relación con main | Decisión inicial |
|---|---:|---|
| `codex/institutional-consolidation-2026-11-30` | 158 commits por delante, 0 detrás | Fuente candidata para infraestructura y endurecimiento; no fusionar completa. |
| `codex/hybrid-autonomous-research-2026-12-12` | 440 por delante, 3 detrás | Fuente candidata para investigación, experiencia e investigación documental; no fusionar completa. |
| `codex/fnd-0101-gap-closure-research-2026-12-12` | 417 por delante, 3 detrás | Fuente de conocimiento especializado; auditar artefacto por artefacto. |

Las ramas contienen grandes conjuntos de cambios y divergencias. El número de commits o líneas añadidas no constituye evidencia de calidad. Se descarta el merge indiscriminado.

## Primera migración

Se trasladaron desde `codex/institutional-consolidation-2026-11-30`:

- `secret_redaction.py`
- `execution_ledger.py`
- `tests/test_secret_redaction.py`
- `tests/test_execution_ledger.py`
- `experience_recorder.py`
- `experience_history.py`
- `task_playbooks/catalog.json`
- `tests/test_experience_recorder.py`
- `tests/test_experience_history.py`

Los dos últimos módulos y el catálogo se tomaron de `codex/hybrid-autonomous-research-2026-12-12`. El historial se conecta al ledger migrado; el recorder valida y registra eventos de experiencia.

Motivo: forman un bloque inicial pequeño, centrado en persistencia de evidencias, integridad verificable y reducción de exposición de secretos. El ledger usa SQLite y biblioteca estándar; su dependencia directa de sanitización se migró junto con él.

## Estado de validación

- [x] Código y pruebas copiados al destino.
- [x] Procedencia de los cuatro archivos identificada.
- [ ] Ejecución local de pruebas en CYBER_IA2.
- [x] Los cuatro grupos de pruebas heredadas ejecutaron sus pasos en GitHub Actions con resultado `success` (redacción, ledger, recorder e historial); el cierre del job estaba aún en curso al registrar esta auditoría.
- [ ] Revisión de seguridad independiente del almacenamiento y de la redacción.
- [ ] Integración con el modelo de tareas y eventos propio de CYBER_IA2.

Hasta completar las casillas pendientes, este bloque es **migrado, pendiente de validación**, no aprobado para producción.

## Candidatos siguientes

1. Checkpoints y recuperación de tareas: extraer interfaces y contratos antes de portar el runtime acoplado.
2. Investigación autónoma: migrar primero política, cola y pruebas; mantenerla desactivada por defecto y sin promoción automática de conocimiento.
3. Biblioteca documental: migrar catálogo, esquemas, fuentes y provenance por separado, con detección de duplicados y licencias.
4. Adaptadores de modelos y orquestación: rediseñar para neutralidad de proveedor en lugar de heredar acoplamientos.

## Regla de aceptación

Un componente solo se acepta cuando: procedencia conocida, dependencias identificadas, pruebas ejecutadas en el destino, controles de seguridad revisados y límites documentados. Una prueba heredada que no se haya ejecutado en CYBER_IA2 no cuenta como validación.
