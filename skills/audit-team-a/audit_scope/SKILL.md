# Alcance de auditoría

**ID:** `AUDIT_SCOPE`  
**Versión:** `0.1.0`  
**Especialista:** NEXO  
**Estado:** draft — inactiva y no ejecutable

Establecer alcance verificable y autorización antes de toda actividad técnica.

## Entradas

- objetivo
- autorización verificable
- activos y técnicas permitidas
- exclusiones, ventanas y límites

## Procedimiento

1. Identificar solicitante, propietario y autorizante.
2. Comprobar activos, técnicas y vigencia del permiso.
3. Separar activos incluidos, excluidos y terceros.
4. Definir límites, ventanas, datos sintéticos y reglas de parada.
5. Resolver ambigüedades; nunca inferir permiso por DNS, marca o accesibilidad.
6. Bloquear actividad activa si falta autorización vigente y específica.
7. Bloquear la actividad si la autorización está ausente, expirada, revocada o fuera de vigencia.
8. Revalidar alcance antes de cada fase.

## Salidas

- contrato versionado
- lista positiva y negativa de activos
- técnicas permitidas y reglas de parada

## Criterios de aceptación

- [ ] Cada activo tiene inclusión demostrable.
- [ ] El permiso vigente cubre la técnica prevista.
- [ ] Terceros y activos ambiguos quedan excluidos.
- [ ] Sin permiso completo no hay actividad activa.
- [ ] La autorización no está expirada ni revocada durante la actividad.

## Dependencias declaradas

- `workspace.read_text`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- Accesibilidad pública no equivale a autorización.
- No ampliar alcance por descubrimiento.
- Detener ante impacto inesperado.
- Minimizar datos sensibles.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
