# Prueba sintética end-to-end del Equipo A

Este caso es un fixture de datos, no una aplicación desplegada. Simula una respuesta de autorización incorrecta para un recurso sintético. No abre sockets, no escanea hosts y no ejecuta explotación.

La prueba recorre las fronteras de confianza disponibles:
1. Carga un caso sintético versionado.
2. Presenta dos observaciones con grupos de independencia diferentes.
3. VERITAS valida el hash, recibe el contexto de la afirmación y consulta un autenticador determinista de fixture.
4. El resultado de verificación se convierte en un hallazgo estructurado.
5. El contrato exige verificación independiente antes de aceptar `confirmed`.
6. El informe se valida contra el alcance y el activo declarado.

Casos negativos:
- Dos observaciones del mismo propietario cuentan como una fuente.
- Evidencia no relacionada con la afirmación no autentica el hallazgo.
- Un resultado indeterminado no puede convertirse en confirmado.

La prueba demuestra únicamente integración de contratos y lógica sobre datos sintéticos. No demuestra capacidad de descubrir vulnerabilidades en aplicaciones reales ni reemplaza un laboratorio aislado ejecutable.
