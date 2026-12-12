# CYBER_IA2

**Plataforma agéntica modular para investigación, ingeniería, experimentación y aprendizaje verificable.**

[![Estado](https://img.shields.io/badge/estado-en%20construcci%C3%B3n-blue)]()
[![Arquitectura](https://img.shields.io/badge/arquitectura-multiagente-informational)]()
[![Enfoque](https://img.shields.io/badge/enfoque-evidencia%20y%20verificaci%C3%B3n-success)]()

CYBER_IA2 es un proyecto independiente orientado a construir una plataforma de inteligencia artificial capaz de **planificar tareas, investigar, utilizar herramientas, desarrollar soluciones, ejecutar experimentos, verificar resultados y conservar experiencias reutilizables**.

No se plantea como un chatbot convencional. Su objetivo es evolucionar hacia un entorno de trabajo multiagente en el que los modelos, agentes, herramientas, memoria y conocimiento estén desacoplados y puedan sustituirse o ampliarse sin reconstruir todo el sistema.

> **Principio rector:** ninguna capacidad debe darse por implementada o validada por estar documentada. El estado real de cada función se demuestra mediante código, pruebas y evidencias reproducibles.

---

## Índice

- [Visión y objetivos](#visión-y-objetivos)
- [Principios de diseño](#principios-de-diseño)
- [Arquitectura objetivo](#arquitectura-objetivo)
- [Sistema multiagente](#sistema-multiagente)
- [Aprendizaje y conocimiento](#aprendizaje-y-conocimiento)
- [Memoria y experiencia](#memoria-y-experiencia)
- [Herramientas e integraciones](#herramientas-e-integraciones)
- [Ejecución y desarrollo de software](#ejecución-y-desarrollo-de-software)
- [Seguridad y autonomía controlada](#seguridad-y-autonomía-controlada)
- [Verificación y calidad](#verificación-y-calidad)
- [Independencia de modelos y hardware](#independencia-de-modelos-y-hardware)
- [Migración desde CYBER_AI](#migración-desde-cyber_ai)
- [Hoja de ruta](#hoja-de-ruta)
- [Estado del proyecto](#estado-del-proyecto)
- [Contribución y cambios](#contribución-y-cambios)
- [Licencia](#licencia)

---

## Visión y objetivos

Construir una plataforma que pueda recibir un objetivo complejo y convertirlo en un proceso trazable de trabajo:

1. Interpretar el objetivo y determinar sus requisitos.
2. Dividirlo en tareas y asignar responsabilidades.
3. Identificar conocimientos, fuentes y herramientas necesarios.
4. Investigar y contrastar información.
5. Diseñar una solución y justificar sus decisiones.
6. Ejecutar el trabajo en un entorno apropiado.
7. Evaluar los resultados mediante pruebas y criterios definidos.
8. Registrar evidencias, errores, decisiones y aprendizajes.
9. Reutilizar los resultados válidos en tareas futuras.

### Objetivos técnicos

- Orquestación de agentes especializados y cooperación entre ellos.
- Investigación autónoma bajo objetivos, permisos y límites explícitos.
- Aprendizaje híbrido a partir de documentación, código, experimentos y experiencia.
- Biblioteca de conocimiento consultable y con procedencia verificable.
- Uso de herramientas mediante interfaces y permisos controlados.
- Memoria persistente de tareas, decisiones, resultados y fallos.
- Desarrollo de software con pruebas antes de aceptar cambios.
- Compatibilidad con modelos locales y servicios externos.
- Observabilidad del sistema: actividad, recursos, errores y estado de ejecución.
- Evolución progresiva sin perder trazabilidad ni estabilidad.

## Principios de diseño

| Principio | Aplicación |
|---|---|
| Modularidad | Componentes independientes con contratos explícitos. |
| Evidencia primero | Las afirmaciones de funcionamiento requieren pruebas. |
| Seguridad por diseño | Permisos mínimos, aislamiento y validación de operaciones. |
| Trazabilidad | Decisiones, herramientas y resultados dejan registros. |
| Reproducibilidad | Las pruebas y experimentos deben poder repetirse. |
| Separación de responsabilidades | Planificación, ejecución, investigación y evaluación no se confunden. |
| Independencia tecnológica | Los agentes no dependen de un único proveedor o modelo. |
| Evolución controlada | Los cambios se prueban antes de incorporarse a versiones estables. |
| Honestidad operativa | Se distingue lo implementado de lo planificado y lo experimental. |

## Arquitectura objetivo

La arquitectura se organiza en capas. Los límites entre ellas deben mantenerse explícitos para evitar dependencias innecesarias.

```text
                    USUARIO / OBJETIVO
                            |
                            v
                 INTERFAZ Y API DE CONTROL
                            |
                            v
                  ORQUESTADOR CENTRAL
                            |
              +-------------+-------------+
              |             |             |
              v             v             v
          PLANIFICACIÓN  INVESTIGACIÓN  EJECUCIÓN
              |             |             |
              +-------------+-------------+
                            |
                            v
                    AGENTES ESPECIALIZADOS
                            |
             +--------------+--------------+
             |              |              |
             v              v              v
          MODELOS        HERRAMIENTAS     MEMORIA
             |              |              |
             +--------------+--------------+
                            |
                            v
                 VERIFICACIÓN Y EVIDENCIAS
                            |
                            v
                RESULTADOS Y EXPERIENCIAS
                            |
                            v
                  MEJORA CONTROLADA
```

### Capas y responsabilidades

1. **Interfaz y control:** recepción de objetivos, configuración, estado y resultados.
2. **Orquestación:** planificación, asignación, dependencias, prioridades y ciclo de vida de tareas.
3. **Agentes:** ejecución de responsabilidades especializadas mediante contratos definidos.
4. **Adaptadores de modelos:** selección, configuración y comunicación con modelos locales o remotos.
5. **Herramientas:** capacidades externas invocables mediante interfaces controladas.
6. **Conocimiento y memoria:** documentos, índices, relaciones, experiencias y procedencia.
7. **Verificación:** pruebas, validaciones, revisión de resultados y criterios de aceptación.
8. **Observabilidad:** registros, métricas, consumo de recursos y auditoría de operaciones.

Esta es la arquitectura objetivo. La estructura efectiva deberá documentarse conforme se implemente y valide cada componente.

## Sistema multiagente

Los agentes son unidades de trabajo especializadas. Cada uno debe tener una responsabilidad concreta, entradas y salidas definidas, herramientas autorizadas, límites de ejecución y criterios de finalización.

### Roles previstos

| Agente | Responsabilidad principal |
|---|---|
| **NEXO** | Coordinar el trabajo, interpretar objetivos, planificar y distribuir tareas. |
| **INVESTIGADOR** | Localizar, recopilar, analizar y contrastar documentación y fuentes. |
| **FORJA** | Diseñar, desarrollar, modificar y probar software. |
| **VERITAS** | Auditar afirmaciones, procedimientos, código y resultados. |
| **FILTRO** | Aplicar validaciones de entrada, salida y políticas operativas. |
| **FARO** | Supervisar tareas, estados, dependencias y señales de operación. |
| **ECO** | Recuperar conocimiento y experiencias relevantes para cada tarea. |

Estos nombres representan roles arquitectónicos previstos; no implican que todos estén implementados o activos.

### Contrato mínimo de un agente

Cada agente deberá declarar:

- Identificador y versión.
- Responsabilidad y alcance.
- Tipos de tareas aceptadas.
- Entradas y salidas estructuradas.
- Modelo o proveedor asignado, cuando corresponda.
- Herramientas permitidas.
- Permisos y límites.
- Tiempo máximo y política de reintentos.
- Condiciones de éxito y fallo.
- Evidencias que debe producir.

Los agentes no deben modificar directamente el estado de otros componentes sin pasar por las interfaces autorizadas.

## Aprendizaje y conocimiento

CYBER_IA2 contempla un enfoque de aprendizaje híbrido. La adquisición de información, su validación y su incorporación a la biblioteca son procesos diferentes.

### Fuentes de conocimiento

- Documentación técnica y científica oficial.
- Estándares, especificaciones y publicaciones institucionales.
- Repositorios y código fuente autorizado.
- Documentación local proporcionada al sistema.
- Resultados de experimentos controlados.
- Informes de pruebas y experiencias previas.
- Fuentes externas evaluadas según su calidad y procedencia.

### Flujo de incorporación

1. Definir la necesidad de conocimiento.
2. Identificar fuentes permitidas y pertinentes.
3. Obtener el material respetando acceso, licencia y condiciones de uso.
4. Registrar origen, fecha, versión e integridad.
5. Extraer y estructurar el contenido.
6. Contrastar afirmaciones y detectar contradicciones.
7. Evaluar cobertura, profundidad y aplicabilidad.
8. Ejecutar pruebas cuando el conocimiento sea operativo.
9. Aprobar, mantener pendiente o rechazar con justificación.
10. Indexar el material aceptado y conservar su trazabilidad.

### Niveles de madurez

La plataforma deberá separar, como mínimo:

- **Descubierto:** material localizado, aún sin evaluar.
- **Procesado:** contenido extraído y estructurado.
- **Contrastado:** información comparada con fuentes y evidencias.
- **Validado:** cumple criterios de calidad definidos.
- **Probado:** su aplicación operativa ha sido evaluada mediante pruebas.
- **Rechazado o pendiente:** no cumple los criterios o carece de evidencia suficiente.

La extensión de un documento o el número de secciones no son criterios suficientes para aprobar conocimiento. La evaluación debe considerar profundidad, exactitud, cobertura, vigencia, fuentes y capacidad de aplicación.

## Memoria y experiencia

El sistema debe conservar información útil para mantener continuidad entre tareas y versiones.

### Tipos de memoria

- **Contextual:** objetivo, estado y datos necesarios para continuar una tarea.
- **Técnica:** conceptos, procedimientos y conocimiento validado.
- **Episódica:** qué se hizo, en qué condiciones y qué resultado se obtuvo.
- **De decisiones:** alternativas consideradas y motivos de elección.
- **De evidencias:** pruebas, fuentes, registros y artefactos asociados.
- **Semántica:** relaciones entre conceptos, componentes y conocimientos.

### Historial de experiencias

Cada ejecución relevante debe producir un registro que incluya:

| Campo | Contenido |
|---|---|
| Identificador | ID único de la tarea o experimento. |
| Objetivo | Resultado que se pretendía conseguir. |
| Contexto | Condiciones, versiones y restricciones. |
| Agentes y modelos | Participantes y versiones utilizadas. |
| Herramientas | Capacidades invocadas y parámetros no sensibles. |
| Procedimiento | Pasos realmente ejecutados. |
| Cambios | Archivos, componentes o datos modificados. |
| Pruebas | Pruebas ejecutadas y sus resultados. |
| Evidencias | Referencias a registros y artefactos verificables. |
| Resultado | Éxito, parcial, fallo o no concluyente. |
| Diagnóstico | Causa conocida o hipótesis pendiente. |
| Reutilización | Condiciones bajo las que la experiencia puede aplicarse. |

Los errores y resultados negativos también deben conservarse. Una experiencia fallida puede ser útil, pero no debe convertirse automáticamente en una regla general.

## Herramientas e integraciones

Los agentes podrán acceder a herramientas mediante adaptadores con contratos estables. La disponibilidad de una herramienta no implica que todos los agentes puedan utilizarla.

### Categorías previstas

- Navegación e investigación web.
- Consulta de documentación y bases de conocimiento.
- Sistema de archivos y análisis de documentos.
- Terminal y ejecución aislada de código.
- Git y plataformas de repositorios.
- Bases de datos y almacenamiento.
- Pruebas y análisis estático.
- Automatización de tareas.
- Análisis de datos y generación de informes.
- Integraciones con servicios externos.

### Requisitos de integración

Toda herramienta deberá especificar:

- Identidad y versión.
- Descripción de su función.
- Esquema de argumentos y resultados.
- Agentes autorizados.
- Permisos requeridos.
- Gestión de errores y tiempos de espera.
- Límites de uso.
- Tratamiento de credenciales y datos.
- Registro de invocaciones.
- Pruebas de integración.

Las credenciales deben gestionarse fuera del código fuente y nunca incluirse en registros, documentación pública o resultados de agentes.

## Ejecución y desarrollo de software

La plataforma deberá poder participar en ciclos completos de ingeniería:

1. Inspeccionar el proyecto y sus convenciones.
2. Identificar requisitos y criterios de aceptación.
3. Analizar dependencias y riesgos.
4. Proponer un plan de cambios.
5. Trabajar en una rama o entorno aislado.
6. Implementar cambios acotados.
7. Ejecutar pruebas específicas.
8. Ejecutar pruebas de integración y globales.
9. Revisar seguridad, regresiones y calidad.
10. Documentar los resultados y preparar la entrega.

Los archivos originales y las ramas estables deben protegerse. No se deben incorporar cambios basándose únicamente en que el código compila o en que un agente afirma haber terminado.

## Seguridad y autonomía controlada

La autonomía se implementará con límites verificables, no mediante acceso irrestricto.

### Controles requeridos

- Permisos mínimos por agente y herramienta.
- Separación entre planificación y ejecución.
- Entornos aislados para código no confiable.
- Restricciones de red y acceso a archivos.
- Validación de entradas y resultados.
- Límites de CPU, memoria, procesos y tiempo.
- Control de descargas y conexiones externas.
- Protección de secretos y credenciales.
- Registro auditable de operaciones.
- Copias de seguridad antes de cambios relevantes.
- Autorización explícita para operaciones sensibles o irreversibles.

La investigación externa deberá utilizar fuentes y destinos autorizados, respetar licencias y registrar procedencia. Los mecanismos de seguridad no deben depender exclusivamente de instrucciones escritas en el prompt de un modelo.

## Verificación y calidad

La plataforma debe distinguir entre una respuesta plausible y un resultado demostrado.

### Pirámide de verificación

1. **Validación estructural:** formatos, esquemas y contratos.
2. **Pruebas unitarias:** comportamiento de componentes individuales.
3. **Pruebas de integración:** interacción entre componentes.
4. **Pruebas funcionales:** cumplimiento de objetivos de usuario.
5. **Pruebas de regresión:** conservación de capacidades existentes.
6. **Pruebas de seguridad:** permisos, aislamiento y resistencia a entradas no confiables.
7. **Pruebas de rendimiento:** latencia, consumo y estabilidad.
8. **Evaluación de calidad:** precisión, cobertura y utilidad de resultados.

Cada resultado deberá indicar qué se probó, en qué entorno, con qué versiones y cuál fue el resultado. Las pruebas omitidas o no concluyentes deben declararse.

## Independencia de modelos y hardware

CYBER_IA2 no debe depender de un único modelo, fabricante o servicio.

### Capacidades previstas

- Modelos locales y remotos mediante adaptadores.
- Selección de modelo según la tarea.
- Configuración independiente por agente.
- Sustitución de modelos sin cambiar la lógica de negocio.
- Gestión del ciclo de vida de modelos.
- Control de concurrencia y carga de trabajo.
- Límites de memoria, CPU y tiempo.
- Medición de latencia, consumo y calidad.
- Estrategias de recuperación ante errores de proveedor.

La selección deberá equilibrar calidad, coste, latencia, privacidad y recursos disponibles. Las capacidades reales dependerán del hardware, los modelos y sus configuraciones.

## Migración desde CYBER_AI

CYBER_IA2 es un repositorio independiente. CYBER_AI se utiliza como fuente de experiencia técnica, no como una base que deba copiarse íntegramente.

La recuperación de componentes seguirá un proceso selectivo:

1. Identificar el componente y su propósito original.
2. Localizar su implementación y pruebas.
3. Revisar historial, dependencias y problemas conocidos.
4. Evaluar seguridad y compatibilidad con la nueva arquitectura.
5. Reproducir las pruebas disponibles.
6. Corregir o aislar problemas antes de migrar.
7. Adaptar el componente mediante interfaces explícitas.
8. Documentar procedencia, cambios y evidencia.
9. Integrar únicamente cuando cumpla los criterios de aceptación.

No se realizarán fusiones indiscriminadas de ramas ni se trasladarán funcionalidades por su nombre o descripción. Se conservará la procedencia de los componentes recuperados y se respetarán sus licencias.

## Hoja de ruta

La construcción se realizará por etapas. Cada etapa tendrá entregables, pruebas y criterios de salida verificables.

| Etapa | Objetivo | Criterio de salida |
|---|---|---|
| 1. Fundación | Estructura, configuración, contratos y pruebas base. | Proyecto reproducible y pruebas base satisfactorias. |
| 2. Núcleo agéntico | Orquestación, ciclo de tareas y agentes iniciales. | Tareas trazables y comunicación validada entre componentes. |
| 3. Modelos y herramientas | Adaptadores de modelos e integraciones. | Herramientas invocables con permisos y pruebas. |
| 4. Memoria y conocimiento | Persistencia, indexación y recuperación. | Datos recuperables, trazables y verificables. |
| 5. Investigación | Flujo de investigación y evaluación de fuentes. | Investigación reproducible con procedencia y controles. |
| 6. Ingeniería | Desarrollo, ejecución aislada y pruebas. | Cambios evaluados mediante pruebas automatizadas. |
| 7. Aprendizaje por experiencia | Historial y reutilización de resultados. | Experiencias estructuradas y recuperación evaluada. |
| 8. Endurecimiento | Seguridad, rendimiento y estabilidad. | Evaluaciones documentadas y criterios de aceptación cumplidos. |

Las etapas pueden desarrollarse de forma incremental, pero sus dependencias y criterios de aceptación deben respetarse.

## Estado del proyecto

**Estado general: fundación arquitectónica y construcción progresiva.**

Este repositorio parte de una base inicial y evolucionará mediante implementaciones pequeñas, revisables y verificables.

El contenido de este README describe la dirección y los requisitos del proyecto. No constituye una declaración de que todas las capacidades estén terminadas.

El estado de cada módulo deberá documentarse con una clasificación explícita:

- **Planificado:** definido, aún no implementado.
- **En desarrollo:** implementación en curso.
- **Experimental:** disponible para evaluación, sin garantías de estabilidad.
- **Implementado:** código integrado, pendiente de completar su validación.
- **Validado:** criterios y pruebas de aceptación satisfechos.
- **Deprecado:** sustituido o retirado, con referencia a la alternativa.

## Contribución y cambios

Antes de proponer o integrar cambios:

1. Revisar la documentación y las convenciones del proyecto.
2. Identificar el alcance y los componentes afectados.
3. Evitar cambios no relacionados.
4. Añadir o actualizar pruebas.
5. Ejecutar las verificaciones pertinentes.
6. Documentar limitaciones y decisiones.
7. No declarar validado aquello que no se haya probado.

Los cambios arquitectónicos deben incluir su justificación, impacto, compatibilidad y estrategia de migración.

## Licencia

La licencia del proyecto deberá declararse explícitamente en el archivo `LICENSE`. Hasta que exista una licencia publicada, no debe asumirse que el código puede reutilizarse, modificarse o redistribuirse libremente.

---

## Dirección del proyecto

CYBER_IA2 busca construir una plataforma en la que la inteligencia artificial no se limite a generar respuestas: debe poder **investigar, planificar, ejecutar, desarrollar, experimentar, verificar y aprender de sus resultados**, manteniendo un historial auditable de cómo llegó a cada conclusión.

**Conocimiento con procedencia. Ejecución con controles. Resultados con evidencia. Evolución reproducible.**
