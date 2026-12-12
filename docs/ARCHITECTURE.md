# Arquitectura base de CYBER_IA2

## Principios

- Núcleo agnóstico de modelos, proveedores y hardware.
- Interfaces explícitas entre tareas, agentes, herramientas, memoria y conocimiento.
- Evidencia persistente, trazable y verificable para cada ejecución.
- Skills y playbooks portables entre modelos.
- Aprendizaje híbrido: resultados observados no equivalen a conocimiento aprobado.
- Investigación autónoma desactivada por defecto, con cuotas, límites, revisión y trazabilidad.
- Ejecución de herramientas aislada y con permisos mínimos.
- Cambios incrementales en ramas; `main` no recibe migraciones sin revisión y pruebas.

## Capas previstas

1. **Core contracts**: identificadores, tareas, estados, eventos, resultados y errores.
2. **Orchestration**: planificación, delegación, continuidad y recuperación.
3. **Model gateway**: adaptadores intercambiables y capacidades declaradas.
4. **Tool runtime**: registro, políticas, sandbox y validación de resultados.
5. **Evidence & experience**: ledger append-only, historial, evidencias y análisis de fallos.
6. **Task continuity**: checkpoints verificables, registro de modelos activos, barrera fail-closed antes de descargar modelos y restauración del estado.
6. **Knowledge**: biblioteca, procedencia, licencias, indexación y recuperación.
7. **Skills**: procedimientos versionados, ejemplos, criterios de aceptación y regresiones.
8. **Learning & research**: propuestas de mejora, experimentación controlada y revisión humana.
9. **Operations**: configuración, observabilidad, cuotas, backups y pruebas.

## Estado real

Implementado y probado en CI en la rama de migración:

- Ledger de ejecución SQLite con cadena SHA-256 y sanitización de secretos.
- Recorder e historial de experiencias y catálogo de playbooks.
- I/O seguro para almacenamiento privado y escritura atómica.
- Checkpoints de recuperación con validación de esquema, SHA-256 y registro de modelos activos; barrera fail-closed antes de una descarga.

Pendiente de implementación: integración de esa barrera con un runtime real de modelos, restauración de estado de tareas dentro del orquestador, contratos de proveedor, sandbox de herramientas, biblioteca documental y motor de investigación autónoma. Las pruebas CI de los módulos aislados no acreditan esas integraciones.
