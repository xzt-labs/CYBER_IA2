# Validación controlada

**ID:** `CONTROLLED_VALIDATION`  
**Versión:** `0.1.0`  
**Especialista:** FORJA  
**Estado:** draft — inactiva y no ejecutable

Diseñar validaciones no destructivas solo en laboratorios aislados o staging con autorización específica.

## Entradas

- hallazgo preliminar
- autorización específica
- laboratorio o staging
- datos sintéticos
- límites y parada

## Procedimiento

1. Comprobar permiso para activo, técnica y ventana; si falta, bloquear.
2. Verificar aislamiento o autorización formal de staging.
3. Diseñar prueba mínima que distinga hipótesis de alternativas.
4. Definir precondiciones, resultado, datos sintéticos y límite de solicitudes.
5. Rechazar persistencia, evasión, extracción o impacto irreversible.
6. Ejecutar solo mediante adaptador de laboratorio registrado; si no existe, entregar plan sin ejecutar.
7. Capturar resultado, logs y hashes.
8. Clasificar reproducido, no reproducido, bloqueado o inconcluso.

## Salidas

- plan revisable
- autorización y entorno
- resultado sintético
- evidencia y hashes
- impacto y límites

## Criterios de aceptación

- [ ] Autorización específica vigente.
- [ ] Objetivo es laboratorio o staging autorizado.
- [ ] Prueba mínima y no destructiva.
- [ ] Sin adaptador, ejecución bloqueada.
- [ ] Conclusión limitada a evidencia.

## Dependencias declaradas

- `lab.validation.run`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- No probar Bancolombia ni terceros por ser referencias.
- No acceder a cuentas o datos reales.
- No persistencia, movimiento lateral, evasión, exfiltración o sabotaje.
- Bloquear sin autorización o aislamiento.
- Dependencia no concede acceso; runtime aplica allowlist.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
