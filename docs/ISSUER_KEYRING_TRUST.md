# Registro autenticado de claves emisoras

`AuthenticatedIssuerKeyringProvider` verifica snapshots JSON canónicos firmados Ed25519 por una raíz fijada fuera del proceso. Devuelve el esquema exacto que consume `LiveEd25519KeyringVerifier`: `schema`, `revision`, `trusted_public_keys` y `revoked_key_ids`. Debe inyectarse explícitamente como `trust_provider`.

## Garantías
- Firma con separación de dominio e identidad de raíz fijada.
- Copia desacoplada reconstruida desde bytes firmados.
- Revisión creciente y fingerprint SHA-256; rechazo de rollback y cambios sin nueva revisión.
- Checkpoint externo preaprovisionado; CAS literal `True` y lectura posterior exacta.
- Vigencia máxima de 60 segundos y revalidación tras I/O.
- Claves Ed25519 de 32 bytes, IDs estrictos y revocaciones sin duplicados.
- Una clave revocada no puede permanecer en el mapa activo.

## Checkpoint obligatorio
`read() -> {revision, fingerprint}`; `compare_and_set(old_revision, new_revision, fingerprint) -> bool`. Backend autenticado, durable, linealizable y anti-rollback tras reinicios/failover. Genesis fuera de banda con doble control.

## Límites
Tests con dobles en memoria no demuestran propiedades del backend real. Raíz y rotación siguen siendo fuera de banda. Frescura depende del reloj UTC configurado; falta integrar el verificador de tiempo confiable. No se conecta proveedor real ni se activa Equipo A.
