# Contrato de autorización y adaptador de laboratorio

## Estado

Implementación inicial, limitada a fixtures JSON en memoria. No es un adaptador de red ni una autorización válida para probar sistemas externos. Las ocho Skills del Equipo A permanecen en `draft`.

## Contrato versionado

`cyber-ia2-lab-authorization-v1` exige:

- Identificador de autorización, emisor, autorizante y entorno.
- Fecha de emisión y expiración con zona horaria; vigencia máxima de 24 horas.
- Lista positiva de IDs de activos (sin URLs, hosts inferidos ni comodines).
- Técnicas explícitas, limitadas a `fixture_review`, `synthetic_validation` y `read_only_inventory`.
- Presupuesto máximo de operaciones y tamaño máximo de resultado.
- Condiciones obligatorias de parada: cambio de alcance, efecto inesperado, agotamiento del presupuesto y expiración.
- Declaraciones de entorno aislado, datos sintéticos y red saliente deshabilitada.

Los campos del contrato son declaraciones que deben autenticarse. La validación estructural y el hash SHA-256 no demuestran quién autorizó la actividad ni sustituyen una firma. `authenticate_authorization` exige un adaptador de confianza externo que autentique al emisor y el contrato completo; cualquier error o respuesta distinta de `True` bloquea.

## Adaptador sintético

`SyntheticLabAdapter` solo acepta registros previamente cargados en memoria y ofrece tres operaciones fijas:

- `fixture.inventory`: lista IDs de registros.
- `fixture.read`: devuelve un registro sintético.
- `fixture.compare`: compara un registro con un valor esperado.

No interpreta IDs como direcciones, no abre sockets, no usa DNS, no ejecuta comandos, no carga plugins y no tiene funciones de escaneo o explotación. Revalida la autorización en cada llamada, aplica allowlist exacta de activo/técnica/argumentos, presupuesto y límite de bytes. Solo consume presupuesto tras una operación válida.

## Confianza y limitaciones pendientes

El verificador de autorización es una frontera de confianza, no se implementa una PKI ni una firma criptográfica en este cambio. Las pruebas usan un verificador determinista de fixture; no debe reutilizarse como autenticación de producción.

Antes de cualquier adaptador conectado a un laboratorio real harán falta, como mínimo:

1. Verificador criptográfico o registro de autorizaciones administrado fuera del modelo, con identidad del autorizante, revocación y trazabilidad.
2. Atestación independiente del aislamiento y de que el entorno/activos corresponden a los IDs autorizados.
3. Integración con el ledger de ejecución, límites temporales y parada externa verificable.
4. Allowlist de técnicas revisada por seguridad, límites por operación y control de cambios de alcance.
5. Laboratorio deliberadamente vulnerable, aislado y autorizado; pruebas negativas y revisión independiente.

Este PR no habilita actividad de red, no valida hallazgos en aplicaciones desplegadas y no promueve ninguna Skill.
