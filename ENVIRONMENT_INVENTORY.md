# Inventario local de herramientas

El inventario es el primer paso del proceso de auditoría de skills. Se ejecuta
en el equipo del usuario y produce evidencia sobre el entorno real, sin instalar
ni configurar dependencias.

## Ejecución

Desde la raíz del repositorio:

```bash
python3 tools/environment_inventory.py
python3 tools/environment_inventory.py --json > /tmp/cyber_ia2_environment_inventory.json
```

El JSON registra sistema, versión de Python, CPU lógica, memoria disponible,
espacio del workspace, presencia/ruta/versión de herramientas y disponibilidad
de módulos Python.

## Límites de seguridad

- Solo usa la biblioteca estándar de Python.
- No ejecuta shell ni acepta comandos arbitrarios.
- Las consultas de versión usan una lista fija de ejecutables y argumentos,
  con timeout de dos segundos.
- No instala paquetes, no modifica configuración y no realiza escaneos,
  capturas, conexiones ni pruebas ofensivas.
- La presencia de un binario o módulo no demuestra que funcione, tenga permisos
  suficientes o satisfaga una skill. Cada requisito deberá validarse aparte.

## Uso en auditoría de skills

Por cada skill candidata se compararán sus requisitos documentados con este
inventario. Se registrarán por separado documentación, herramientas, versiones,
configuración, permisos, datos auxiliares, infraestructura, riesgos y pruebas.
Una dependencia ausente deja la skill como pendiente/bloqueada; no se sustituye
silenciosamente por una simulación.
