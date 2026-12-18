# Diagnóstico de red para agentes CYBER_IA2

## Estado

Primera capacidad gobernada de diagnóstico de red. No es todavía un sistema
general de carga, encadenamiento o promoción de skills.

## Integración con el agente Ollama

La composición existente puede incluir el paquete sin alterar los agentes que
no lo soliciten:

```python
from agent_runtime import build_ollama_workspace_agent

agent = build_ollama_workspace_agent(
    "network-auditor",
    "qwen3.5:4b-q4_K_M",
    "/ruta/al/workspace",
    include_network_diagnostics=True,
)
```

Esto añade `network.snapshot` al catálogo del agente, junto con las
herramientas de workspace/Git que ya registraba la composición.

El paquete también se puede registrar manualmente en un `ToolRegistry`
mediante `register_network_diagnostic_tools`.

## Alcance local

`network.snapshot` consulta únicamente comandos fijos de lectura local:
interfaces, direcciones, rutas IPv4/IPv6, estado inalámbrico, configuración
DNS y conexiones activas de NetworkManager.

No acepta argumentos del modelo para construir comandos. Cada ejecución usa
`shell=False`, timeout y salida acotada. Los comandos ausentes, errores y
timeouts se conservan como estados distintos.

La salida puede revelar direcciones IP, nombres de redes Wi-Fi y configuración
DNS al modelo que la invoque. No debe compartirse fuera del contexto autorizado
sin revisar esos datos.

## Pruebas externas opcionales

Las pruebas de conectividad generan tráfico de red y no se habilitan por
defecto. Para registrarlas en la composición:

```python
agent = build_ollama_workspace_agent(
    "network-auditor",
    "qwen3.5:4b-q4_K_M",
    "/ruta/al/workspace",
    include_external_network_probes=True,
)
```

Esto registra `network.connectivity` y también `network.snapshot`.
La primera exige aprobación mediante `ToolRuntime` antes de ejecutarse.
Solo consulta el gateway predeterminado y utiliza destinos fijos:
`1.1.1.1` y `example.com` (DNS y HTTPS).

La aprobación actual bloquea la llamada si no se concede; el repositorio
todavía no proporciona una interfaz persistente para concederla.

## Límites y seguridad

- No acepta comandos, hosts, URLs, interfaces ni argumentos arbitrarios del modelo.
- Ejecuta listas argv fijas con `shell=False`; no utiliza shell.
- Cada comando tiene timeout; stdout y stderr se capturan por streaming con un máximo de 16.000 bytes cada uno. Se drenan los pipes aunque se alcance el límite, para evitar bloquear el proceso.
- Los ejecutables se resuelven únicamente desde directorios de sistema fijos; no se hereda el PATH del usuario.
- Las herramientas solo se descubren para los agentes explícitamente autorizados.
- La puerta de red externa está deshabilitada por defecto y exige aprobación.
- Un resultado de comando correcto demuestra que el comando terminó sin error,
  no que toda la red esté sana. La interpretación debe considerar cada prueba
  por separado.
- El paquete no realiza escaneo de puertos, captura de paquetes, cambios de
  configuración ni instalación de dependencias.

## Validación

```bash
python -m unittest discover -s tests -p 'test_network_diagnostics.py' -v
python -m unittest discover -s tests -p 'test_agent_runtime.py' -v
python -m unittest discover -s tests -v
```

Las pruebas de integración usan un gateway de modelo y un runner de comandos simulado para comprobar el recorrido del executor. La prueba de captura limitada usa un proceso Python controlado y sustituye únicamente la resolución del ejecutable, sin depender de utilidades del sistema. No se generan probes de red externos. La validación caliente con Ollama real en el equipo local sigue siendo necesaria.
