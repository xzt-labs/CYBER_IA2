# Diagnóstico de red para agentes CYBER_IA2

## Estado e integración

CYBER_IA2 ya dispone de la herramienta local `network.snapshot`. El
procedimiento especializado `NETWORK-DHCP-DIAGNOSTICS` se registra en
`task_playbooks/catalog.json`, que es el catálogo consumido por
`plan_validator.load_skill_catalog()`. No se crea un segundo sistema de
herramientas ni se habilita la skill automáticamente para todos los agentes.

La composición existente puede incluir el paquete sin alterar agentes que no
lo soliciten:

```python
from agent_runtime import build_ollama_workspace_agent

agent = build_ollama_workspace_agent(
    "network-auditor",
    "qwen3.5:4b-q4_K_M",
    "/ruta/al/workspace",
    include_network_diagnostics=True,
    include_external_network_probes=False,
)
```

Esto registra `network.snapshot` para el agente designado. El modelo no puede
proporcionar comandos ni argumentos arbitrarios.

## Evidencia local recopilada

El snapshot utiliza comandos fijos, `shell=False`, timeout y salida acotada.
Incluye:

- Interfaces, direcciones y rutas IPv4/IPv6.
- Estado inalámbrico y conexiones activas.
- Configuración DNS del resolvedor.
- Opciones DHCPv4 observadas por NetworkManager.
- Políticas IPv4 de perfiles guardados: método, `never-default`,
  `ignore-auto-routes` e `ignore-auto-dns`.

Los dos últimos grupos permiten contrastar lo anunciado por DHCP con lo que
NetworkManager aplica. La consulta de políticas muestra identificadores de
perfiles y únicamente los campos de configuración indicados; no consulta
contraseñas ni secretos.

La salida puede revelar direcciones IP, nombres de redes Wi-Fi, DNS y nombres
de perfiles. Debe permanecer dentro del contexto autorizado y revisarse antes
de compartirla.

## Procedimiento NETWORK-DHCP-DIAGNOSTICS

El playbook sigue este orden:

1. Identificar interfaz, SSID y perfil activo.
2. Ejecutar `network.snapshot` y conservar la evidencia.
3. Comparar IP, gateway y DNS anunciados por DHCP con rutas y DNS efectivos.
4. Revisar `ipv4.never-default`, `ipv4.ignore-auto-routes` y
   `ipv4.ignore-auto-dns`.
5. Clasificar hechos, hipótesis y datos faltantes.
6. Proponer el cambio mínimo y solicitar aprobación humana.
7. Tras la aprobación y aplicación por el operador, repetir las pruebas.
8. Registrar evidencia antes/después y el estado final.

Reglas de interpretación:

- DHCP puede anunciar un gateway aunque NetworkManager no lo instale.
- Un DNS anunciado no equivale a un DNS activo en el resolvedor.
- La falta de respuesta ICMP no demuestra por sí sola un bloqueo.
- Un ping al servidor DNS solo demuestra respuesta ICMP, no resolución DNS.
- No se atribuye una restricción deliberada al administrador sin evidencia.
- Nunca se mezclan datos recogidos desde SSID o conexiones diferentes.

El playbook es un procedimiento de diagnóstico y propuesta. No cambia
NetworkManager, no modifica MAC, no altera el router y no intenta eludir
controles de acceso.

## Pruebas externas opcionales

Las pruebas externas generan tráfico y permanecen deshabilitadas por defecto.
La opción `include_external_network_probes=True` registra
`network.connectivity`, que requiere aprobación de `ToolRuntime` y utiliza
destinos fijos (`1.1.1.1` y `example.com`). No se necesita activar esta opción
para el diagnóstico DHCP/rutas/DNS local.

La aprobación actual bloquea la llamada si no se concede; el repositorio aún
no proporciona una interfaz persistente para concederla.

## Límites y seguridad

- No acepta comandos, hosts, URLs, interfaces ni argumentos arbitrarios del modelo.
- Ejecuta listas argv fijas con `shell=False`; no utiliza shell.
- Cada comando tiene timeout; stdout y stderr se capturan por streaming con un máximo de 16.000 bytes cada uno.
- Los ejecutables se resuelven únicamente desde directorios de sistema fijos.
- Las herramientas solo se descubren para agentes explícitamente autorizados.
- La puerta de red externa está deshabilitada por defecto y exige aprobación.
- El snapshot no prueba por sí solo acceso a Internet ni salud completa de la red.
- El paquete no realiza escaneo de puertos, captura de paquetes, cambios de configuración ni instalación de dependencias.

## Validación en frío

```bash
python -m unittest discover -s tests -p 'test_network_diagnostics.py' -v
python -m unittest discover -s tests -p 'test_experience_history.py' -v
python -m unittest discover -s tests -p 'test_agent_runtime.py' -v
python -m unittest discover -s tests -v
```

Las pruebas de integración usan un gateway de modelo y un runner de comandos
simulados. No generan tráfico de red ni requieren Ollama. La validación caliente
con Ollama real sigue siendo una fase separada y no se considera superada por
las pruebas en frío.
