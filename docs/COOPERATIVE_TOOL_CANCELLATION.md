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

El handler debe comprobar el contexto en límites seguros antes y después de operaciones bloqueantes, y entre unidades de trabajo. La API no mata threads, no interrumpe llamadas nativas y no cancela automáticamente sockets o procesos externos. Los adaptadores deben propagar el deadline a sus propias APIs de timeout/cancelación.

## Semántica de resultado

- Cancelación detectada antes de entrar al handler: el handler no comienza.
- Cancelación cooperativa durante el handler: `ToolExecutionCancelled` se propaga.
- Si el handler hizo efectos antes de comprobar la cancelación, el resultado externo puede ser incierto. El agente devuelve `blocked` con `tool_execution_cancelled`; no lo presenta como fallo seguro ni reintenta.
- Si la cancelación se detecta antes de entrar al handler, el agente confirma que no comenzó y devuelve la reserva de llamada. Si el handler ya comenzó, la reserva permanece en vuelo y sigue consumiendo capacidad hasta reconciliación explícita.
- Los handlers legacy continúan funcionando sin contexto, pero no son cancelables cooperativamente. El deadline solo se comprueba antes/después de la invocación para esos handlers.

## Limitaciones

Esto es cancelación cooperativa, no una garantía de terminación forzada. No debe ejecutarse un handler no cooperativo en un thread y declararlo cancelado al vencer un timer: el trabajo podría seguir produciendo efectos después de que el llamador creyera que terminó. Para I/O, los adaptadores deben usar timeouts nativos; para trabajo CPU, deben comprobar el contexto periódicamente o aislarse en un proceso que pueda terminarse con garantías específicas del sistema operativo.
