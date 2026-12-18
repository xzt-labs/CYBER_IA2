# Custodia de la raíz de promoción de Skills

## Estado y alcance

Este documento define un contrato de despliegue para la clave pública Ed25519 que autoriza la promoción de Skills de Equipo A. No crea ni aprovisiona una clave, no configura secretos de GitHub y no activa Skills. La implementación de esta PR añade un lector estricto de un archivo público de confianza y pruebas sintéticas; todavía no integra ese lector en el planificador o el ejecutor de tareas.

La clave pública no es secreta. Su **integridad y procedencia** son críticas: quien pueda sustituirla puede hacer que el sistema confíe en promociones firmadas por una clave distinta.

## Fuente autorizada

1. La ruta absoluta del archivo se fija en la configuración de despliegue revisada y versionada por el operador de infraestructura. No se obtiene de un objetivo, prompt, resultado de modelo, catálogo de Skills, plugin, argumento de tarea ni variable de entorno controlable por el agente.
2. Ruta de referencia para un despliegue Linux: `/etc/cyber-ia2/trust/activation-ed25519.pub`. Es un contrato de ejemplo, no una ruta configurada ni existente en este repositorio.
3. El archivo contiene exactamente 32 bytes binarios: clave pública Ed25519 en formato raw. No contiene PEM, JSON, texto hexadecimal ni salto de línea.
4. El archivo y sus directorios deben ser propiedad de root (UID 0) o de la identidad de deployment designada, sin permisos de escritura para grupo/otros. En producción se recomienda root:root, directorios no escribibles por el proceso de aplicación y archivo legible pero no escribible por ese proceso.
5. El proceso de aplicación debe ejecutarse sin privilegios de root y no debe poder modificar el archivo ni ninguno de sus directorios. El despliegue debe impedir que el agente cambie su identidad, montaje, namespace o configuración del servicio.

El lector `activation_trust_root.load_activation_public_key` exige ruta absoluta normalizada, abre cada componente con descriptores relativos y sin seguir enlaces simbólicos, y comprueba propietario, tipo, permisos, número de enlaces y tamaño del archivo. El UID esperado se entrega desde configuración de deployment confiable, no desde el agente. El lector falla cerrado si la plataforma no soporta estas operaciones.

## Custodia de la clave privada firmante

- La clave privada correspondiente nunca se guarda en este repositorio, en CI, en el catálogo, en el host de ejecución ni en el contexto del modelo.
- La generación, custodia y uso de la clave privada corresponden a un proceso administrativo independiente. El custodio debe mantenerla fuera del plano de ejecución del agente y registrar cada operación de firma.
- La promoción requiere dos personas distintas: una prepara el paquete y su evidencia; otra revisa el alcance, los digests y la aprobación antes de autorizar la firma.
- La firma debe cubrir el catálogo canónico, los digests SHA-256 de todos los manifiestos y documentos, y el separador de dominio `CYBER_IA2_AUDIT_SKILL_ACTIVATION_V1\\x00`.
- No se debe firmar una promoción si falta una revisión, hay una evidencia pendiente o el paquete cambia después de la revisión.

Este repositorio todavía no implementa una herramienta de firma ni un flujo de doble control. No simular esa garantía con un script que genere o almacene claves dentro de CI.

## Rotación y revocación

La implementación de desarrollo `activation_keyring.py` define un bundle de confianza versionado para las claves de promoción:

- Tres claves públicas Ed25519 de autoridad, con IDs distintos y provisionadas fuera de banda. Cada bundle requiere firmas válidas de al menos **2 de las 3** autoridades.
- Las firmas cubren JSON canónico con un separador de dominio independiente (`CYBER_IA2_ACTIVATION_KEYRING_V1\\x00`). Se rechazan firmas duplicadas, IDs desconocidos, claves repetidas y formatos no canónicos o fuera de límites.
- El bundle contiene revisión monotónica, fechas de emisión/expiración, claves de promoción identificadas por key ID y lista de revocación. La vigencia máxima es de cinco minutos y se valida con `TrustedTimeClock`.
- El checkpoint de bundle y el almacén de tombstones de revocación son interfaces separadas. El almacén de tombstones conserva acumulativamente cada key ID revocado: una revisión posterior no puede omitirlo ni volver a confiar en esa clave. Ambos requieren CAS literal `True`, lectura posterior exacta y estado persistente anti-rollback.
- Una revocación y el alta de una clave sustituta pueden publicarse en el mismo bundle firmado. La clave revocada debe desaparecer de `keys` y permanecer en `revoked_key_ids`.

### Modelo de custodia y límites

Las tres autoridades son raíces offline/deployment; su clave pública de quorum debe fijarse mediante configuración de infraestructura revisada independientemente. La rotación de las propias autoridades no se delega a un bundle firmado por ellas mismas: exige un procedimiento externo de re-bootstrap con doble control, verificación independiente de las nuevas tres claves y transición documentada. Si se sospecha compromiso del quorum raíz, detener promociones y mantener Skills desactivadas hasta reaprovisionar la raíz por un canal independiente.

La implementación no contiene signer, no genera claves, no selecciona ni provisiona HSM/proveedor, y no implementa almacenes persistentes reales. Los stores usados en tests son dobles en memoria. No se integra todavía con `AuditSkillRegistry`, `TaskPlanner` ni el ejecutor; por tanto, no cambia qué Skills pueden cargarse ni activa Equipo A. No es una solución operativa ni una garantía de custodia de las claves raíz.

## Pruebas y límites

`tests/test_activation_trust_root.py` verifica lectura válida y rechazo de rutas relativas, traversal, enlaces simbólicos en archivo/directorios, permisos inseguros, propietario inesperado, tamaño incorrecto y UID booleano/malformado. La suite se ejecuta en CI.

Estas pruebas comprueban el comportamiento del lector en el sistema de archivos de CI; no demuestran:
- que el plano de despliegue sea independiente del agente;
- que el host, kernel, cuenta root o configuración del servicio sean confiables;
- que la clave privada esté bajo custodia externa;
- que exista doble control humano;
- que rotación, revocación, anti-rollback o respuesta a compromiso estén automatizados;
- que la firma de una Skill autorice herramientas, red o acceso a activos.

El lector no constituye una sandbox contra compromiso del proceso, ejecución arbitraria con los mismos privilegios ni administrador del host.

## Gate antes de cualquier integración operativa

La integración futura debe demostrar, con un deployment de prueba aislado y sin activar Equipo A:

- ruta fija y no controlable por el modelo;
- propietario root y permisos/ACL/montajes verificados;
- identidad de servicio no privilegiada;
- imposibilidad de escritura desde proceso, agente, Skills, plugins y CI;
- auditoría externa de cambios de trust root;
- prueba de reemplazo por symlink, archivo, directorio, hardlink, permisos y carrera de apertura;
- rotación/revocación y anti-rollback documentados y ensayados;
- revisión independiente de la cadena de custodia y de la herramienta de firma.

**Estado actual: diseño y lector local comprobable; sin raíz real, sin signer, sin deployment de confianza, sin integración runtime y sin activación. Equipo A permanece desactivado.**
