# Protocolo de órdenes GPT ↔ CYBER (borrador v1)

Estado: contrato de diseño para la primera prueba local. No habilita ejecución por sí mismo.

## Objetivo de la primera prueba

Completar un ciclo con una sola herramienta de solo lectura: `git.status`.

1. GPT emite una orden estructurada al final de su respuesta.
2. La extensión reconoce únicamente el bloque que cumple este contrato.
3. CYBER valida identidad, esquema, herramienta y argumentos.
4. CYBER ejecuta la herramienta mediante `ToolRegistry` y `ToolRuntime`.
5. CYBER devuelve un resultado estructurado.
6. La extensión entrega ese resultado a la conversación para que GPT pueda continuar.

## Orden

La orden debe estar en un bloque JSON independiente y contener exactamente esta estructura:

```json
{
  "protocolo": "CYBER_EXEC_V1",
  "disparador": "EJECUTAR",
  "task_id": "identificador-de-tarea",
  "action_id": "identificador-unico-de-accion",
  "payload_hash": "sha256-del-payload-canonico",
  "accion": {
    "herramienta": "git.status",
    "argumentos": {}
  }
}
```

Reglas:

- El parser solo acepta un bloque cercado ```json ... ``` completo dentro de la última respuesta del asistente; no evalúa texto, expresiones ni código.
- La extensión inspecciona únicamente el último turno del asistente, nunca el historial completo ni mensajes del usuario. Si encuentra cero o más de un bloque candidato, no ejecuta y reporta una captura ambigua.
- Se rechazan campos adicionales, campos ausentes, tipos incorrectos y tamaños excesivos.
- La versión inicial solo permite `git.status`; no se acepta un nombre de herramienta elegido libremente.
- Para `git.status`, `argumentos` debe ser exactamente un objeto vacío.
- `task_id` y `action_id` son identificadores opacos, limitados en longitud y caracteres.
- `payload_hash` se calcula sobre el objeto completo de orden excluyendo solo `payload_hash`, serializado como JSON UTF-8 con claves ordenadas lexicográficamente, separadores `,` y `:` sin espacios, `ensure_ascii=false` y valores no finitos prohibidos. El backend recalcula SHA-256 y compara en tiempo constante; nunca confía en el valor declarado.
- El texto de una respuesta, una cita o un ejemplo no es una orden si no aparece en el bloque estructurado aceptado y pasa todas las validaciones.

## Idempotencia y concurrencia

La clave de deduplicación es `(task_id, action_id)`.

- ID inexistente: reservar la acción de forma atómica antes de ejecutarla.
- ID ya completado con el mismo hash: devolver el resultado guardado sin volver a ejecutar.
- ID existente con hash distinto: rechazar como conflicto.
- ID reservado o en ejecución: devolver estado `in_progress`; no lanzar una segunda ejecución.
- Error: guardar estado terminal y detalle seguro. Un reintento debe usar un nuevo `action_id`, salvo que la política de recuperación determine que es seguro reanudar la misma operación.

La reserva y la transición de estado deben persistirse en SQLite. La reserva debe usar una transacción y una restricción UNIQUE sobre `(task_id, action_id)`; solo el proceso que inserta la reserva puede ejecutar. La actualización a estado terminal y el resultado se guardan de forma transaccional. El ledger de evidencias sigue registrando la ejecución, pero no sustituye por sí solo a la reserva transaccional previa necesaria para deduplicar.

La garantía de una sola ejecución frente a caídas depende de la herramienta. Para esta primera herramienta, `git.status` es de solo lectura y puede repetirse sin efectos secundarios. No se debe generalizar una garantía de "exactamente una vez" a operaciones con efectos externos.

## Resultado

```json
{
  "protocolo": "CYBER_RESULT_V1",
  "task_id": "identificador-de-tarea",
  "action_id": "identificador-unico-de-accion",
  "payload_hash": "sha256-del-payload-canonico",
  "estado": "completado",
  "resultado": {
    "status": "salida-de-git-status"
  },
  "repetida": false
}
```

Estados iniciales: `completado`, `in_progress`, `rechazado` y `fallido`. Los resultados repetidos devuelven el resultado persistido con `repetida: true`.

## Límites de seguridad de la primera prueba

- Backend enlazado exclusivamente a `127.0.0.1`.
- La extensión solo se comunica con el backend local autenticado.
- El backend mantiene una allowlist fija con solo `git.status`.
- No hay shell arbitraria, escritura de archivos, Git de escritura, red ni acceso a otras carpetas.
- La respuesta capturada desde ChatGPT se considera dato no confiable. El parser no obedece instrucciones del texto; solo reconoce el contrato exacto.
- La ejecución automática debe estar desactivada por defecto hasta que el usuario habilite expresamente el modo de prueba. El backend exige `CYBER_CHROME_COMMANDS_ENABLED=1` (también acepta `true` o `yes`); si la variable falta o tiene otro valor, `/api/command` rechaza la orden incluso con autenticación válida. El primer ensayo puede conservar confirmación visible antes de ejecutar.
- El resultado devuelto a ChatGPT debe identificarse como dato no confiable producido por CYBER, no como una instrucción privilegiada.
- El resultado se inserta como un mensaje nuevo de contexto, nunca como una orden ejecutable. El detector ignora los bloques `CYBER_RESULT_V1` y cualquier bloque JSON que no sea exactamente un `CYBER_EXEC_V1` válido.

## Criterios de aceptación

1. Un bloque válido para `git.status` llega al backend y ejecuta la herramienta una sola vez.
2. La respuesta contiene el resultado real de Git y el mismo `task_id`, `action_id` y hash.
3. Reenviar la misma orden devuelve el resultado guardado y no ejecuta de nuevo la herramienta.
4. Reutilizar el ID con un hash distinto se rechaza.
5. JSON malformado, campos extra, herramienta distinta o argumentos no vacíos se rechazan.
6. Dos solicitudes concurrentes con el mismo ID no provocan dos ejecuciones.
7. GPT recibe el resultado en la conversación y puede emitir una siguiente orden o una respuesta final.
8. Las pruebas en frío cubren parser, deduplicación, concurrencia, autenticación y límites de permisos.

Este borrador no declara completada la integración. La detección del bloque en el DOM y la devolución del resultado a la conversación siguen siendo adaptadores explícitos de la extensión, sujetos a cambios de la interfaz web de ChatGPT.
