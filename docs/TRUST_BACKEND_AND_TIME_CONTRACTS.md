# Contratos de infraestructura de confianza: checkpoint externo y tiempo confiable

Fecha: 2026-12-18  
Estado: contratos provider-neutral y pruebas con dobles locales; sin proveedores ni infraestructura real conectados.

## Objetivo y límites

Este documento convierte los requisitos de F-01/F-02/F-05/F-08 en contratos comprobables sin seleccionar un proveedor. No crea clientes cloud, no configura HSM/KMS, no conecta NTP/PTP, no modifica la autorización de laboratorio y no habilita Skills. Los tests demuestran el comportamiento del consumidor frente a dobles controlados; no prueban las garantías operativas de un servicio externo.

## A. Checkpoint monotónico externo para el registro de operadores

Interfaz existente, formalizada en `trust_infrastructure_contracts.ExternalMonotonicCheckpointStore`:

- `read() -> {revision, fingerprint}`
- `compare_and_set(expected_revision, new_revision, fingerprint) -> bool`

### Invariantes obligatorios del backend

1. **Lectura autenticada:** la respuesta debe proceder del servicio autoritativo y protegerse en tránsito y en el límite de identidad del cliente. TLS autenticado/mTLS o un mecanismo equivalente es responsabilidad del adaptador concreto.
2. **Linearizabilidad:** cada lectura observa el último commit completado y cada CAS es una única operación atómica. Dos escritores con el mismo valor esperado no pueden ganar ambos.
3. **Durabilidad:** un CAS confirmado sobrevive a reinicio de proceso, host, nodo y failover.
4. **Anti-rollback:** restaurar una copia antigua, snapshot o backup no puede reducir la revisión visible. Esto debe garantizarlo el servicio o una raíz de confianza independiente, no el SQLite local.
5. **Separación de dominios:** cada registro/tenant/ambiente/propósito usa namespace distinto; las credenciales de un namespace no permiten alterar otro.
6. **Genesis fuera de banda:** aprovisionar la primera pareja revisión/fingerprint por procedimiento administrativo autenticado, auditado y con doble control. El verificador nunca crea genesis. `None` es rechazo.
7. **CAS inequívoco:** solo el booleano literal `True` es confirmación. `False`, timeout o excepción no autorizan. Después de `True`, leer y comparar exactamente revisión y fingerprint.
8. **Recuperación:** tras respuesta ambigua, fallar cerrado. La siguiente operación puede reconciliar solo si lee la revisión/fingerprint ya confirmados y la firma del snapshot sigue siendo válida.

### Contrato de conformance para cualquier adaptador futuro

Antes de integrar un backend, su suite debe demostrar: dos escritores concurrentes con el mismo expected_revision → un solo ganador; lectura posterior exacta; confirmación durable después de reinicio/failover; rechazo de expected_revision obsoleto; rechazo de rollback de backup; autenticación/autorización por namespace; timeouts y respuestas ambiguas; pérdida de conectividad; y auditoría de operaciones. La prueba de rollback debe ejercitar el servicio real y su mecanismo de recuperación, no solo un mock.

## B. Fuente temporal confiable

Nuevo módulo: `trusted_time.py`. Interfaz: proveedor que recibe un desafío aleatorio de 256 bits y devuelve una muestra Ed25519 firmada. Campos exactos:

- `schema`: `cyber-ia2-trusted-time-sample-v1`
- `source_id`: identidad fijada de la autoridad temporal
- `sequence`: entero positivo estrictamente creciente
- `challenge`: nonce recibido en esa llamada
- `utc_time`: límite superior conservador de UTC con zona horaria, ya ajustado por la autoridad para incluir su incertidumbre declarada
- `uncertainty_ms`: incertidumbre declarada
- `valid_for_ms`: vigencia de la muestra, máximo 10 segundos

El verificador comprueba firma, identidad, esquema, nonce, tipos, incertidumbre (por defecto máximo 1.000 ms), vigencia, tiempo transcurrido con reloj monotónico y secuencia persistente. La autoridad firma `utc_time` como límite superior conservador que ya incorpora su incertidumbre declarada; `uncertainty_ms` se valida como cota de calidad y no se suma de nuevo. El verificador añade todo el tiempo monotónico consumido, incluido el acceso al checkpoint. Se exige que los límites superiores firmados nunca retrocedan.

### Anti-replay y anti-rollback temporal

El proveedor necesita un almacén de secuencia separado, implementando `TrustedTimeSequenceStore`:

- `read() -> {sequence, utc_time, fingerprint}`
- `compare_and_set(expected_sequence, new_sequence, utc_time, fingerprint) -> bool`

Genesis debe aprovisionarse fuera de banda con sequence=0, utc_time=null y `TRUSTED_TIME_GENESIS_FINGERPRINT`. Se rechazan ausencia, secuencia repetida/decreciente, tiempo UTC que retrocede, CAS ambiguo y lectura posterior distinta. El desafío aleatorio impide reproducir una respuesta firmada capturada para otra solicitud; la secuencia persistente evita rollback entre reinicios. La autoridad debe emitir una secuencia estrictamente creciente y no firmar tiempos regresivos.

La clave pública de la autoridad se fija en configuración confiable y la clave privada permanece fuera de CYBER_IA2. La autoridad temporal y el backend de secuencia son dos raíces de confianza distintas. No se asume que la firma por sí sola garantice disponibilidad, exactitud del reloj o honestidad operacional.

### Integración futura

`TrustedTimeVerifier.now` devuelve un `datetime` conservador. Debe envolverse en `TrustedTimeClock`, y solo esa instancia puede inyectarse como `clock=` en los proveedores de claves emisoras, registro de operadores, attestors y verificador de autorización. Cada llamada obtiene una muestra nueva, por lo que el proveedor y el almacén deben tener timeouts de transporte inferiores al presupuesto de la operación.

## C. Pruebas añadidas

`tests/test_trusted_time.py` cubre:
- muestra firmada ligada a nonce;
- replay de respuesta capturada;
- firma/identidad inválida;
- secuencia y UTC regresivos;
- genesis ausente;
- incertidumbre, vigencia y secuencia malformadas;
- latencia total y expiración durante I/O de checkpoint;
- CAS fallido/ambiguo y lectura posterior incorrecta;
- concurrencia con un solo ganador.

El doble usa lock y CAS atómico en memoria. No acredita persistencia, seguridad de red, autenticación, failover, exactitud del reloj ni anti-rollback de un proveedor real.

## D. Criterios de salida antes de cualquier proveedor real

- Revisión de seguridad independiente de los contratos y threat model.
- Definir responsables y procedimiento de doble control para genesis/recuperación.
- Comparar proveedores candidatos por garantías verificables, no por marketing.
- Validar con pruebas de integración aisladas: concurrencia distribuida, failover, restauración, particiones, revocación de credenciales, límites de latencia y auditoría.
- No activar Equipo A ni autorizar objetivos reales hasta demostrar todas las garantías requeridas.

**Dictamen:** contratos de software y pruebas sintéticas disponibles para revisión. No existe todavía un checkpoint externo ni una fuente temporal confiable conectados; por tanto no se declara cerrada la brecha de producción.


## E. Integración obligatoria del tiempo en la cadena de autorización (A-12)

Se añade `TrustedTimeClock` en `trusted_time.py` y `trusted_time_integration.py` para evitar que la composición de autorización mezcle relojes. `TrustedTimeClock` delega cada llamada a `TrustedTimeVerifier.now()`: no almacena una hora, no consulta `datetime.now()` y propaga cualquier fallo de la autoridad o del checkpoint. Cada lectura obtiene una muestra firmada y un nonce nuevos.

La composición debe construir los tres proveedores temporales con **la misma instancia** de `TrustedTimeClock`:

- `AuthenticatedIssuerKeyringProvider(..., clock=trusted_clock)`: vigencia del snapshot de claves emisoras.
- `AuthenticatedOperatorRegistryProvider(..., clock=trusted_clock)`: vigencia del registro de operadores.
- `AuthenticatedAttestorTrustProvider(..., clock=trusted_clock)`: vigencia del registro de attestors.
- `build_trusted_time_lab_authorization_verifier(..., clock=trusted_clock)`: vigencia de la autorización y comprobación final después de todas las consultas.


**Endurecimiento aplicado en esta PR apilada:** los cuatro constructores de autorización ya no tienen un reloj predeterminado y rechazan cualquier callable que no sea una instancia de `TrustedTimeClock`; además, `TrustedTimeClock` solo acepta una instancia de `TrustedTimeVerifier`, no objetos duck-typed. No existe fallback a `datetime.now(timezone.utc)` ni se acepta una lambda local como fuente temporal. Las pruebas unitarias se adaptaron para usar el adaptador tipado con fuentes sintéticas controladas.

El constructor de composición comprueba identidad de objeto, no solo igualdad de valores: rechaza proveedores creados con otro reloj y rechaza un `LiveEd25519KeyringVerifier` que no esté respaldado por el proveedor de claves emisoras validado. Así evita que una ruta temporal de la cadena vuelva silenciosamente al reloj civil del host.

Ejemplo de composición (los proveedores y checkpoints concretos se aprovisionan por separado):

```python
trusted_clock = TrustedTimeClock(trusted_time_verifier)

issuer_provider = AuthenticatedIssuerKeyringProvider(
    issuer_snapshot_provider, trusted_key_id=issuer_root_id,
    trusted_public_key=issuer_root_public_key,
    checkpoint_store=issuer_checkpoint, clock=trusted_clock,
)
live_issuer = LiveEd25519KeyringVerifier(issuer_provider)

operator_provider = AuthenticatedOperatorRegistryProvider(
    operator_snapshot_provider, trusted_key_id=operator_root_id,
    trusted_public_key=operator_root_public_key,
    checkpoint_store=operator_checkpoint, clock=trusted_clock,
)
attestor_provider = AuthenticatedAttestorTrustProvider(
    attestor_snapshot_provider, trusted_key_id=attestor_root_id,
    trusted_public_key=attestor_root_public_key,
    checkpoint_store=attestor_checkpoint, clock=trusted_clock,
)

authorization_verifier = build_trusted_time_lab_authorization_verifier(
    clock=trusted_clock,
    issuer_keyring_provider=issuer_provider,
    live_issuer_keyring_verifier=live_issuer,
    signature_envelope=authorization_signature,
    operator_registry_provider=operator_provider,
    environment_attestation_provider=environment_attestation_provider,
    attestor_trust_provider=attestor_provider,
)
```

La composición hace varias consultas de tiempo por autorización (incluidas las comprobaciones posteriores al I/O de los checkpoints). El presupuesto total del verificador debe cubrirlas y cada transporte/checkpoint debe imponer su propio timeout. Un fallo, muestra expirada, secuencia repetida, reloj no válido o checkpoint ambiguo rechaza la operación; no hay fallback a la hora local.

### Alcance de la corrección

La integración de software y su composición comprobable quedan implementadas en esta PR. **No queda demostrada una fuente temporal operativa**: siguen pendientes una autoridad temporal real, su clave pública fijada mediante procedimiento seguro, un almacén de secuencia durable/linealizable/anti-rollback y pruebas de conformidad sobre esos servicios. Los dobles en memoria solo validan el comportamiento del consumidor. Por tanto A-12 queda mitigado en la ruta de composición, pero la cadena continúa **NO APTO para operaciones en laboratorio real** y Equipo A permanece desactivado.


## Shared quorum for authorization trust checkpoints

The issuer-keyring, operator-registry and attestor-trust providers all consume
the revision/fingerprint checkpoint contract. They must not be wired directly
to a single unreplicated checkpoint in the trusted authorization composition.

`quorum_checkpoint.py` provides `QuorumMonotonicCheckpointStore`, a 2-of-3
adapter implementing `ExternalMonotonicCheckpointStore`. The secure composition
builder requires this adapter for all three trust domains. Each domain must use
its own independently provisioned namespace and checkpoint history; do not
reuse one namespace across issuer, operator and attestor trust state.

The adapter fails closed on malformed successful responses, a minority higher
revision, conflicting fingerprints, insufficient read quorum, non-boolean CAS
results, or ambiguous partial writes. It accepts a write only after exact
read-after-write confirmation by two replicas. A lagging replica can be advanced
from a quorum-confirmed older revision. A partial write without a majority blocks
the trust chain and requires audited out-of-band reconciliation.

This is a client-side quorum contract. It assumes three independent,
authenticated, durable and linearizable checkpoint services. Three endpoints
or namespaces backed by one administrative or restore plane are not independent.
The quorum does not protect against rollback/compromise of two replicas or a
shared control plane. The time-sequence quorum remains a separate typed
interface because it stores sequence plus UTC value, whereas authorization
trust snapshots store revision plus fingerprint.

All providers continue to use synthetic checkpoint stores in unit tests.
No production provider, credential, endpoint, account or service has been
selected or connected. Production remains **NO APTO**.


## Authorization composition boundary hardening

The trusted-time composition builder now requires the exact repository
implementations for all signed trust domains:
`AuthenticatedIssuerKeyringProvider`,
`LiveEd25519KeyringVerifier`,
`AuthenticatedOperatorRegistryProvider`, and
`AuthenticatedAttestorTrustProvider`. Attribute-compatible callables and
subclasses are rejected; merely exposing a clock and checkpoint attribute is
not proof that a provider verifies signed snapshots. The builder also checks
that all three quorum stores and all nine replica objects are distinct.

The authorization verifier now obtains trusted time and captures the input as
bounded canonical JSON before calling the issuer-signature callback. It
validates that detached snapshot first and gives the callback a separate copy,
so mutation by the original caller or a callback cannot change the policy
subsequently checked against operator authority and environment attestation.

The issuer-keyring snapshot domain separator is a real trailing NUL byte,
matching the intended domain-separation contract. Dedicated issuer-keyring
and structural-consolidation regression suites are explicitly run by both CI
workflows; their inclusion is not inferred from the general workflow status.

These are software composition guarantees. They do not prove that configured
remote services are independently administered, durable, linearizable, or
rollback-resistant, and they do not measure real environment isolation.
