# Revisión de red

**ID:** `NETWORK_CONFIG_REVIEW`  
**Versión:** `0.1.0`  
**Especialista:** FARO  
**Estado:** draft — inactiva y no ejecutable

Revisar diagramas, configuraciones y diagnósticos permitidos sin escanear redes externas por defecto.

## Entradas

- alcance de red
- diagramas y reglas
- configuraciones y salidas
- inventario de servicios
- políticas

## Procedimiento

1. Comprobar segmentos y servicios en alcance.
2. Construir mapa desde diagramas y salidas verificables.
3. Revisar segmentación, rutas, reglas amplias y servicios innecesarios.
4. Examinar DNS, TLS, VPN y administración remota con datos disponibles.
5. Separar configuración observada, declarada e inferida.
6. Priorizar dependencias para revisión adicional.
7. Validar activamente solo con autorización, ventana y límites.
8. Registrar fuentes y áreas no visibles.

## Salidas

- mapa lógico
- matriz segmento-servicio-control
- observaciones y evidencias
- brechas

## Criterios de aceptación

- [ ] Observación ligada a configuración concreta.
- [ ] No afirmar exposición externa por una ruta local.
- [ ] Hechos e inferencias separados.
- [ ] No escaneo sin permiso específico.

## Dependencias declaradas

- `workspace.read_text`
- `network.snapshot`
- `network.routes`
- `network.dns`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- Diagnóstico local no autoriza pruebas remotas.
- No modificar rutas, DNS, firewall o interfaces.
- No escanear puertos ni rangos.
- Detener ante riesgo de conectividad.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
