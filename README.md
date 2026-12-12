# CYBER_IA2

Plataforma agéntica modular, verificable y agnóstica de proveedores y modelos.

Estado: fundación arquitectónica en construcción. La migración desde CYBER_AI es selectiva y basada en evidencia. El repositorio original no se modifica.

## Capacidades en la rama de trabajo

- Contrato versionado de tareas y checkpoints verificables.
- Orquestación secuencial con recuperación.
- Gateway neutral de modelos con adaptador inicial para Ollama.
- Registro y descubrimiento de herramientas por agente.
- Validación de entradas/salidas, permisos y aprobación para operaciones sensibles.
- CI con pruebas unitarias de los contratos y adaptadores.

Consulta [la arquitectura](docs/ARCHITECTURE.md) y la [auditoría de migración](docs/MIGRATION_AUDIT.md).

**Estado de integración:** el gateway Ollama está implementado, pero requiere un servidor Ollama accesible y un modelo instalado para inferencia real. El runtime de herramientas está conectado a agentes mediante handlers inyectados; todavía no se han añadido conectores reales para filesystem, web, GitHub, bases de datos ni servicios externos. La CI prueba los flujos con dobles deterministas, no con servicios reales.
