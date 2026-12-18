# Auditoría adversarial adicional: cadena de autorización y confianza (#29–#44)

**Fecha:** 2026-12-18  
**Estado:** revisión estática de código, diffs, contratos, pruebas y CI en GitHub.  
**Dictamen:** **NO APTO para autorizar operaciones en un laboratorio real.** La implementación sigue siendo apta únicamente como base de desarrollo y adaptador de fixtures sintéticos.

## 1. Alcance y método

Se revisaron las PR #29–#44 y sus dependencias inmediatas #27–#28, el código acumulado en el head de la PR #44 (`99a6e72fb7db53bb1d9d46c8144698b9dba51abd`), los informes anteriores, los tests y los workflows. La rama principal permanece en `7652ea9d7c40071b39c9a105e1ff9e213f4c5941`.

La revisión fue estática y adversarial: análisis de límites de confianza, mutabilidad de datos, revocación, frescura, persistencia, concurrencia y recuperación. No se ejecutó código en la máquina del usuario, no se conectaron proveedores ni se accedió a objetivos externos. Esta revisión no sustituye una auditoría independiente de terceros ni pruebas de integración de infraestructura real.

## 2. Controles que sí están implementados

- Contrato de autorización versionado, allowlists exactas, vigencia y límites de operación.
- Firmas Ed25519 de autorizaciones con separación de dominio y correspondencia entre issuer y key ID.
- Consumo de presupuesto transaccional en SQLite, detección de replay y verificación de historial.
- Anclaje local firmado y contrato de anclaje remoto monotónico.
- Registro de operadores con snapshot firmado, expiración, checkpoint externo abstracto, CAS estricto y lectura posterior.
- Igualdad exacta entre los activos autorizados y los activos incluidos en la atestación.
- Revalidación temporal después de las consultas externas y límites de duración total.
- Contrato de tiempo firmado ligado a nonce, secuencia y checkpoint anti-rollback.
- Pruebas negativas y de concurrencia para varias de esas invariantes.

Estos controles describen comportamiento de software. No demuestran por sí solos que las fuentes externas sean auténticas, frescas, durables o independientes.

## 3. Hallazgos adicionales

### A-09 — TOCTOU en la atestación: no se valida una copia inmutable de los bytes firmados

**Severidad: alta. Estado: abierto.**

En `lab_authorization_trust.py`, el objeto `attestation` procede directamente del proveedor. Se valida su estructura, luego se consulta otro proveedor, después se serializa para verificar la firma y finalmente se vuelven a leer sus campos para comprobar entorno, digest, nonce, activos, aislamiento y fechas. El objeto no se reconstruye desde los bytes canónicos verificados.

Una mutación concurrente del objeto compartido después de verificar la firma y antes/durante la validación de claims puede hacer que el verificador consuma valores distintos de los que firmó el attestor. El problema es análogo a la mutabilidad que la PR #43 corrigió en `operator_registry_trust.py`, donde sí se reconstruye el snapshot desde los bytes canónicos.

**Corrección requerida:** canonicalizar una sola vez; reconstruir una copia JSON desde esos bytes; verificar la firma sobre esos mismos bytes; y realizar todas las validaciones posteriores exclusivamente sobre la copia. Aplicar el mismo principio a los datos de confianza del attestor. Añadir una prueba determinista de mutación concurrente/TOCTOU.

### A-10 — Estado de confianza de attestors sin autenticación, revisión ni anti-rollback

**Severidad: alta. Estado: abierto.**

`LabAuthorizationTrustVerifier` acepta del callback `attestor_trust_provider` un mapa plano con `trusted_public_keys` y `revoked_attestor_ids`. No exige snapshot firmado, identidad de fuente fijada, revisión monotónica, caducidad ni checkpoint persistente. Consultar el callback en cada operación no demuestra que su respuesta sea auténtica ni que no sea una versión antigua.

Si ese proveedor entrega una clave añadida por un atacante o restaura una lista de revocación anterior, el verificador puede confiar en un attestor no autorizado o aceptar uno revocado.

**Corrección requerida:** contrato versionado y autenticado para snapshots de claves/revocaciones, revisión monotónica persistente y anti-rollback externo; lectura autoritativa y pruebas de revocación, rollback, reinicio y concurrencia.

### A-11 — Revocación dinámica de emisores sin raíz autenticada y anti-rollback entre reinicios

**Severidad: alta. Estado: parcialmente mitigado, todavía abierto.**

`LiveEd25519KeyringVerifier` consulta un mapa de claves/revocaciones y controla retrocesos mediante `_last_revision` y `_last_fingerprint` en memoria. La revisión no sobrevive a la recreación del proceso y el callback devuelve un mapping sin sobre firmado que el verificador pueda autenticar. La propia documentación reconoce que el proveedor debe autenticar la respuesta y garantizar anti-rollback entre reinicios.

La PR #40 resuelve un contrato de snapshot/checkpoint para el registro de operadores, no para este keyring de emisores. La PR #44 define una interfaz genérica de checkpoint, pero no la conecta al keyring.

**Corrección requerida:** snapshot de keyring firmado por una clave de raíz fijada, checkpoint monotónico persistente y pruebas de restauración de estado antiguo después de reiniciar el verificador.

### A-12 — El tiempo confiable no participa todavía en la decisión de autorización

**Severidad: alta. Estado: abierto por integración pendiente.**

`TrustedTimeVerifier` existe como contrato y test, pero `LabAuthorizationTrustVerifier` y `AuthenticatedOperatorRegistryProvider` siguen usando por defecto `datetime.now(timezone.utc)`. Admiten un `clock` inyectable, pero no existe integración automática ni una autoridad temporal real configurada.

Por tanto, la expiración de autorizaciones, snapshots y atestaciones sigue dependiendo del reloj UTC del host cuando se usa la composición predeterminada. Un retroceso del reloj civil puede extender indebidamente la aceptación temporal. La PR #44 reconoce explícitamente que la integración debe ser posterior.

**Corrección requerida:** definir e integrar explícitamente una fuente temporal confiable y su almacén anti-rollback en todos los verificadores temporales; probar reinicio, retroceso del reloj local, pérdida de fuente, expiración durante I/O y comportamiento fail-closed. No declarar cerrada esta brecha hasta probar un proveedor real.

### A-13 — No existe un backend real para los checkpoints monotónicos

**Severidad: crítica para despliegue real. Estado: abierto.**

`MonotonicAnchorBackend`, `ExternalMonotonicCheckpointStore` y `TrustedTimeSequenceStore` son contratos. Los tests utilizan dobles en memoria. No hay integración que demuestre autenticación del transporte/cliente, persistencia entre reinicios, failover, linearizabilidad distribuida, protección contra restauración de backups, aislamiento de namespaces o auditoría del servicio.

El anclaje de archivo firmado es local y solo detecta rollback mientras el archivo de anclaje permanezca intacto e independiente. No ofrece protección frente a restaurar ambos archivos o comprometer el host/clave.

**Corrección requerida:** seleccionar y evaluar un backend después de definir garantías y modelo de amenazas; implementar adaptador concreto; realizar pruebas de conformidad e integración sobre el servicio real. No sustituir esta prueba con mocks.

### A-14 — La atestación firma declaraciones, no demuestra aislamiento ni identidad real de activos

**Severidad: crítica para despliegue real. Estado: abierto.**

El verificador comprueba firma, digest, nonce, fechas, perfil y formato de `measurement_digest`, pero no obtiene ni valida mediciones, quotes, PCR, event logs, Secure Boot, TEE/TPM, hipervisor, firewall o inventario independiente. El digest es un valor declarado por el attestor. Tampoco existe vínculo criptográfico entre los IDs de activos del contrato y máquinas/servicios reales.

La igualdad exacta de activos de la PR #39 cierra la ambigüedad de conjuntos, pero no demuestra que esos IDs identifiquen los activos físicos o virtuales correctos.

**Corrección requerida:** definir una raíz de medición verificable, validar evidencia de atestación real y vincular identidad de máquina e inventario firmado con los IDs autorizados.

### A-15 — La recuperación después de un anclaje adelantado sigue sin procedimiento operativo

**Severidad: alta para disponibilidad e integridad operativa. Estado: abierto.**

El ledger ancla primero el evento externo y luego confirma la transacción SQLite. Una caída entre ambas escrituras deja el checkpoint externo adelantado y el historial local sin el evento correspondiente. El comportamiento actual bloquea futuras operaciones, lo cual es seguro frente a una aceptación silenciosa, pero no hay procedimiento implementado de reconciliación, doble control, evidencia de recuperación y reanudación.

**Corrección requerida:** especificar y probar un procedimiento administrativo auditable que compare ambos estados, determine si la operación se confirmó, preserve evidencia y nunca retroceda el checkpoint. Hasta entonces, la recuperación requiere intervención manual y puede dejar el servicio bloqueado.

### A-16 — El contrato de autorización no limita el tamaño total del documento

**Severidad: media. Estado: abierto.**

El adaptador limita los argumentos de operación a 64 KiB, pero `validate_authorization` no impone un límite al tamaño canónico total del documento. En particular, `stop_conditions` no tiene límite de cantidad ni de longitud por elemento. El documento completo se serializa y firma/verifica antes de su uso. Un contrato malicioso o excesivo puede aumentar memoria y CPU en validación y criptografía.

**Corrección requerida:** fijar un máximo de bytes para la autorización canónica antes de firmar/verificar, límites por campo, máximo de condiciones de parada y límites de profundidad/estructura. Añadir tests de tamaño extremo y rechazo antes de operaciones criptográficas costosas.

### A-17 — La comprobación de ubicación del anclaje local no rechaza directorios descendientes

**Severidad: media. Estado: abierto.**

En `AuthorizationConsumptionLedger.__init__`, la comprobación compara únicamente `anchor.path.parent == self.path.parent`. Un archivo de anclaje ubicado en un subdirectorio dentro del directorio que contiene SQLite tiene un padre distinto y puede superar esa comparación, aunque siga dentro del árbol de datos del ledger. Eso no satisface el requisito documentado de mantenerlo fuera del directorio SQLite y permite que un snapshot/restauración del directorio abarque ambos.

**Corrección requerida:** rechazar cualquier ruta descendiente del directorio SQLite usando rutas resueltas y comprobación de contención; documentar que incluso una ruta separada en el mismo host no equivale a un checkpoint remoto anti-rollback.

## 4. Estado de los hallazgos anteriores F-01–F-08

| Hallazgo anterior | Estado después de #29–#44 |
|---|---|
| F-01 Backend remoto real | Abierto: existe contrato, no proveedor real. |
| F-02 Reconciliación tras CAS/SQLite | Abierto: fail-closed, sin procedimiento operativo. |
| F-03 Atestación medida | Abierto: solo declaraciones firmadas. |
| F-04 Identidad real de activos | Abierto: IDs no vinculados a máquinas reales. |
| F-05 Frescura/anti-rollback del registro | Parcialmente mitigado por #40/#43; depende de backend real y reloj confiable. |
| F-06 Revocación de emisor | Parcialmente mitigado por #38; falta autenticidad y anti-rollback persistente del proveedor. |
| F-07 Alcance exacto de activos | Corregido en #39 para igualdad exacta del conjunto. |
| F-08 Expiración durante consultas | Mejorado en #39/#43; siguen pendientes timeout efectivo del proveedor y fuente temporal confiable. |

## 5. CI y estado del repositorio

En el head exacto de la PR #44 (`99a6e72fb7db53bb1d9d46c8144698b9dba51abd`) se observaron ambos workflows completados con éxito:

- `CYBER_IA2 tests`: success; incluye las suites de autorización, registro, atestación, anclajes y tiempo confiable.
- `CYBER_IA2 skill system`: success; incluye las suites de Skills, autorización, criptografía, atestación y anclajes.

Esto demuestra que las suites ejecutadas pasaron en GitHub Actions. No demuestra persistencia de un servicio externo, aislamiento real, atestación física, failover ni seguridad operacional de proveedores.

Las PR #27–#40, #42–#44 permanecen abiertas y en draft; #41 está cerrada sin merge. No se modificó `main`. Las ocho Skills del Equipo A deben permanecer desactivadas.

## 6. Dictamen y orden de remediación

**No aprobar integración con laboratorio real ni activación del Equipo A.**

Orden recomendado:

1. Corregir A-09 (TOCTOU de atestación) y añadir pruebas deterministas.
2. Formalizar y autenticar los snapshots de confianza de attestors y emisores (A-10/A-11).
3. Limitar el tamaño del contrato y corregir la comprobación de rutas del anclaje local (A-16/A-17).
4. Diseñar e integrar la fuente temporal confiable (A-12).
5. Evaluar e integrar un checkpoint monotónico real y su procedimiento de recuperación (A-13/A-15).
6. Definir atestación medida e identidad verificable de activos (A-14).
7. Repetir la revisión adversarial y exigir revisión independiente antes de cualquier promoción.

**Conclusión:** el avance entre #29 y #44 es real en contratos, validación local y pruebas sintéticas, pero la cadena de confianza todavía tiene huecos de implementación y depende de garantías externas no demostradas. Mantener todo en draft y sin activar es la decisión correcta.
