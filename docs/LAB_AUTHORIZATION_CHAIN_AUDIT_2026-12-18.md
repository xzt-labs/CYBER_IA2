# Auditoría de la cadena de autorización de laboratorio

Fecha: 2026-12-18  
Alcance: PR #29–#35 de `xzt-labs/CYBER_IA2`. Revisión estática de contratos, adaptadores, ledger, anclajes, pruebas y estado de CI. No se ejecutaron pruebas contra sistemas reales ni se conectó infraestructura externa.

## Resultado ejecutivo

**Estado: no apto todavía para uso en un laboratorio real.** La cadena sintética está bien delimitada y falla cerrada en varios escenarios importantes, pero siguen faltando garantías de identidad del autorizante, atestación del aislamiento y un backend remoto real. El contrato remoto no equivale a protección desplegada.

Las PR #29–#34 se observaron abiertas, en draft, sin fusionar y mergeables en la consulta de auditoría. Los dos workflows (`CYBER_IA2 tests` y `CYBER_IA2 skill system`) terminaron con éxito en los SHA revisados de esas seis PR. La PR #35 contiene las correcciones/pruebas adicionales de esta auditoría; su CI debe validarse antes de considerarla aprobada.

## Hallazgo corregido en PR #35

### A-01 — Argumentos de operación sin límite de tamaño

**Severidad:** media (disponibilidad / consumo de recursos).  
**Componente:** `SyntheticLabAdapter.execute`, operación `fixture.compare`.

El adaptador limitaba el tamaño del resultado, pero no el tamaño de los argumentos recibidos. El campo `expected` podía contener JSON arbitrariamente grande y forzar serialización/comparación costosa antes de consumir presupuesto.

**Corrección propuesta en PR #35:**
- límite de 64 KiB para los argumentos JSON de todas las operaciones;
- rechazo antes de consultar/comparar fixtures y antes de consumir presupuesto;
- prueba de regresión que comprueba rechazo y cero eventos de consumo.

La PR #35 también añade una prueba de interrupción real del proceso después de persistir el anclaje local y antes del commit SQLite. La recuperación debe detectar la discrepancia y bloquear nuevas operaciones.

## Hallazgos pendientes que bloquean uso real

### A-02 — Identidad y autoridad del autorizante no demostradas

**Severidad:** alta.  
Ed25519 demuestra que el documento fue firmado por quien controla una clave pública confiable. El código liga `key_id` con `issuer_id`, pero `authorized_by` sigue siendo un identificador declarado; no se consulta un registro externo que demuestre que esa persona/operador puede autorizar ese entorno y esos activos.

**Requisito:** registro de operadores/roles, delegaciones, revocación y auditoría, fuera del documento y del modelo.

### A-03 — Aislamiento y correspondencia de activos son autodeclarados

**Severidad:** alta.  
Los campos `isolated_environment`, `synthetic_data_only` y `outbound_network_disabled` están firmados, pero la firma no demuestra que sean verdaderos. Tampoco prueba que un `asset_id` corresponda al activo físico/lógico autorizado.

**Requisito:** atestación independiente del entorno, inventario confiable y comprobación de que los activos reales coinciden con los IDs autorizados. Hasta entonces, solo fixtures sintéticos.

### A-04 — Anclaje remoto sin proveedor de producción

**Severidad:** crítica para cualquier afirmación de protección remota.  
`RemoteMonotonicLedgerAnchor` define un contrato y las pruebas usan `FakeLinearizableAnchorService` en memoria. No hay endpoint, proveedor, credenciales, HSM, autenticación remota ni persistencia externa real.

**Requisito:** proveedor elegido explícitamente y evidencia de CAS linealizable, durabilidad, control de acceso, auditoría, protección ante rollback, failover y recuperación. Un HSM que solo firma no basta.

### A-05 — Ventana de fallo entre CAS remoto y commit SQLite

**Severidad:** alta (disponibilidad y recuperación).  
El anclaje se actualiza antes del commit SQLite. Una caída en esa ventana puede dejar el anclaje adelantado; el sistema falla cerrado, que es seguro frente a una repetición ciega, pero bloquea operaciones hasta reconciliación administrativa. No existe procedimiento automatizado de reconciliación.

**Requisito:** procedimiento de recuperación explícito, auditado y probado con evidencia del proveedor; nunca reducir el checkpoint ni reconstruirlo silenciosamente desde SQLite.

### A-06 — El anclaje local no resiste a un administrador con control del host

**Severidad:** alta si se usa como defensa frente a root.  
El archivo firmado separado detecta sustitución/rollback de SQLite mientras el anclaje permanece intacto. Un administrador que pueda restaurar ambos archivos o robar la clave privada puede eludir esa protección. La documentación ya reconoce esta limitación.

**Requisito:** anclaje remoto/HSM con estado monotónico realmente independiente y custodia de claves fuera del host.

### A-07 — Revocación de claves aplicada mediante instantánea

**Severidad:** media (operación de confianza).  
`Ed25519KeyringVerifier` conserva las claves y revocaciones recibidas al construirse. Una revocación posterior no se aplica automáticamente a una instancia ya creada.

**Requisito:** recarga controlada o consulta de estado de revocación con frescura definida, fail-closed y pruebas de revocación durante la vida del proceso.

## Controles positivos observados

- El contrato de autorización es versionado, de vigencia limitada y usa allowlists exactas.
- La firma cubre el contrato canónico completo y usa separación de dominio.
- Las claves públicas confiables no se aceptan desde el propio documento firmado.
- El adaptador actual solo opera sobre fixtures JSON en memoria; no tiene red, DNS, shell, escáner ni funciones de explotación.
- El presupuesto y la detección de replay se apoyan en transacciones SQLite serializadas.
- El ledger comprueba la cadena hash y reglas semánticas; el anclaje externo falla cerrado ante discrepancias.
- Los workflows ejecutan las suites nuevas de autorización, criptografía, ledger, crash recovery y anclaje remoto.

## Decisión y próximos pasos

1. Mantener PR #29–#35 en draft y sin fusionar hasta revisión final y CI verde.
2. Validar PR #35, especialmente los tests de argumentos grandes y caída entre anclaje y commit.
3. Completar pruebas de concurrencia/crash con un backend persistente de prueba, incluyendo respuestas perdidas, failover y estado remoto inconsistente.
4. Diseñar registro de identidad/autoridad y atestación de laboratorio.
5. Solo entonces comparar proveedores/HSM y seleccionar uno con garantías documentadas.
6. No activar las ocho Skills de Equipo A ni ejecutar escaneo/explotación contra sistemas reales.

## Límites de esta auditoría

Es una revisión estática de los cambios y pruebas visibles en GitHub más el estado de workflows. No es una auditoría formal independiente, no certifica ausencia de vulnerabilidades y no demuestra comportamiento de un proveedor remoto real. No se ejecutó código en el equipo local del usuario.
