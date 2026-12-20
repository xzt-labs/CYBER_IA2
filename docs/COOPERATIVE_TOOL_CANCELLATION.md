# Cancelación cooperativa de herramientas

## Contrato

`ToolRuntime.invoke()` acepta un deadline monotónico y un `threading.Event` de cancelación opcional. Una herramienta que quiera responder a esas señales declara `ToolSpec.supports_cancellation=True` y acepta `context`:

```python
def read_remote_resource(arguments, *, context):
    context.check_cancelled()
    response = open_connection(arguments)
    context.check_cancelled()
    payload = response.read()
    context.check_cancelled()
    return {"payload": payload}
```

El handler debe comprobar el contexto en límites seguros antes y después de operaciones bloqueantes, y entre unidades de trabajo. La API no mata threads ni interrumpe llamadas nativas. Cada adaptador debe propagar el deadline a sus APIs nativas de timeout/cancelación. El adaptador `network_diagnostics` sí usa esa señal dentro de su bucle de captura: al detectarla termina el subproceso hijo que él mismo inició, espera su salida y propaga `ToolExecutionCancelled`. La cancelación se comprueba también entre comandos del snapshot y las sondas de conectividad.

## Semántica de resultado

- Cancelación detectada antes de entrar al handler: el handler no comienza.
- Cancelación cooperativa durante el handler: `ToolExecutionCancelled` se propaga.
- Si el handler hizo efectos antes de comprobar la cancelación, el resultado externo puede ser incierto. El agente devuelve `blocked` con `tool_execution_cancelled`; no lo presenta como fallo seguro ni reintenta.
- Si la cancelación se detecta antes de entrar al handler, el agente confirma que no comenzó y devuelve la reserva de llamada. Si el handler ya comenzó, la reserva permanece en vuelo y sigue consumiendo capacidad hasta reconciliación explícita.
- Los handlers legacy continúan funcionando sin contexto, pero no son cancelables cooperativamente. El deadline solo se comprueba antes/después de la invocación para esos handlers.

## Cancelación alrededor de inferencia

El ejecutor comprueba la señal antes de iniciar cada turno del modelo y de nuevo
cuando la llamada termina. Si la cancelación llega durante una inferencia, el
gateway puede seguir ocupado hasta que responda o venza su timeout nativo; el
ejecutor descarta la respuesta, no ejecuta las llamadas a herramientas que
contenga y no acepta el texto como resultado. El turno se liquida en el
presupuesto porque la inferencia sí ocurrió. Esto evita efectos posteriores,
pero no equivale a interrumpir la inferencia en curso. Los gateways que
implementen `generate_with_timeout` reciben el tiempo restante del paso;
todavía no existe un contrato provider-neutral para cancelar activamente una
petición de inferencia.

## Limitaciones

Esto no es una garantía universal de terminación forzada. El adaptador de red solo termina el proceso hijo directo que creó; no promete matar procesos descendientes, threads, llamadas nativas ni operaciones externas arbitrarias. Los handlers no cooperativos no deben ejecutarse en un thread y declararse cancelados al vencer un timer. Para I/O, los adaptadores deben usar timeouts/cancelación nativos; para trabajo CPU, deben comprobar el contexto periódicamente o usar aislamiento de procesos con límites explícitos del sistema operativo.
