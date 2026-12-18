# Revisión de APIs

**ID:** `API_SECURITY_REVIEW`  
**Versión:** `0.1.0`  
**Especialista:** INVESTIGADOR  
**Estado:** draft — inactiva y no ejecutable

Evaluar contratos y código de APIs, especialmente identidad, autorización por objeto y exposición de datos.

## Entradas

- alcance API
- OpenAPI/GraphQL
- handlers y middleware
- roles sintéticos
- registros autorizados

## Procedimiento

1. Verificar endpoints en alcance.
2. Catalogar operaciones, parámetros, roles y datos.
3. Revisar autenticación, autorización por función/objeto y separación de tenants.
4. Analizar validación, paginación, errores, límites y exposición.
5. Revisar ciclo de vida de tokens.
6. Relacionar con OWASP API Security y CWE cuando proceda.
7. Diseñar pruebas sintéticas para laboratorio autorizado.
8. Documentar cobertura y omisiones.

## Salidas

- inventario de endpoints
- matriz endpoint-rol-permiso
- hallazgos y evidencias
- casos sintéticos

## Criterios de aceptación

- [ ] Matriz cubre operaciones y roles.
- [ ] Hallazgos de autorización tienen evidencia.
- [ ] No consultar datos reales de otros usuarios.
- [ ] Endpoints no probados se marcan no evaluados.

## Dependencias declaradas

- `workspace.read_text`
- `workspace.search_text`

Las dependencias no registran herramientas ni conceden permisos. El runtime debe comprobar registro, habilitación, allowlist y aprobación; dependencias inexistentes bloquean la ejecución.

## Restricciones de seguridad

- No invocar APIs fuera de alcance.
- No usar tokens o cuentas productivas.
- No extracción masiva ni pruebas de carga.
- Pruebas activas requieren permiso y entorno.

## Activación

Definición declarativa sin código ejecutable. No se incorpora al catálogo activo ni amplía el alcance de una tarea. Requiere pruebas, revisión independiente, revisión de seguridad, procedencia y aprobación explícita.
