# Presupuesto global durable de recursos

## Alcance

`ResourceBudget` proporciona un presupuesto compartido y provider-neutral para:

- `model_turns`: llamadas de inferencia del planificador y especialistas.
- `tool_calls`: invocaciones de herramientas de especialistas y llamadas del investigador autónomo.
- `tokens`: uso de tokens reportado por el adaptador del proveedor.

La composición recibe una única instancia y la comparte con el planificador, controlador y especialistas compatibles:

```python
from execution_resource_budget import ResourceBudget

budget = ResourceBudget(
    "research-task-2026-12-19",
    {
        "model_turns": 40,
        "tool_calls": 80,
        "tokens": 120_000,
    },
    max_tokens_per_call=8_000,
)
controller = build_autonomous_controller(
    planner_gateway=planner_gateway,
    executors_by_role=executors,
    evidence_verifier=verifier,
    investigator=investigator,
    resource_budget=budget,
)
```

Los límites se fijan por `budget_id`. Reabrir el mismo ID con límites distintos se rechaza; para una tarea nueva se usa otro ID. La base predeterminada queda en `$XDG_STATE_HOME/cyber_ia2/resource_budgets.sqlite3` o `~/.local/state/cyber_ia2/resource_budgets.sqlite3`, con directorio y archivo privados. También puede inyectarse una ruta aislada para pruebas.

## Semántica transaccional y recuperación

Cada operación reserva capacidad en SQLite dentro de `BEGIN IMMEDIATE` antes de invocar al proveedor o herramienta. La reserva es visible para otros procesos y no puede exceder el límite configurado.

- Una operación con ID repetido se rechaza; no se interpreta como autorización para repetir la llamada.
- Al completar la operación, se confirma el consumo medido.
- Si el proceso cae o la llamada lanza una excepción, la reserva permanece en estado `reserved` y sigue contando contra el presupuesto.
- Una reserva incierta no se libera automáticamente. Requiere reconciliación explícita con el adaptador/operador que conozca el resultado.
- Si el proveedor no informa uso de tokens, se cobra la reserva completa y el snapshot marca `unmetered_token_operations`; no se presenta como cero tokens.
- La política persistida no se puede ampliar al reanudar el mismo `budget_id`.

`snapshot()` expone límites, uso, capacidad restante y operaciones aún reservadas. El registro local detecta concurrencia y evita sobresuscripción accidental; no es un anclaje externo anti-rollback ni resiste a un administrador local que reescriba la base.

## Límites de medición de tokens

El adaptador Ollama expone `prompt_eval_count` y `eval_count`; el presupuesto suma ambos. Otros proveedores deben exponer `raw_metadata.total_tokens`, `raw_metadata.usage.total_tokens` o los campos normalizados de prompt/completion para que se contabilice el uso real.

`max_tokens_per_call` reserva capacidad antes de cada inferencia. El sistema no puede conocer de forma provider-neutral el número exacto de tokens del prompt antes de enviarlo. Por ello, un proveedor debe imponer un límite compatible de salida y reportar uso para que el límite total de tokens sea estricto. Si el proveedor reporta un uso superior a la reserva, el consumo real queda registrado y las operaciones posteriores se bloquean al agotarse el límite; no se puede deshacer una inferencia ya ejecutada.

Los investigadores arbitrarios solo se contabilizan como una llamada a herramienta. Si un adaptador de investigación consume tokens mediante un modelo, debe usar también el mismo presupuesto o integrarse como gateway instrumentado.

## Lo que no garantiza

- No interrumpe de forma segura una función Python arbitraria ni una petición HTTP que no admita timeout/cancelación.
- No proporciona exactamente-una-vez para efectos externos.
- No recupera automáticamente reservas inciertas.
- No constituye una fuente confiable de tiempo, almacenamiento anti-rollback externo ni prueba de uso facturado por el proveedor.

## Reanudación del controlador autónomo

Cuando se compone el controlador con un presupuesto, el checkpoint exterior
guarda el `budget_id`. `resume()` y `reconcile_investigation()` exigen la
misma identidad; el constructor de `ResourceBudget` vuelve a comprobar que la
política persistida no cambió. No se puede reanudar una tarea creando un
presupuesto nuevo para recuperar capacidad.

Los especialistas deben exponer el atributo `resource_budget`; la raíz de
composición rechaza especialistas que no implementen esa contabilidad en vez
de afirmar que el límite global está aplicado parcialmente. Los investigadores
se contabilizan como invocaciones de herramienta, no como turnos/tokens de
modelo internos.
