# Diagnóstico de red para agentes CYBER_IA2

## Estado

Primera herramienta gobernada de diagnóstico de red. No es todavía un
sistema general de carga, encadenamiento o promoción de skills.

## Integración

```python
from tool_runtime import ToolRegistry, ToolRuntime
from network_diagnostics import register_network_diagnostic_tools

registry = ToolRegistry()
register_network_diagnostic_tools(registry, {"network-auditor"})
runtime = ToolRuntime(registry)

result = runtime.invoke("network-auditor", "network.snapshot", {})
```

El paquete registra `network.snapshot`, que consulta únicamente comandos
fijos de lectura local: interfaces, direcciones, rutas IPv4/IPv6, estado
inalámbrico, configuración DNS y conexiones activas de NetworkManager.

## Pruebas externas opcionales

Las pruebas de conectividad generan tráfico de red. No se registran por defecto.
Para habilitarlas:

```python
register_network_diagnostic_tools(
    registry,
    {"network-auditor"},
    include_external_probes=True,
)
```

Esto registra `network.connectivity`, que exige aprobación mediante
`ToolRuntime` antes de ejecutarse. Solo consulta el gateway predeterminado y
utiliza destinos fijos: `1.1.1.1` y `example.com` (DNS y HTTPS).

## Límites y seguridad

- No acepta comandos, hosts, URLs, interfaces ni argumentos arbitrarios del modelo.
- Ejecuta listas argv fijas con `shell=False`; no utiliza shell.
- Cada comando tiene timeout; salida limitada a 16.000 caracteres por comprobación.
- Las herramientas solo se descubren para los agentes explícitamente autorizados.
- Los comandos ausentes, errores y timeouts se devuelven como estados distintos;
  no se convierten en resultados satisfactorios.
- `network.snapshot` es local y de solo lectura. Puede revelar direcciones IP,
  nombres de redes Wi-Fi y configuración DNS al modelo que la invoque.
- `network.connectivity` genera tráfico externo limitado y requiere aprobación.
- La aprobación actual bloquea la llamada si no se concede; este repositorio
  todavía no proporciona una interfaz persistente para concederla.
- Un resultado de comando correcto demuestra que el comando terminó sin error,
  no que toda la red esté sana. La interpretación debe considerar cada prueba
  por separado.

## Validación

```bash
python -m unittest discover -s tests -p 'test_network_diagnostics.py' -v
python -m unittest discover -s tests -v
```

Las pruebas usan un runner simulado: no realizan escaneos ni generan tráfico
real. La validación caliente en el equipo local sigue siendo necesaria.
