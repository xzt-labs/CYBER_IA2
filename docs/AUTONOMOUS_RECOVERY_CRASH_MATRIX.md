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
| Resultado de tarea confirmado, pero el controlador cae antes de confirmar su checkpoint exterior | `test_crash_after_task_commit_before_outer_commit_fails_closed_without_replay` | El controlador adopta el resultado interno solo si bindings, plan, intentos y verificación pasan; no repite la ejecución. |
| Checkpoint hijo vinculado a otro padre o con plan alterado | `test_adoption_rejects_child_checkpoint_bound_to_another_parent`, `test_adoption_rejects_child_plan_fingerprint_mismatch` | Rechazo sin ejecutar. |
| Checkpoint exterior corrupto | `test_corrupt_outer_checkpoint_is_rejected_without_execution` | Rechazo sin invocar el ejecutor. |
| Interrupción durante planificación | `tests/test_autonomous_controller.py::test_resumes_from_durable_iteration_boundary_without_repeating_prior_execution` | Se puede repetir planificación sin repetir ejecuciones anteriores. |

## Adopción del checkpoint interior confirmado

La brecha identificada en la primera versión de esta matriz se aborda en la
rama de seguimiento: cuando el orquestador ya confirmó la tarea hija como
`completed`, el controlador valida su identidad padre/iteración, objetivo,
scope/constraints, fingerprint del plan, pasos completados, historial de
invocaciones y verificación independiente. Si todo coincide, reconstruye el
registro exterior y persiste el controlador en estado terminal sin invocar
planner ni executor.

La adopción es deliberadamente limitada a tareas hijas totalmente completadas
y verificadas. Un checkpoint ausente, corrupto, incompleto, con hash/bindings
incorrectos o sin verificación suficiente falla de forma segura. Los estados
fallidos, bloqueados o con un paso en vuelo siguen necesitando reconciliación
explícita; no se permite replay automático.

## Alcance

- Solo pruebas frías con temporales y dobles deterministas.
- No se prueba durabilidad ante pérdida física del dispositivo ni anti-rollback
  hostil; el hash del checkpoint no es un testigo externo.
- No se ejecutaron pruebas locales en el equipo del usuario ni modelos Ollama.
- Skills y Equipo A permanecen desactivados.
