# Auditoría integral de la cadena de confianza — PR #29–#36

Fecha: 2026-12-18  
Repositorio: `xzt-labs/CYBER_IA2`  
Base exacta: PR #36, `cffabaf1633ed33ca0c1e28fe1ef898341dea6eb`  
Alcance: revisión estática de contratos, implementación, documentación, pruebas declaradas y estado de CI en GitHub.

## Dictamen ejecutivo

**NO APTO para autorizar operaciones en un laboratorio real. APTO únicamente como base de desarrollo y para el adaptador sintético de fixtures.**

Las suites de CI visibles para los SHA revisados de las PR #29–#36 terminaron en éxito. Esto demuestra que las pruebas existentes pasan; no demuestra que los proveedores simulados ofrezcan seguridad real, ni que se hayan probado integraciones de producción.

No se ejecutó código en el equipo local del usuario, no se conectó infraestructura externa, no se ejecutaron escaneos ni pruebas contra sistemas reales y no se habilitó ninguna Skill.

## Estado de GitHub comprobado

- PR #29–#36: abiertas, en draft y sin fusionar en la consulta realizada.
- Las ocho PR indicaban `mergeable=true` en la metadata consultada.
- No se encontraron reviews, hilos de revisión ni comentarios en esas PR.
- PR #36: checks `unit-tests` y `skill-contract-and-builder` completados con `success` en el SHA revisado.
- PR #29–#35: los checks devueltos para cada SHA revisado también concluyeron en `success`.
- `main` permanecía en `7652ea9d7c40071b39c9a105e1ff9e213f4c5941`; la revisión no modificó `main`.

## Garantías demostradas por el código y pruebas actuales

1. Contrato versionado de autorización, con identidad, entorno, activos, técnicas, vigencia, límites y condiciones de parada explícitas.
2. Firma Ed25519 de autorización sobre JSON canónico con separación de dominio; las claves públicas confiables no proceden del documento firmado.
3. Adaptador sintético de operaciones fijas sobre fixtures en memoria: lectura, comparación e inventario. No implementa sockets, DNS, shell, escaneo ni explotación.
4. Consumo persistente de presupuesto en SQLite, serializado mediante `BEGIN IMMEDIATE`, con IDs de operación y comprobación de la cadena hash.
5. Anclaje local firmado que detecta discrepancias entre SQLite y un archivo de checkpoint separado, mientras ese archivo y su clave permanecen intactos.
6. Contrato de anclaje remoto con lectura, CAS, lectura posterior y rechazo de secuencias antiguas. Las pruebas usan un backend simulado en memoria.
7. PR #35 limita argumentos JSON a 64 KiB y profundidad máxima antes de operar sobre fixtures.
8. PR #36 comprueba firma de autorización, permisos de operador por emisor/entorno/activos/técnicas, firma del attestor, revocación consultada por llamada, vínculo con digest/entorno, desafío aleatorio de 256 bits y ventana temporal máxima de una hora.

## Hallazgos

### F-01 — No existe un anclaje remoto de producción

**Severidad: crítica para cualquier afirmación de protección remota. Estado: pendiente.**

`RemoteMonotonicLedgerAnchor` define una interfaz, no un servicio. El backend de las pruebas es simulado y en memoria. No hay proveedor real, persistencia remota, autenticación, autorización, TLS/mTLS, gestión de credenciales, alta disponibilidad ni evidencia operativa de CAS linealizable.

**Acción requerida:** elegir explícitamente un proveedor y ejecutar pruebas de conformidad sobre persistencia, CAS linealizable, control de acceso, auditoría, failover, recuperación y resistencia a rollback. Un HSM que solo firma no satisface el contrato.

### F-02 — La recuperación tras un CAS remoto adelantado es fail-closed, pero no está resuelta operacionalmente

**Severidad: alta. Estado: parcial.**

El orden de escritura es CAS remoto antes del commit SQLite. Una caída en esa ventana puede dejar el anclaje remoto por delante del estado local. El sistema bloquea operaciones posteriores, lo cual es conservador, pero no existe reconciliación automatizada ni un procedimiento administrativo completo probado contra un servicio real.

**Acción requerida:** definir un procedimiento de reconciliación auditado, con doble control y evidencia independiente. Nunca reducir el checkpoint remoto ni reconstruirlo silenciosamente desde SQLite.

### F-03 — La atestación valida una declaración firmada; no mide el aislamiento

**Severidad: crítica para laboratorio real. Estado: pendiente.**

PR #36 valida autenticidad, integridad, frescura y correspondencia declarada. Sin embargo, `measurement_digest` y `measurement_profile` son campos firmados: este código no obtiene mediciones TPM/TEE, no valida PCR/IMA/registro de eventos, no aplica una política de mediciones aprobadas y no inspecciona firewall, rutas, interfaces o conectividad real.

**Acción requerida:** integrar un attestor independiente basado en una raíz de confianza adecuada, validar la evidencia y una política de mediciones, y probar por separado el aislamiento de red efectivo.

### F-04 — No se demuestra que los IDs autorizados correspondan a los activos reales

**Severidad: alta. Estado: pendiente.**

El verificador exige que los activos autorizados estén incluidos en `asset_ids` de la declaración firmada, pero no vincula criptográficamente esos IDs con las máquinas/VMs que ejecutarán las operaciones. La lista puede ser una afirmación del attestor sin inventario independiente.

**Acción requerida:** vincular cada activo a una identidad de máquina verificable y a evidencia de inventario actual; rechazar sustituciones, activos desconocidos o asociaciones ambiguas.

### F-05 — El registro de operadores no acredita frescura ni evita rollback de su snapshot

**Severidad: alta. Estado: parcial.**

PR #36 consulta el registro en cada verificación y exige una revisión entera positiva. No verifica firma/autenticación del snapshot, origen autoritativo, timestamp/TTL, revisión mínima persistida ni protección contra que el proveedor devuelva una revisión antigua válida. Consultar cada vez no demuestra que el dato sea fresco.

**Acción requerida:** definir autenticación del canal o firma del snapshot, autoridad de origen, frescura máxima, monotonicidad de revisión, protección anti-rollback y fallo cerrado ante indisponibilidad.

### F-06 — La revocación de claves emisoras es estática en una instancia del keyring

**Severidad: alta. Estado: parcial.**

`Ed25519KeyringVerifier` carga claves y `revoked_key_ids` al construirse y conserva esa instantánea. PR #36 actualiza las consultas de operador y attestor, pero el verificador de la clave emisora no consulta revocación fresca por operación ni define TTL/versión.

**Acción requerida:** añadir una fuente de confianza del emisor con revocación efectiva, frescura comprobada y fallo cerrado; como mínimo, caché con TTL estricto y versión monotónica. Añadir prueba de revocación posterior a la construcción del verificador.

### F-07 — La atestación permite activos adicionales a los autorizados

**Severidad: baja/media. Estado: endurecimiento recomendado.**

La condición actual exige que todos los activos autorizados estén incluidos en la atestación, pero permite que esta incluya otros activos. Puede ser una decisión intencional si la atestación representa un entorno compartido; sin embargo, el contrato no define esa semántica ni limita explícitamente el conjunto adicional.

**Acción requerida:** decidir y documentar si la cobertura debe ser igualdad exacta o inclusión. Para el primer despliegue aislado, recomiendo igualdad exacta entre activos autorizados y activos atestados, salvo que exista una política explícita de grupos de activos.

### F-08 — La revisión de autoridad no tiene una prueba de consistencia temporal extremo a extremo

**Severidad: media. Estado: pendiente de prueba.**

El verificador obtiene la hora antes de consultar registro, attestor y claves. La atestación se valida respecto de esa hora inicial. No se vuelve a comprobar vigencia al terminar las llamadas externas ni existe un límite contractual de latencia de esos proveedores.

**Acción requerida:** establecer timeout máximo para cada proveedor y una comprobación temporal final antes de aceptar. Añadir pruebas con proveedores lentos, expiración durante la consulta y reloj no disponible/inconsistente.

## Aspectos revisados que no se clasifican como defectos

- El ledger recorre y verifica la cadena hash global, pero cuenta y ancla los eventos del namespace de autorización. La secuencia del último evento de autorización se conserva al ignorar otros namespaces y se utiliza también para verificar el checkpoint; por tanto, la mera intercalación de namespaces no demuestra por sí sola un fallo. Conviene conservar una prueba de regresión que mezcle namespaces.
- El backend remoto exige una versión/checkpoint monotónico y confirma leyendo de nuevo el estado; su seguridad real sigue dependiendo del cumplimiento del contrato por el proveedor.
- El anclaje firmado local documenta expresamente que no resiste el rollback simultáneo de SQLite y del archivo de anclaje ni el robo de la clave.

## Plan de corrección recomendado

1. Añadir pruebas de regresión para frescura/revisión monotónica del registro, revocación de emisor en caliente, igualdad de activos, expiración durante llamadas y mezcla de namespaces.
2. Definir contratos operativos verificables para los proveedores de identidad, atestación y anclaje.
3. Construir pruebas de conformidad sin credenciales ni conexiones a servicios reales.
4. Ejecutar un entorno de prueba aislado solo después de revisar los contratos y el inventario de hardware.
5. Integrar un proveedor cada vez, manteniendo adaptadores neutrales y repitiendo toda la suite.
6. Realizar revisión independiente antes de considerar cualquier habilitación del Equipo A.

## Decisión

Mantener PR #29–#36 en draft y sin fusionar; mantener el Equipo A y sus ocho Skills desactivados. No desplegar ni conectar proveedores todavía.

La siguiente corrección de código más clara es F-06 (revocación dinámica del emisor), junto con pruebas para F-05, F-07 y F-08. F-01 a F-04 requieren decisiones/infraestructura externa y no deben maquillarse con mocks como si fueran garantías de producción.
