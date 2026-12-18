# Autoridad de operador y atestación de entorno

Fecha: 2026-12-18  
Estado: implementación de contrato y verificación en memoria; no conectada a un directorio de identidad ni a un attestor de producción.

## Flujo de autorización

Para cada operación del adaptador sintético, el verificador compuesto realiza los siguientes pasos y falla cerrado:

1. Comprueba la firma del documento de autorización mediante el verificador Ed25519 del emisor.
2. Consulta el registro de operadores actual y valida que `authorized_by` esté activo.
3. Comprueba que ese operador tenga permiso para el emisor/clave, entorno, todos los activos y todas las técnicas del contrato.
4. Obtiene una atestación externa ligada al digest SHA-256 de la autorización y al entorno exacto.
5. Verifica la firma Ed25519 de un attestor independiente, el estado actual de confianza/revocación, la vigencia, la lista de activos y las propiedades de aislamiento declaradas.

El proveedor de atestación recibe `(environment_id, authorization_digest, challenge)` y debe devolver el sobre firmado que incluya ese desafío. El verificador se puede pasar como argumento `authorization_verifier` al constructor de `SyntheticLabAdapter`. No se cambia el contrato de autorización existente ni se añaden capacidades de red.

## Registro de operadores

El proveedor base devuelve un sobre firmado por una clave Ed25519 fijada fuera del proceso. `AuthenticatedOperatorRegistryProvider` valida el esquema de snapshot `cyber-ia2-operator-registry-snapshot-v1`, revisión entera positiva, `issued_at`, `expires_at` (ventana máxima de 60 segundos) y el mapa `operators`. La firma usa separación de dominio y el ID de clave debe coincidir con el configurado. Tras verificarla, el adaptador devuelve a `LabAuthorizationTrustVerifier` el esquema normalizado `cyber-ia2-operator-registry-v1` con revisión y marcas temporales.

Cada operador contiene exactamente:
- `active`;
- `issuer_ids`;
- `environment_ids`;
- `asset_ids`;
- `techniques`.

No se admiten comodines ni permisos implícitos. La revisión y el estado se vuelven a consultar en cada operación. **La revisión por sí sola no demuestra frescura ni evita rollback entre reinicios**: el registro debe suministrar una instantánea autenticada, con vigencia limitada y un checkpoint monotónico persistente/externo. La implementación actual todavía no verifica criptográficamente el registro ni persiste su última revisión; por tanto F-05 sigue abierto y esta puerta no es apta para laboratorio real. El proveedor debe imponer su propio timeout de red; el verificador rechaza respuestas tardías al superar el presupuesto total configurado, pero no puede interrumpir por sí solo una llamada bloqueada.

## Atestación del entorno

Cada operación genera un desafío aleatorio de 256 bits que el attestor debe incluir en la declaración firmada; una atestación capturada anteriormente no sirve para una llamada posterior. La atestación firmada contiene:
- esquema y un ID único de atestación;
- identidad del attestor y del entorno;
- digest de autorización;
- lista exacta de activos medidos;
- aislamiento, datos sintéticos y red saliente deshabilitada;
- emisión y expiración (máximo una hora);
- digest SHA-256 de medición y perfil de medición.

El sobre identifica el attestor y contiene firma Ed25519. Las claves públicas y la lista de revocación se consultan a través de un proveedor independiente en cada verificación. El dominio criptográfico de la atestación es distinto al dominio de firma de autorizaciones.

## Qué queda probado y qué no

### Demostrado por el código y tests
- Una autorización firmada no basta si el operador está ausente, inactivo o carece de permisos.
- El permiso se verifica por emisor, entorno, activos y técnicas.
- La desactivación del operador en el proveedor se aplica en la siguiente llamada, sin reconstruir el verificador.
- La atestación debe estar firmada por un attestor confiable y no revocado.
- La atestación está ligada al hash de la autorización y al entorno.
- La atestación debe contener exactamente el mismo conjunto de activos autorizados (sin omisiones ni activos adicionales), declarar las tres propiedades de aislamiento y seguir vigente al terminar todas las consultas externas.
- Los errores de proveedor, las claves desconocidas/revocadas, las firmas inválidas y los documentos malformados bloquean.

### No demostrado
- No existe integración con LDAP, OIDC, IAM, directorio corporativo ni sistema de aprobación legal.
- No existe servicio de atestación, TPM, TEE, Secure Boot, medición de hipervisor, inspección de firewall ni inventario firmado.
- El campo `measurement_digest` es un compromiso criptográfico declarado por el attestor; el verificador no descarga ni valida la evidencia medida.
- No se demuestra que los IDs de activos correspondan a máquinas o servicios físicos reales.
- No se demuestra que exista un checkpoint externo real con CAS linealizable, persistencia, alta disponibilidad y protección anti-rollback entre reinicios.
- Los tests del registro autenticado usan un checkpoint en memoria; no prueban un servicio externo.
- No se habilita ningún escaneo, explotación ni conexión de red.

## Requisitos para una integración real

1. Seleccionar una fuente de identidad autoritativa y definir quién puede aprobar qué entornos y activos.
2. Integrar un checkpoint externo autenticado, durable y linealizable; verificar CAS y lectura posterior en pruebas de fallos, failover y reinicio.
3. Seleccionar un mecanismo de atestación que pueda medir el estado real requerido; documentar raíz de confianza, cadena de medición, frescura, nonce, anti-replay y revocación.
4. Vincular los IDs de activos con identificadores de inventario verificables y con la identidad criptográfica de la máquina/entorno.
5. Probar fallos de red, indisponibilidad, revocación, restauración antigua, rotación de claves y discrepancias.
6. Revisión independiente antes de cualquier laboratorio real.

## Resultado

La PR implementa una puerta de confianza verificable y testeable para el adaptador sintético. Cierra el vacío de política en el código, pero **no convierte el laboratorio en un entorno atestado**. Hasta conectar fuentes independientes reales, el uso permanece limitado a fixtures sintéticos y las ocho Skills de Equipo A permanecen en draft.


## Alcance temporal de proveedores (F-08)

`LabAuthorizationTrustVerifier` aplica un presupuesto total configurable de hasta 60 segundos (por defecto 5). Al finalizar las consultas vuelve a comprobar la expiración de la autorización y de la atestación. El límite se detecta al retornar; no cancela una función bloqueada. Por eso cada adaptador HTTP/RPC debe configurar un timeout de conexión/lectura propio, menor que el presupuesto restante, y fallar cerrado. La capa actual no puede garantizar por sí sola que una llamada síncrona arbitraria sea interrumpida.


### Hardening adversarial del checkpoint de operadores

El checkpoint no puede inicializarse implícitamente durante una autorización. Si read() devuelve None, el verificador rechaza la operación; el primer checkpoint debe aprovisionarse fuera de banda mediante un procedimiento administrativo confiable antes de habilitar el verificador. Esto evita que la pérdida/restauración del estado se confunda con una instalación nueva.

El CAS solo se considera confirmado cuando devuelve el booleano literal True. Un False, timeout o excepción se trata como resultado ambiguo y falla cerrado. Si el backend alcanzó a confirmar el cambio antes del timeout, una nueva llamada lee el checkpoint ya avanzado y puede reconciliarlo si revisión y fingerprint coinciden exactamente. Las carreras concurrentes sobre la misma revisión permiten un único ganador; los perdedores fallan cerrados y pueden reintentar.

Los snapshots están limitados a 256 KiB, 4.096 operadores, profundidad JSON 32 y 20.000 nodos; se rechazan claves no textuales y objetos Python que no sean valores JSON simples. Después de serializar y verificar la firma, el verificador reconstruye una copia JSON separada para que mutaciones posteriores del objeto controlado por el proveedor no alteren los datos que se validan/retornan.

Estas pruebas usan un checkpoint en memoria con bloqueo y barreras para simular concurrencia y resultados ambiguos. No demuestran durabilidad ni linealizabilidad de un backend real. La pérdida, restauración o rollback de un checkpoint no nulo solo puede impedirse si el backend externo cumple y demuestra esas propiedades.


**Supuesto de tiempo pendiente:** la frescura depende del reloj UTC del host. La monotonic clock solo mide duración dentro del proceso y no protege frente a un retroceso del reloj civil durante un reinicio. Antes de producción se necesita una fuente de tiempo confiable/monitorizada o una atestación temporal independiente; una hora local manipulable no basta para demostrar expiración real.


## Fuente temporal confiable (contrato en desarrollo)

Se añadió `trusted_time.py` y el diseño provider-neutral en `docs/TRUST_BACKEND_AND_TIME_CONTRACTS.md`. El verificador acepta muestras Ed25519 ligadas a nonce, con secuencia monotónica persistente e incertidumbre declarada; devuelve un límite superior conservador. No está conectado automáticamente a los verificadores existentes ni hay una autoridad temporal real configurada. La integración requiere decisión y validación independiente.


### Snapshot inmutable de la atestación (A-09)

El verificador captura una sola vez los bytes JSON canónicos y separados por dominio de la atestación, reconstruye desde esos bytes un objeto JSON desacoplado y verifica la firma Ed25519 sobre exactamente esos mismos bytes. Todas las comprobaciones semánticas posteriores (identidad, entorno, digest, desafío, activos, aislamiento y vigencia) leen únicamente la copia reconstruida. Los campos escalares del sobre (identidad del attestor, algoritmo y firma) también se capturan antes de consultar otro proveedor. Así, una mutación posterior del objeto retenido por el proveedor no cambia los claims que se validan.

Una prueba determinista modifica el objeto original inmediatamente después de que Ed25519 verifica la firma y confirma que la decisión sigue basándose en el snapshot firmado. Esto mitiga el TOCTOU de mutabilidad en el límite de la atestación dentro del proceso; no autentica ni hace anti-rollback el proveedor de claves/revocaciones de attestors (A-10), que continúa siendo un hallazgo abierto.
