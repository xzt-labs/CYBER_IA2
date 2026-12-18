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

No interpreta IDs como direcciones, no abre sockets, no usa DNS, no ejecuta comandos, no carga plugins y no tiene funciones de escaneo o explotación. Revalida la autorización en cada llamada, aplica allowlist exacta de activo/técnica/argumentos, presupuesto durable y límite de bytes. La construcción del adaptador requiere una instancia de `AuthorizationConsumptionLedger`; la ejecución requiere `operation_id`.

## Límites pendientes

Antes de cualquier adaptador conectado a un laboratorio real harán falta:

1. Gestión operativa de claves (custodia, rotación, revocación distribuida, auditoría y recuperación).
2. Identidad/autorización del firmante verificada contra un registro externo de operadores.
3. Atestación independiente del aislamiento y de que el entorno/activos corresponden a los IDs autorizados.
4. Anclaje externo del ledger, recuperación probada y parada externa verificable.
5. Laboratorio deliberadamente vulnerable, aislado y autorizado; pruebas negativas y revisión independiente.

Este cambio no habilita actividad de red, no valida hallazgos en aplicaciones desplegadas y no promueve ninguna Skill. Las pruebas usan claves efímeras generadas dentro del test, nunca claves de producción.

## Anclaje externo del ledger

El consumo de autorizaciones requiere ahora un `SignedFileLedgerAnchor` separado de SQLite:
- Cada operación prepara el evento SQLite dentro de `BEGIN IMMEDIATE`, verifica que el checkpoint externo coincide con el último evento de autorización y añade un checkpoint Ed25519 con secuencia de checkpoint y secuencia/hash del evento de autorización.
- El checkpoint se escribe en un archivo append-only distinto, con bloqueo exclusivo, permisos privados, `fsync` del archivo y del directorio. La clave privada se entrega desde fuera del módulo; no se genera ni se guarda en el repositorio o en SQLite.
- El anclaje se confirma antes del commit SQLite. Si el proceso cae entre ambas escrituras, el anclaje queda por delante y el sistema falla cerrado. Si SQLite ya contiene eventos de autorización y falta el anclaje, también se bloquea. No hay reconciliación ni bootstrap automático.
- Un ledger existente no se debe conectar a un anclaje vacío. Antes de migrarlo, un operador debe verificar de forma independiente su historial y provisionar un checkpoint inicial mediante un procedimiento de bootstrap revisado; esta implementación no incluye un bootstrap que confíe silenciosamente en datos preexistentes.
- El archivo de anclaje debe residir fuera del directorio SQLite y protegerse con permisos de usuario. Las pruebas usan claves efímeras y archivos temporales.

**Límite de seguridad:** la firma impide fabricar checkpoints sin la clave privada y el checkpoint separado detecta la sustitución o rollback de SQLite mientras el anclaje más reciente permanezca intacto. No evita que un administrador/root o un atacante con control del host sustituya simultáneamente SQLite y el archivo de anclaje por copias antiguas válidamente firmadas, ni protege si roba la clave privada. Para resistencia real frente a rollback del propio anclaje, el siguiente nivel requiere un almacén remoto o HSM con secuencia monotónica y actualización compare-and-swap; un segundo archivo local no equivale a ese servicio.
