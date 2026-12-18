# Registro autenticado de confianza de attestors

Fecha: 2026-12-18  
Estado: contrato e implementación de proveedor; no conectado a una raíz de confianza de producción.

## Flujo

`AuthenticatedAttestorTrustProvider` verifica cada snapshot firmado Ed25519 por una clave raíz fijada fuera del proceso. El snapshot incluye esquema, revisión, vigencia, mapa de attestors y lista de revocación. Devuelve el formato que consume `LabAuthorizationTrustVerifier`: `trusted_public_keys` y `revoked_attestor_ids`, por lo que puede suministrarse como su `attestor_trust_provider`.

## Garantías del código

- Firma con separación de dominio y snapshot JSON canónico.
- Copia desacoplada reconstruida desde los bytes firmados.
- Identidad de clave raíz y algoritmo fijados.
- Revisión entera creciente y fingerprint SHA-256 del contenido firmado.
- Checkpoint externo preaprovisionado; ausencia siempre falla cerrado.
- CAS solo se acepta con booleano literal `True`; lectura posterior exacta.
- Rollback y mutación de contenido sin incrementar revisión rechazados.
- Vigencia máxima configurable hasta 60 segundos y revalidación después del I/O.
- Claves públicas Ed25519 de 32 bytes y revocaciones validadas; un attestor revocado no puede seguir en el mapa confiable.

## Contrato obligatorio del checkpoint

`read() -> {revision, fingerprint}` y `compare_and_set(old_revision, new_revision, fingerprint) -> bool`. Debe ser autenticado, durable entre reinicios, linealizable, resistente a rollback tras failover/restauración y separado por namespace. El genesis se aprovisiona fuera de banda con doble control. Los resultados ambiguos fallan cerrados; un reintento puede reconciliar leyendo la revisión/fingerprint ya confirmados.

## Límites y riesgos restantes

Los tests usan un checkpoint en memoria: no demuestran durabilidad, linealizabilidad, autenticación, disponibilidad ni anti-rollback de un servicio real. La clave raíz fijada y su rotación requieren un procedimiento fuera de banda; no existe aún una cadena de rotación automatizada. La frescura usa el reloj UTC configurado y, por tanto, sigue pendiente la integración de tiempo confiable descrita en `TRUST_BACKEND_AND_TIME_CONTRACTS.md`. El snapshot firmado no mide por sí mismo máquinas, TPM/TEE, aislamiento, firewall ni inventario físico.

No se conecta proveedor real, no se activa Equipo A y no se habilitan operaciones de red. La integración en el verificador requiere pasar explícitamente una instancia de este proveedor como `attestor_trust_provider`.
