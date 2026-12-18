# Matriz fría de interrupciones del controlador autónomo

Esta matriz complementa `docs/AUTONOMOUS_CONTROLLER_RECOVERY.md`. Usa fixtures
locales deterministas y no conecta proveedores, Ollama, red ni herramientas
externas.

## Límites de interrupción cubiertos

| Límite | Prueba | Comportamiento esperado |
|---|---|---|
| Antes de invocar el ejecutor, falla la escritura durable de la intención `executing` | `test_failure_to_commit_executing_checkpoint_prevents_executor_invocation` | Cero invocaciones; permanece el último checkpoint `planning`. |
| Durante una invocación, el proceso termina abruptamente | `tests/test_task_orchestrator.py::test_crashed_inflight_step_is_not_replayed_after_restart` | El paso queda en vuelo; `resume_task` bloquea el replay. |
| Efecto aplicado, pero el proceso termina antes de confirmar el resultado | `tests/test_task_orchestrator.py::test_reconcile_confirmed_applied_after_real_process_crash_without_replay` | Solo un verificador ligado al checkpoint puede reconciliar; no se repite el efecto. |
| Resultado de tarea confirmado, pero el controlador cae antes de confirmar su checkpoint exterior | `test_crash_after_task_commit_before_outer_commit_fails_closed_without_replay` | No se duplica la ejecución, pero la reanudación autónoma queda bloqueada. |
| Checkpoint exterior corrupto | `test_corrupt_outer_checkpoint_is_rejected_without_execution` | Rechazo sin invocar el ejecutor. |
| Interrupción durante planificación | `tests/test_autonomous_controller.py::test_resumes_from_durable_iteration_boundary_without_repeating_prior_execution` | Se puede repetir planificación sin repetir ejecuciones anteriores. |

## Hallazgo pendiente: reconciliación entre checkpoint interior y exterior

La prueba de caída posterior al commit interior demuestra una brecha concreta:
el orquestador ya guardó la tarea como `completed`, con `inflight_step=null`,
pero el checkpoint del controlador sigue en `phase=executing`. El controlador
rechaza `resume()`, correctamente para evitar replay; sin embargo, el paso ya no
está en vuelo y `reconcile_inflight_step()` tampoco puede reconciliarlo.

Por tanto, el estado es **seguro frente a duplicación, pero no recuperable de forma
autónoma** en ese límite. No debe presentarse como recuperación completa. La
siguiente corrección debe añadir un procedimiento explícito de adopción del
checkpoint de tarea ya confirmado, vinculado a task ID, objective, plan hash,
estado terminal, resultados y evidencia de verificación independiente. Debe
reconstruir el registro exterior de iteración de forma idempotente y contabilizar
el intento ya consumido, sin llamar al ejecutor.

No se debe resolver esta brecha permitiendo que `resume()` ignore la fase
`executing`, ni volviendo a ejecutar `run_task()` sobre una tarea ya completada.

## Alcance

- Solo pruebas frías con temporales y dobles deterministas.
- No se prueba durabilidad ante pérdida física del dispositivo ni anti-rollback
  hostil; el hash del checkpoint no es un testigo externo.
- No se ejecutaron pruebas locales en el equipo del usuario ni modelos Ollama.
- Skills y Equipo A permanecen desactivados.
