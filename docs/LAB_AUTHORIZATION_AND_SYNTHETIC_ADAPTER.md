# Contrato de autorización y adaptador de laboratorio

## Estado

Implementación limitada a fixtures JSON en memoria. No es un adaptador de red ni una autorización válida para probar sistemas externos. Las ocho Skills del Equipo A permanecen en `draft`.

## Contrato versionado

`cyber-ia2-lab-authorization-v1` exige:

- Identificador de autorización, emisor, autorizante y entorno.
- Fecha de emisión y expiración con zona horaria; vigencia máxima de 24 horas.
- Lista positiva de IDs de activos (sin URLs, hosts inferidos ni comodines).
- Técnicas explícitas, limitadas a `fixture_review`, `synthetic_validation` y `read_only_inventory`.
- Presupuesto máximo de operaciones y tamaño máximo de resultado.
- Condiciones obligatorias de parada: cambio de alcance, efecto inesperado, agotamiento del presupuesto y expiración.
- Declaraciones de entorno aislado, datos sintéticos y red saliente deshabilitada.

## Firma criptográfica y confianza

`lab_authorization_crypto.py` implementa Ed25519 usando la biblioteca mantenida `cryptography` (dependencia declarada en `requirements-security.txt`). No hay fallback si falta la dependencia.

- La firma cubre el JSON canónico completo, con separación de dominio, por lo que cambios en activos, técnicas, límites, fechas, identidad o aislamiento invalidan la firma.
- El identificador de clave debe coincidir con `issuer_id`.
- El verificador solo acepta claves públicas configuradas fuera del documento de autorización. No confía en claves suministradas por el firmante.
- La lista de claves revocadas se configura fuera del documento; claves desconocidas, revocadas, firmas malformadas o firmas inválidas bloquean. El keyring mantiene una instantánea de esa lista: para aplicar una revocación nueva hay que reconstruir/recargar el verificador antes de aceptar nuevas autorizaciones.
- La clave privada se entrega al firmador desde el gestor seguro del operador. El módulo no la guarda ni la registra. La función de generación devuelve bytes sin cifrar: solo debe usarse para generar material que luego se almacene de forma protegida; nunca guardar claves en el repositorio.
- `authorization_digest` sigue siendo un hash de integridad, no una firma.

La verificación criptográfica prueba que la autorización fue firmada por quien controla una clave pública previamente confiada. No prueba por sí sola que el entorno esté aislado, que el firmante tenga autoridad legal, ni que el activo corresponda físicamente al ID declarado. Esas comprobaciones requieren registro de confianza, revocación y atestación externa.

## Verificación de autoridad del operador y atestación del entorno

`lab_authorization_trust.py` añade un verificador compuesto que puede suministrarse como `authorization_verifier` a `SyntheticLabAdapter`. Antes de aceptar cada operación:

1. Verifica la firma Ed25519 de la autorización con el verificador de emisor ya configurado.
2. Consulta de nuevo el registro externo de operadores. El operador `authorized_by` debe estar activo y autorizado para el `issuer_id`, `environment_id`, todos los activos y todas las técnicas exactas de la autorización.
3. Solicita una atestación ligada al hash SHA-256 de la autorización y al entorno.
4. Verifica la firma Ed25519 de un attestor independiente, la confianza y revocación actuales de su clave, la vigencia máxima de una hora, los activos cubiertos y las tres propiedades de aislamiento.

Los proveedores se consultan en cada llamada; el módulo no mantiene una copia cacheada del registro ni del estado de revocación de attestors. Los errores, proveedores inaccesibles, datos malformados, identidad desconocida, operador inactivo, clave revocada o atestación vencida bloquean la operación.

### Contrato del registro externo

El proveedor de registro devuelve un objeto con esquema `cyber-ia2-operator-registry-v1`, revisión entera positiva y un mapa `operators`. Cada registro contiene exactamente `active`, `issuer_ids`, `environment_ids`, `asset_ids` y `techniques`. No se admiten comodines. La fuente debe ser un directorio/servicio autoritativo administrado fuera del proceso; una constante local o un JSON editable por el mismo operador no constituye una autoridad independiente.

### Contrato de atestación

La atestación `cyber-ia2-environment-attestation-v1` contiene exactamente:
- `attestation_id`, `attestor_id`, `environment_id`;
- `authorization_digest`, `asset_ids`;
- `isolation` con entorno aislado, datos sintéticos y salida de red deshabilitada;
- `issued_at`, `expires_at` (vigencia máxima de una hora);
- `measurement_digest` SHA-256 y `measurement_profile`.

La firma Ed25519 usa separación de dominio distinta a la firma de autorización. Las claves públicas y revocaciones de attestors se obtienen por separado en cada verificación. Cada operación genera un desafío aleatorio de 256 bits; el attestor debe incluirlo en la declaración firmada. Así se rechaza la repetición de una atestación anterior. La atestación debe incluir todos los activos autorizados y coincidir con el hash exacto de la autorización.

### Límite esencial

Este módulo verifica identidad, permisos y autenticidad/integridad de declaraciones externas. **No mide aislamiento, no inspecciona hipervisores, firewalls, interfaces, imágenes, firmware ni inventarios y no demuestra que las declaraciones sean verdaderas.** El `measurement_digest` solo identifica evidencia que el attestor afirma haber medido. Para producción, el attestor debe ser un servicio independiente que obtenga mediciones verificables de una raíz de confianza apropiada y vincule de forma segura los IDs de activos con el entorno real. Los tests usan claves y proveedores en memoria; no son una atestación real.


### Revocación dinámica de claves emisoras

`LiveEd25519KeyringVerifier` permite consultar el estado de confianza del emisor en cada verificación. El proveedor debe devolver exactamente:
- `schema = cyber-ia2-issuer-keyring-v1`;
- `revision` entero positivo;
- `trusted_public_keys` mapa de IDs a claves públicas Ed25519 de 32 bytes;
- `revoked_key_ids` conjunto/lista de IDs revocados.

El verificador rechaza errores del proveedor, revisiones inferiores a la última observada y cambios del contenido sin incrementar la revisión. La actualización y la verificación de firma se serializan dentro del proceso para que una llamada concurrente no utilice una instantánea antigua después de que otra haya observado una revisión nueva. La revocación publicada por el proveedor se aplica en la siguiente operación.

**Límite:** la memoria de revisión no sobrevive a reinicios. El proveedor debe autenticar su respuesta, ser autoritativo y garantizar frescura/anti-rollback entre procesos y reinicios. Este módulo no convierte por sí mismo un endpoint no confiable en una autoridad. El `Ed25519KeyringVerifier` original sigue disponible para usos estáticos y pruebas; para la puerta de confianza externa se debe preferir el verificador dinámico con un proveedor real que cumpla esos requisitos.

## Consumo durable y protección anti-replay

`lab_authorization_ledger.py` extiende el ledger SQLite existente; no crea un segundo almacén. Cada llamada válida al adaptador requiere un `operation_id` único y registra un evento en la cadena hash existente.

- El presupuesto se cuenta por `authorization_id` y digest del contrato completo. El mismo ID con otro digest se rechaza.
- La verificación de la cadena, detección de replay, comprobación del presupuesto e inserción del evento se realizan bajo una única transacción `BEGIN IMMEDIATE`. Los procesos concurrentes quedan serializados por SQLite.
- El `operation_id` se convierte en un identificador determinista del evento; una repetición no puede consumir presupuesto de nuevo.
- El contador reside en SQLite y persiste al reconstruir el adaptador o reiniciar el proceso.
- Si el ledger no existe, está corrupto, no puede leerse o no puede confirmar la transacción, la operación se bloquea. No existe contador alternativo en memoria.
- El consumo se registra después de validar alcance, argumentos y tamaño del resultado, pero antes de devolverlo. Si el proceso cae después del commit y antes de entregar la respuesta, el presupuesto permanece consumido: es un fallo conservador, no un reintento automático.
- El ledger es tamper-evident, no tamper-proof. Un administrador con acceso al archivo SQLite puede alterar o sustituir el almacén; producción requeriría almacenamiento protegido externamente y anclaje independiente de hashes.
- `verify_authorization_history()` comprueba la cadena global y las invariantes semánticas de los eventos de autorización: tipo, digest, ID de evento, presupuesto constante, ordinales contiguos y ausencia de solicitudes repetidas dentro de cada autorización.
- Si el proceso cae antes del commit, SQLite revierte la transacción incompleta; si cae después del commit y antes de entregar el resultado, el consumo persiste. En el segundo caso no se reejecuta automáticamente la operación: el operador debe consultar el ledger y reconciliar el resultado.
- La recuperación es de solo lectura y no añade eventos ni altera el historial. Los eventos de consumo son terminales; no deben tratarse como tareas `started` ni marcarse como `interrupted` por el reconciliador genérico.

El ledger conserva metadatos de operación, IDs, digest y presupuesto; nunca recibe claves privadas ni el sobre de firma.

## Adaptador sintético

`SyntheticLabAdapter` solo acepta registros previamente cargados en memoria y ofrece tres operaciones fijas:

- `fixture.inventory`: lista IDs de registros.
- `fixture.read`: devuelve un registro sintético.
- `fixture.compare`: compara un registro con un valor esperado.

No interpreta IDs como direcciones, no abre sockets, no usa DNS, no ejecuta comandos, no carga plugins y no tiene funciones de escaneo o explotación. Revalida la autorización en cada llamada, aplica allowlist exacta de activo/técnica/argumentos, presupuesto durable y límite de bytes. Los argumentos JSON de cada operación tienen un límite independiente de 64 KiB, comprobado durante la serialización antes de consultar o comparar fixtures. La construcción del adaptador requiere una instancia de `AuthorizationConsumptionLedger`; la ejecución requiere `operation_id`.

## Límites pendientes

Antes de cualquier adaptador conectado a un laboratorio real harán falta:

1. Gestión operativa de claves (custodia, rotación, revocación distribuida, auditoría y recuperación).
2. Identidad/autorización del firmante verificada contra un registro externo de operadores.
3. Atestación independiente del aislamiento y de que el entorno/activos corresponden a los IDs autorizados.
4. Anclaje externo del ledger, recuperación probada y parada externa verificable.
5. Laboratorio deliberadamente vulnerable, aislado y autorizado; pruebas negativas y revisión independiente.

Este cambio no habilita actividad de red, no valida hallazgos en aplicaciones desplegadas y no promueve ninguna Skill. Las pruebas usan claves efímeras generadas dentro del test, nunca claves de producción.

## Anclaje externo del ledger

El consumo de autorizaciones requiere un anclaje separado de SQLite. La implementación local disponible es `SignedFileLedgerAnchor`; el contrato remoto opcional se describe más abajo:
- Cada operación prepara el evento SQLite dentro de `BEGIN IMMEDIATE`, verifica que el checkpoint externo coincide con el último evento de autorización y añade un checkpoint Ed25519 con secuencia de checkpoint y secuencia/hash del evento de autorización.
- El checkpoint se escribe en un archivo append-only distinto, con bloqueo exclusivo, permisos privados, `fsync` del archivo y del directorio. La clave privada se entrega desde fuera del módulo; no se genera ni se guarda en el repositorio o en SQLite.
- El anclaje se confirma antes del commit SQLite. Si el proceso cae entre ambas escrituras, el anclaje queda por delante y el sistema falla cerrado. Si SQLite ya contiene eventos de autorización y falta el anclaje, también se bloquea. No hay reconciliación ni bootstrap automático.
- Un ledger existente no se debe conectar a un anclaje vacío. Antes de migrarlo, un operador debe verificar de forma independiente su historial y provisionar un checkpoint inicial mediante un procedimiento de bootstrap revisado; esta implementación no incluye un bootstrap que confíe silenciosamente en datos preexistentes.
- El archivo de anclaje debe residir fuera del directorio SQLite y protegerse con permisos de usuario. Las pruebas usan claves efímeras y archivos temporales.

**Límite de seguridad:** la firma impide fabricar checkpoints sin la clave privada y el checkpoint separado detecta la sustitución o rollback de SQLite mientras el anclaje más reciente permanezca intacto. No evita que un administrador/root o un atacante con control del host sustituya simultáneamente SQLite y el archivo de anclaje por copias antiguas válidamente firmadas, ni protege si roba la clave privada. Para resistencia real frente a rollback del propio anclaje, el siguiente nivel requiere un almacén remoto o HSM con secuencia monotónica y actualización compare-and-swap; un segundo archivo local no equivale a ese servicio.

## Anclaje remoto monotónico (contrato de proveedor)

`remote_ledger_anchor.py` añade `RemoteMonotonicLedgerAnchor`, una interfaz independiente del proveedor. `AuthorizationConsumptionLedger` puede recibir este backend en lugar del archivo firmado local.

### Contrato obligatorio del backend

El proveedor remoto o adaptador HSM debe implementar:

- `read_checkpoint(anchor_id)`: lectura autoritativa del estado persistido.
- `compare_and_swap(anchor_id, expected_version, expected_sequence, expected_hash, new_checkpoint)`: operación **linealizable y atómica**. Solo confirma si versión, secuencia y hash actuales coinciden exactamente con los valores esperados; el checkpoint nuevo debe quedar durable antes de responder éxito.
- El estado de cada `anchor_id` incluye versión monotónica del proveedor, secuencia del checkpoint, secuencia/hash del ledger y el último `operation_id`.
- La identidad del anclaje debe estar provisionada con un estado génesis conocido (`version=0`, `checkpoint_sequence=0`, secuencia 0 y hash génesis). El cliente no crea silenciosamente un anclaje vacío en producción.
- La autenticación, autorización por anclaje, TLS/mTLS, protección contra repetición, auditoría del proveedor, alta disponibilidad y custodia de credenciales son responsabilidad del adaptador/servicio.

La actualización usa CAS contra el estado observado. Una respuesta perdida se resuelve leyendo el estado autoritativo: solo se acepta como confirmada si secuencia, hash y `operation_id` coinciden exactamente con la operación solicitada. Si no puede comprobarse, se deniega la operación. Dos escritores que compitan por el mismo estado no pueden confirmar ambos la misma transición.

### Orden de persistencia y recuperación

El ledger local mantiene su transacción `BEGIN IMMEDIATE`, prepara el evento y solicita primero el CAS remoto; solo después confirma SQLite. Una caída después del CAS y antes del commit local puede dejar el anclaje remoto por delante. En ese caso el sistema falla cerrado: no reejecuta, no reduce la secuencia remota ni modifica el checkpoint. La reconciliación requiere una operación administrativa explícita y evidencia externa; no forma parte de esta implementación.

### Lo que esta PR no afirma

- No implementa ni conecta un proveedor real, endpoint HTTP, cuenta cloud, KMS, HSM, ni almacén remoto.
- El backend en memoria de las pruebas solo simula atomicidad para validar el contrato; **no** es un anclaje de producción ni protege frente a rollback.
- Un HSM que solo firma datos, pero no conserva estado monotónico o no coordina CAS atómico, no satisface este contrato.
- La seguridad real depende de que el proveedor cumpla la linealizabilidad y no permita a un administrador restaurar una versión anterior del estado sin dejar evidencia.

Antes de conectar un proveedor concreto hay que seleccionar el servicio/HSM, verificar sus garantías documentadas, definir identidad y permisos mínimos, y probar pérdida de conectividad, respuesta ambigua, failover, concurrencia y restauración. Hasta entonces el adaptador remoto es una frontera de integración, no una garantía desplegada.


## Registro de operadores autenticado y anti-rollback (F-05)

`operator_registry_trust.py` incorpora `AuthenticatedOperatorRegistryProvider`: valida snapshots Ed25519 con dominio separado, ID de clave fijado, revisión monotónica, vigencia máxima de 60 segundos y un checkpoint externo con CAS atómico y lectura posterior. El verificador compuesto vuelve a comprobar la expiración del registro después de consultar atestación y confianza del attestor. La interfaz del checkpoint requiere `read()` y `compare_and_set(expected_revision, new_revision, fingerprint)`.

El checkpoint incluido en pruebas es solo un doble en memoria. No hay backend de producción conectado ni se ha demostrado consistencia linealizable, persistencia entre reinicios o anti-rollback real. El proveedor debe imponer sus propios timeouts de transporte. Hasta integrar y auditar un backend externo real, no se cierra la autorización para laboratorio real.



## Endurecimiento adversarial del checkpoint (PR #43)

- None ya no se interpreta como revisión cero: el checkpoint debe aprovisionarse fuera de banda y su ausencia bloquea la autorización.
- El CAS solo se acepta si devuelve exactamente True; timeouts, excepciones y respuestas ambiguas fallan cerrado. Un reintento reconcilia un CAS que sí llegó a confirmarse leyendo la revisión/fingerprint exactos.
- Las carreras concurrentes permiten un solo avance; las llamadas perdedoras fallan cerradas y pueden reintentar.
- Los snapshots se limitan a 256 KiB, 4.096 operadores, 32 niveles y 20.000 nodos. Se exige JSON simple con claves textuales.
- Los datos se separan del objeto mutable del proveedor después de la serialización canónica.

El doble de checkpoint con lock/barrier solo prueba el comportamiento del cliente ante estas condiciones. No sustituye un servicio externo durable, linealizable y resistente a rollback.


**Supuesto de tiempo pendiente:** la frescura depende del reloj UTC del host. La monotonic clock solo mide duración dentro del proceso y no protege frente a un retroceso del reloj civil durante un reinicio. Antes de producción se necesita una fuente de tiempo confiable/monitorizada o una atestación temporal independiente; una hora local manipulable no basta para demostrar expiración real.


## Frontera del adaptador protegido

`SyntheticLabAdapter` es el punto de entrada protegido y solo acepta el resultado sellado por `build_trusted_time_lab_authorization_verifier`. Rechaza callbacks arbitrarios y objetos `LabAuthorizationTrustVerifier` construidos directamente. `SyntheticFixtureAdapter` conserva la inyección de verificadores únicamente para pruebas unitarias del comportamiento del fixture; no debe utilizarse como adaptador operativo.

La marca de composición es una defensa de integridad arquitectónica dentro del proceso Python, no una frontera frente a código local malicioso con capacidad de importar módulos, modificar objetos o ejecutar código arbitrario. La seguridad de producción sigue dependiendo de la protección del proceso y de los proveedores externos autenticados y persistentes.
