# Inventario de activos

**ID:** `ASSET_INVENTORY`  
**Versión:** `0.1.0`  
**Especialista:** FARO  
**Estado:** draft — inactiva y no ejecutable

Consolidar inventarios de activos autorizados manteniendo procedencia y confianza.

## Entradas

- alcance aprobado
- inventarios del propietario
- resultados autorizados
- tipos y criticidad

## Procedimiento

1. Cargar versión del alcance.
2. Normalizar identificadores conservando valor y fuente.
3. Clasificar aplicaciones, APIs, dominios, redes, repositorios y entornos.
4. Asociar propietario, criticidad, dependencias y procedencia.
5. Distinguir confirmado, candidato, excluido, tercero y no verificable.
6. Identificar duplicados e inconsistencias.
7. Usar herramientas solo sobre el conjunto positivo.
8. Emitir inventario versionado sin añadir activos fuera de alcance.

## Salidas

- inventario normalizado
- relaciones y dependencias
- estado de alcance y confianza
- inconsistencias

## Criterios de aceptación

- [ ] Cada activo tiene fuente y estado de alcance.
- [ ] Candidatos no se presentan como confirmados.
- [ ] Duplicados conservan referencias.
- [ ] No se sondean activos no incluidos.

## Dependencias declaradas

- `workspace.read_text`
- `network.snapshot`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- network.snapshot no autoriza diagnóstico remoto.
- No enumerar activamente con esta skill.
- No inferir titularidad por DNS, certificados o ASN.
- Proteger datos.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
