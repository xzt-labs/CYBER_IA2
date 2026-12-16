---
id: NETWORK-DHCP-DIAGNOSTICS
name: Diagnóstico DHCP, rutas y DNS en Linux
version: 1.0.0
language: es
risk: low
mode: read_only_then_human_approved_recovery
---

# NETWORK-DHCP-DIAGNOSTICS

## Objetivo

Diagnosticar problemas de conectividad Linux contrastando asociación de red,
dirección y opciones DHCPv4, políticas de NetworkManager, rutas efectivas y
configuración DNS. Proponer una recuperación mínima, pero nunca aplicarla sin
autorización humana explícita.

## Capacidades existentes que debe reutilizar

- Herramienta: `network.snapshot`.
- Módulo: `network_diagnostics.py`.
- Registro: `register_network_diagnostic_tools`.
- Composición opt-in: `build_ollama_workspace_agent(...,
  include_network_diagnostics=True)`.
- Catálogo de procedimientos: `task_playbooks/catalog.json`.

No crear otro ejecutor de comandos ni duplicar el mecanismo de captura.

## Procedimiento

### 1. Identificar la conexión

Obtener de `network.snapshot`:

- Interfaz y estado de enlace.
- SSID/BSSID cuando estén disponibles.
- Direcciones asignadas.
- Conexión NetworkManager activa.

No asumir que la interfaz se llama `wlan0` o `wlp4s0`. No asumir que el
perfil activo coincide con el último perfil mencionado por el usuario.

### 2. Recopilar evidencia DHCP y local

Usar los resultados:

- `dhcp4_options`: opciones DHCPv4 observadas por NetworkManager.
- `addresses`: dirección y prefijo efectivos.
- `routes_ipv4`: rutas IPv4 instaladas.
- `dns`: servidores DNS y scopes efectivos.
- `connection_ipv4_policy`: políticas de los perfiles guardados.

Comparar explícitamente:

| Dato anunciado | Estado efectivo |
|---|---|
| `ip_address` | dirección del dispositivo |
| `routers` | `IP4.GATEWAY` y ruta `default` |
| `domain_name_servers` | DNS activos en NetworkManager/resolved |

No afirmar que un valor fue aplicado solo porque aparece en DHCP.

### 3. Comprobar políticas de NetworkManager

Revisar en el perfil pertinente:

- `ipv4.method`
- `ipv4.never-default`
- `ipv4.ignore-auto-routes`
- `ipv4.ignore-auto-dns`

Interpretación:

- `ignore-auto-routes=yes`: NetworkManager ignora rutas recibidas automáticamente.
- `ignore-auto-dns=yes`: NetworkManager ignora DNS recibidos automáticamente.
- `never-default=yes`: el perfil no debe instalar la ruta predeterminada.

Si DHCP anuncia un gateway y la ruta predeterminada falta, comprobar primero estas
políticas y los conflictos de enrutamiento. Si DHCP anuncia DNS y no hay DNS
activo, comprobar la política DNS y el resolvedor.

### 4. Clasificar evidencia

Separar en el informe:

- Hechos confirmados por salidas de comandos.
- Hipótesis que explican los hechos.
- Contradicciones.
- Comprobaciones pendientes.
- Conclusión: confirmada, parcial, no resuelta o indeterminada.

Reglas:

- Un ping fallido al gateway puede deberse a filtrado ICMP; no prueba por sí
  solo que el router esté bloqueando al equipo.
- Un ping exitoso a una IP DNS prueba respuesta ICMP, no funcionamiento DNS.
- La resolución DNS debe probarse por separado.
- HTTP/HTTPS debe probarse por separado y solo si la política de la tarea
  permite tráfico externo.
- Nunca mezclar capturas de SSID distintos.
- No inferir intencionalidad administrativa a partir de una configuración
  incompleta o inconsistente.

### 5. Proponer recuperación

La fase de diagnóstico es estrictamente de solo lectura.

Si la evidencia confirma que el perfil local ignora rutas o DNS automáticos,
proponer únicamente las opciones relacionadas. Ejemplo para revisión humana:

```bash
nmcli connection modify "PERFIL" \
  ipv4.ignore-auto-routes no \
  ipv4.ignore-auto-dns no
```

Este ejemplo no es una regla universal. Cambiar solo la opción cuya causa haya
sido demostrada. Explicar que la modificación altera un perfil persistente y
solicitar aprobación explícita antes de ejecutarla.

La skill no debe ejecutar comandos de modificación ni cambios de interfaz,
MAC, gateway manual, DNS manual, router, VLAN o ACL.

### 6. Verificar después de una corrección autorizada

Repetir el snapshot y comparar:

- Perfil y SSID realmente activos.
- Dirección IP.
- Gateway DHCP.
- Ruta predeterminada.
- DNS anunciados y DNS activos.
- Resolución de nombres.
- Acceso HTTP/HTTPS, si estaba autorizado.

No declarar recuperación completa basándose únicamente en ping o en el estado
`connected` de NetworkManager.

### 7. Guardar el informe

Cuando no exista Internet, conservar la evidencia localmente. El informe debe
incluir fecha, interfaz, SSID/perfil observado, salidas relevantes, hipótesis,
autorización, cambio aplicado por el operador, pruebas posteriores y estado.

Estados permitidos:

- `RESOLVED`: conectividad requerida verificada.
- `PARTIALLY_RESOLVED`: solo algunas funciones recuperadas.
- `UNRESOLVED`: el problema persiste.
- `BLOCKED`: se requiere autorización o intervención administrativa.
- `INDETERMINATE`: evidencia insuficiente o contradictoria.

## Seguridad

- Solo usar `network.snapshot` durante la fase local de lectura.
- No habilitar `network.connectivity` por defecto.
- No construir comandos a partir de texto del modelo.
- No cambiar ni aleatorizar direcciones MAC.
- No eludir controles de acceso.
- No asignar rutas/DNS manuales para sortear restricciones.
- No modificar infraestructura.
- No compartir direcciones, SSID, BSSID o perfiles fuera del contexto autorizado.

## Criterios de aceptación

1. La conexión observada está identificada y no se mezclan redes.
2. Las opciones DHCP se comparan con la configuración efectiva.
3. Se inspeccionan las políticas de NetworkManager pertinentes.
4. Los fallos ICMP no se convierten en conclusiones absolutas.
5. No se realizan pruebas externas por defecto.
6. No se modifica configuración sin aprobación.
7. La conclusión se apoya en evidencia reproducible.
8. El resultado posterior se compara con la captura inicial.
