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

`TrustedTimeVerifier.now` devuelve un `datetime` conservador y puede inyectarse como `clock=` en `AuthenticatedOperatorRegistryProvider` y `LabAuthorizationTrustVerifier`. Esta PR no sustituye automáticamente los relojes existentes: la integración debe hacerse explícitamente después de seleccionar y evaluar una autoridad. Cada llamada obtiene una muestra nueva, por lo que el proveedor y el almacén deben tener timeouts de transporte inferiores al presupuesto de la operación.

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
