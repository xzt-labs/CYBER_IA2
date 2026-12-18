# Recuperación del controlador autónomo

## Estado persistido

`AutonomousTaskController` mantiene un checkpoint separado del checkpoint de cada tarea/iteración. Se conserva:

- Identidad y objetivo del proceso autónomo.
- Contexto base y contexto acumulado de replanificación (con redacción de secretos).
- Iteración actual, historial de iteraciones e investigaciones.
- Huellas de planes ya intentados para impedir repeticiones después de reiniciar.
- Presupuesto acumulado de invocaciones de ejecutores y tiempo de ejecución contabilizado.
- Fase del controlador y, durante ejecución, el ID de la tarea activa.

Los checkpoints usan el formato íntegro de `recovery_checkpoint` y se guardan bajo `<checkpoint_root>/autonomous_controller/`, separados de los checkpoints de tareas.

## Reanudación

En un límite seguro entre iteraciones:

```python
result = controller.resume("task-id")
```

El controlador restaura el contexto, las investigaciones, los planes vistos y el presupuesto de invocaciones. No vuelve a ejecutar iteraciones ya terminadas.

Una interrupción durante planificación puede repetir la generación de texto: el planificador no dispone de herramientas y no realiza efectos externos.

## Ejecución interrumpida: no replay automático

Si el checkpoint registra la fase `executing`, `resume()` se niega a continuar automáticamente. El checkpoint de la tarea puede conservar un `inflight_step` cuyo resultado sea incierto. Primero debe usarse el procedimiento de reconciliación del orquestador, con un verificador explícito vinculado al task ID, step ID y hash del checkpoint. No se permite inferir que la operación no ocurrió ni volver a invocarla.

Esta es una frontera intencional de seguridad: la recuperación automática solo ocurre cuando el controlador sabe que está entre iteraciones. La reconciliación de una operación externa requiere evidencia independiente.

## Límites de presupuesto

- `max_actions` cuenta invocaciones del ejecutor, incluidos fallos y reintentos del supervisor.
- `max_iterations` limita ciclos de planificación y, por tanto, las oportunidades de investigación/replanificación.
- `max_attempts` limita intentos por subtarea.
- Los turnos de modelo y llamadas a herramientas siguen bajo los límites declarados por cada ejecutor especialista y los adaptadores que usa.

No existe todavía un contador global común de tokens, turnos de modelo o llamadas a herramientas que abarque planificador, investigador y todos los proveedores. Los contadores de llamadas anteriores son unidades distintas y no deben sumarse como si fueran tokens o turnos. No se debe interpretar `action_count` como ese contador.

## Garantías y límites

- Los checkpoints detectan corrupción accidental mediante hash; no son un anclaje anti-rollback frente a un administrador local hostil.
- La redacción reduce el riesgo de persistir credenciales, pero los consumidores deben seguir evitando incluir secretos en objetivos o contexto.
- El presupuesto de tiempo contabiliza los segmentos de ejecución confirmados en checkpoints; no es un reloj confiable ni un límite de seguridad temporal.
- La recuperación no habilita Skills, proveedores de confianza ni adaptadores de laboratorio.
