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

La implementación actual acepta una única clave pública raw por verificación. No hay key ID, conjunto de claves, bundle de rotación, revocación dinámica ni hot reload.

Hasta implementar y auditar esos mecanismos, la rotación es una operación de despliegue controlada:

1. Suspender nuevas promociones y mantener las Skills desactivadas.
2. Aprovisionar la nueva clave pública mediante el plano de configuración de infraestructura, con revisión independiente y cambio auditable.
3. Volver a firmar el catálogo aprobado con la clave privada correspondiente; la firma anterior no debe conservar autoridad.
4. Desplegar de forma atómica la nueva clave y el catálogo firmado, con versión de configuración monotónica gestionada fuera del proceso.
5. Reiniciar los procesos que cargan la confianza y verificar por separado que la clave anterior ya no valida y la nueva sí.
6. Ante sospecha de compromiso, retirar la clave comprometida, bloquear promoción y revertir a estado sin Skills activas. No restaurar una versión de configuración antigua para recuperar disponibilidad.

No se debe implementar una ventana de confianza simultánea entre claves sin una decisión explícita, política de expiración y pruebas de rollback/replay. La revocación no es instantánea en procesos ya iniciados hasta que se reinicien: este límite debe resolverse antes de producción.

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
