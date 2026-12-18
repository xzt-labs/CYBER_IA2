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

## Uso de la verificación

El operador configura `Ed25519KeyringVerifier` con el mapa de claves públicas confiables y la lista de IDs revocados. Para cada autorización, firma el contrato con `sign_authorization`, obtiene el verificador ligado a ese sobre mediante `verifier_for` y pasa ese callable al adaptador de laboratorio. El adaptador vuelve a autenticar el contrato en cada operación. La firma no debe exponerse en logs ni incluir material privado. El presupuesto de operaciones del adaptador sintético actual vive en memoria y se reinicia al recrear el proceso; no es un contador durable ni una defensa contra replay entre reinicios.

## Adaptador sintético

`SyntheticLabAdapter` solo acepta registros previamente cargados en memoria y ofrece tres operaciones fijas:

- `fixture.inventory`: lista IDs de registros.
- `fixture.read`: devuelve un registro sintético.
- `fixture.compare`: compara un registro con un valor esperado.

No interpreta IDs como direcciones, no abre sockets, no usa DNS, no ejecuta comandos, no carga plugins y no tiene funciones de escaneo o explotación. Revalida la autorización en cada llamada, aplica allowlist exacta de activo/técnica/argumentos, presupuesto y límite de bytes.

## Límites pendientes

Antes de cualquier adaptador conectado a un laboratorio real harán falta:

1. Gestión operativa de claves (custodia, rotación, revocación distribuida, auditoría y recuperación).
2. Identidad/autorización del firmante verificada contra un registro externo de operadores.
3. Atestación independiente del aislamiento y de que el entorno/activos corresponden a los IDs autorizados.
4. Integración con el ledger, límites temporales, consumo atómico/durable del presupuesto, protección contra replay y parada externa verificable.
5. Laboratorio deliberadamente vulnerable, aislado y autorizado; pruebas negativas y revisión independiente.

Este cambio no habilita actividad de red, no valida hallazgos en aplicaciones desplegadas y no promueve ninguna Skill. Las pruebas usan claves efímeras generadas dentro del test, nunca claves de producción.
