# CYBER_IA2

Plataforma agéntica modular, verificable y agnóstica de proveedores y modelos.

Estado: fundación arquitectónica en construcción. La migración desde CYBER_AI es selectiva y basada en evidencia. El repositorio original no se modifica.

## Capacidades en la rama de trabajo

- Contrato versionado de tareas y checkpoints verificables.
- Orquestación secuencial con recuperación.
- Gateway neutral de modelos con adaptador inicial para Ollama.
- Registro y descubrimiento de herramientas por agente.
- Validación de entradas/salidas, permisos y aprobación para operaciones sensibles.
- Herramientas locales para listar, leer y buscar archivos dentro de un workspace configurado.
- Herramientas Git de solo lectura: estado, resumen del diff y commits recientes.
- CI con pruebas unitarias de contratos y adaptadores.

Consulta [la arquitectura](docs/ARCHITECTURE.md) y la [auditoría de migración](docs/MIGRATION_AUDIT.md).

**Estado de integración:** Ollama requiere un servidor accesible y un modelo instalado para inferencia real. Los adaptadores de workspace/Git se conectan a un directorio local cuando el runtime los registra. No se han añadido aún conectores para web, GitHub API, bases de datos ni servicios externos. La CI prueba el workspace en un directorio temporal y usa dobles deterministas para el gateway; no prueba el equipo local del usuario.
