# Roadmap de KronRAG

**Adónde va:** quien necesita un RAG se lo pide a su agente de código y en segundos lo tiene funcionando en su proyecto, sin clonar KronRAG ni conocer su código. La **1.0.0** es la primera versión candidata a integrarse en KronDocs, KronFlow y KronLearn.

Aquí está **toda la planificación**, y solo aquí. Lo terminado sale de este archivo y queda en el [registro de cambios](CHANGELOG.md). Revisado el 27-12-2026.

[Estado](#estado) · [Investigación](#qué-hacen-los-demás) · [Arquitectura](#arquitectura-objetivo) · [Requisitos de la 1.0.0](#requisitos-obligatorios-de-la-100) · [Los tres proyectos](#krondocs-kronflow-y-kronlearn) · [Ciclos](#ciclos) · [Después](#después-de-la-100)

| Ciclo | Versión | Al terminar se puede… | Puntos |
|---|---|---|---|
| 0 | [0.3.0](#030-comprobar-lo-publicado) | Fiarse de la imagen que se descarga | 2 |
| 1 | [0.4.0](#040-cargar-sin-sorpresas) | Sincronizar desde una aplicación sin perder permisos ni el orden | 19 |
| 2 | [0.5.0](#050-medir-antes-de-mejorar) | Saber cuánto acierta en cada tipo de proyecto, y cuándo no sabe | 24 |
| 3 | [0.6.0](#060-documentos-reales) | Leer escaneados y tablas | 23 |
| 4 | [0.7.0](#070-muchos-clientes-a-la-vez) | Dar servicio a muchos clientes sin que uno moleste a otro | 27 |
| 5 | [0.8.0](#080-integrar-en-segundos) | Pedírselo a un agente y no tocar nada más | 27 |
| 6 | [0.9.0](#090-escala-y-recuperación) | Conocer sus límites y recuperarse de un fallo | 22 |
| 7 | [1.0.0](#100-congelar-y-aceptar) | Depender de él: contrato congelado | 21 |

## Cómo se trabaja

- **Un ciclo es una versión menor.** Empieza con la anterior publicada y comprobada; termina con sus tareas P0 hechas y los [gates](#gates) en verde.
- **Prioridad.** `P0`: sin ella no hay 1.0.0. `P1`: prevista para la 1.0.0; si el ciclo se alarga, se aplaza y su falta se escribe como límite. `P2`: después de la 1.0.0.
- **Complejidad** en puntos de Fibonacci (1, 2, 3, 5, 8). Es relativa y no se traduce a días: no hay velocidad medida. Una tarea de 13 se parte. Al cerrar el ciclo 2 se comparan los puntos con lo ocurrido y se corrige el resto.
- **El identificador de una tarea no cambia**, aunque cambie de ciclo.
- **Los umbrales se fijan antes de medir.** Si no se llega, se publica lo medido y se decide; no se baja el umbral después.
- Lo mantiene una persona: si un ciclo crece más de la mitad, se recortan P1.
- Lo que sirve a un solo proyecto se resuelve en ese proyecto, no aquí.

## Decisiones del propietario

| ID | Decisión | Hace falta para |
|---|---|---|
| P-03 | Activar en GitHub los avisos privados de seguridad, y proteger `main` y `develop` | **Que el formulario de [SECURITY.md](SECURITY.md) funcione:** hoy está apagado. Bloquea T6-06 |
| P-04 | Confirmar los [umbrales de la 1.0.0](#requisitos-obligatorios-de-la-100), que son una propuesta | Empezar el ciclo 2 |
| P-05 | Prestar una clave de OpenAI o de Azure OpenAI, y un bucket de Amazon S3, para probarlos | Decir que funcionan. Sin ellos, se publica «no probado» |
| P-01 | Confirmar Apache-2.0 ([ADR-16](docs/decisiones.md#adr-16)) | Publicar la 1.0.0 y aceptar contribuciones |
| P-02 | Color de KronRAG, y registrar su marca en KronDesignSystem | Que la consola tenga identidad propia. No bloquea |

## Estado

**Publicado** es lo que se descarga de Docker Hub. **Probado** es lo que tiene una prueba automática, no lo que promete su descripción.

| Qué | Implementado | Probado | Publicado |
|---|---|---|---|
| PDF con texto, Word, Excel, PowerPoint, texto, Markdown, HTML, CSV, JSON, XML y una página web | Sí | [Extracción](tests/test_extraction.py), con archivos creados para la prueba | 0.2.0 |
| Versiones, sin duplicados por `external_id`, reindexar sin parar | Sí | [Flujo](tests/test_flow.py), [caídas](tests/test_resilience.py) | 0.2.0 |
| Búsqueda por palabras, por significado e híbrida; filtros y permisos dentro de la consulta | Sí | [Búsqueda](tests/test_search.py), [seguridad](tests/test_security.py), [referencia](tests/test_reference.py) | 0.2.0 |
| Reordenar resultados | Sí | [Con un servidor simulado](tests/test_rerank.py); con modelos reales, solo llama.cpp | 0.2.0 |
| Respuestas con citas y su evaluación | Sí | [Respuestas](tests/test_answers.py), [juez](tests/test_judge.py); con modelos reales, 30 preguntas | 0.2.0 |
| Token de la persona con KronIAM | Sí | [Con KronIAM 1.0.1](tests/test_kroniam.py) | 0.2.0 |
| Datos sensibles, plazos de borrado, auditoría, métricas, trazas, alertas, S3, Kubernetes | Sí | [Sensibles](tests/test_sensitive.py), [plazos](tests/test_retention.py), [observabilidad](tests/test_observability.py), [S3](tests/test_s3.py), [Kubernetes](tests/test_kubernetes.py) | 0.2.0 |
| `kronrag init`, `kronrag load` y cola por orden de llegada | Sí | [Kit](tests/test_kit.py), [carga](tests/test_load.py) | 0.3.0 |
| OCR, tablas de PDF, MCP, webhooks, conectores, roles, cuotas, otro motor vectorial | No | — | — |

**Nunca probado:** macOS, Amazon S3, OpenAI, Azure, Ollama y vLLM reales, más de 20 000 fragmentos, consultas simultáneas, documentos largos o de una empresa real, lector de pantalla y una revisión de seguridad externa.

### Deuda encontrada al leer el código

| Hallazgo | Consecuencia | Tarea |
|---|---|---|
| Volver a cargar un documento sin `allowed_principals` borra los que tenía ([documents.py](kronrag/ingestion/documents.py)) | **Un documento restringido pasa a verse en toda la base.** Reproducido el 27-12-2026. La [guía](docs/integrar.md) lo advierte, pero basta un olvido | T1-21 |
| Entre dos cargas del mismo `external_id` gana la que llega última | Un reintento viejo pisa lo nuevo | T1-20 |
| `documents:read` lista, lee y descarga también lo restringido ([knowledge.py](kronrag/api/knowledge.py)) | Los permisos por persona solo valen al buscar | T4-11 |
| El original se descarga siempre en su última versión | La cita de una versión anterior no se puede comprobar en su archivo | T3-13 |
| Una sola cola por orden de llegada ([jobs.py](kronrag/ingestion/jobs.py)) | La carga grande de un cliente retrasa a los demás | T5-11 |
| Crear y borrar bases exige `admin`; listar bases y claves no pagina | Una aplicación con muchos clientes necesita la clave más poderosa | T6-16 |
| `score` solo ordena | Nadie sabe si lo encontrado basta para responder | T6-15 |
| La evaluación cuenta documentos, no pasajes | No distingue un fragmento bueno de uno malo del mismo documento | T2-13 |
| Los PDF se leen como texto corrido, sin tablas ni imágenes | Un escaneado se rechaza | T3-07, T3-15 |
| BM25 crece con las palabras comunes: 396 ms de p95 con 20 000 fragmentos | Supera el límite de la [ADR-06](docs/decisiones.md#adr-06) | T5-10 |
| Reindexar y cambiar un título recalculan todos los embeddings, de uno en uno | Coste y horas repetidas | T5-13 |
| Borrar una base mete todos sus archivos en un solo trabajo | Una base enorme se borra en una transacción enorme | T5-12 |
| No hay forma de cambiar la clave maestra | Si se filtra, no hay salida | T6-19 |

## Qué hacen los demás

Documentación oficial, consultada el 27-12-2026. Describe lo que cada producto **dice** hacer; no se ha ejecutado ninguno ni comparado su calidad con la de KronRAG.

| Capacidad | Cómo lo resuelven | Qué hace KronRAG |
|---|---|---|
| **Ingesta** | LlamaIndex compara la huella de cada documento y [reprocesa solo lo que cambió](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/). Elasticsearch [rechaza una versión externa más vieja](https://www.elastic.co/docs/api/doc/elasticsearch/operation/operation-index) | La huella ya está. **Adoptar** la versión de origen: T1-20 |
| **OCR y extracción** | En Bedrock, el [lector básico solo saca texto](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-advanced-parsing.html), y para tablas y figuras recomiendan otro de pago. [Docling Serve](https://github.com/docling-project/docling-serve) lo hace en tu servidor; su imagen para CPU ocupa 4,4 GB | **Adoptar**, eligiendo con medidas: T3-14, T3-07, T3-15 |
| **Chunking** | Tamaño fijo por defecto: [300 tokens en Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-chunking.html), [800 en OpenAI](https://developers.openai.com/api/docs/guides/retrieval). Bedrock y [Haystack](https://docs.haystack.deepset.ai/docs/automergingretriever) buscan en trozos pequeños y entregan el grande | Ya corta por estructura. Padre e hijo **espera** a tener con qué medirlo: T2-06 |
| **Embeddings** | Propios de la nube o del cliente. LlamaIndex [guarda cada resultado](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/) y no lo repite | Uno incluido y cualquiera compatible con OpenAI. **Adoptar** no repetirlos: T5-13 |
| **Búsqueda híbrida** | Vectores y BM25 unidos con RRF en [Databricks](https://docs.databricks.com/aws/en/ai-search/ai-search) y [Elasticsearch](https://www.elastic.co/docs/reference/elasticsearch/rest-apis/retrievers/rrf-retriever) | Lo mismo. Falta que BM25 aguante: T5-10 |
| **Reranking** | Un modelo que reordena los primeros en [Azure](https://learn.microsoft.com/en-us/azure/search/semantic-search-overview), [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank.html) y [Databricks](https://docs.databricks.com/aws/en/ai-search/ai-search). El de Azure da una nota absoluta, de 0 a 4 | Ya existe, opcional. **Usar** su nota para saber si hay evidencia: T6-15 |
| **Citas y evidencia** | Google puntúa de 0 a 1 [cuánto apoyan las fuentes](https://docs.cloud.google.com/generative-ai-app-builder/docs/check-grounding) una respuesta ya escrita; [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails-contextual-grounding-check.html) la puede bloquear | Cita posiciones exactas de una versión. **Primero** la evidencia antes de responder (T6-15); comprobar la respuesta, después (T2-14) |
| **Evaluación** | [Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/evaluation-kb.html) y [Haystack](https://docs.haystack.deepset.ai/docs/evaluation) separan recuperar de responder | Igual, con intervalos y regresión en CI. Falta medir por pasaje: T2-13 |
| **Conectores** | [Onyx](https://github.com/onyx-dot-app/onyx) trae también los permisos de origen. Bedrock [dejó de crear conectores nuevos](https://docs.aws.amazon.com/bedrock/latest/userguide/data-source-connectors.html) de Confluence, SharePoint, Salesforce y web en las bases que administra el cliente | **Esperar:** cada uno es mantenimiento para siempre, y los tres proyectos ya tienen sus datos. Basta una API de carga fiable |
| **Seguridad** | Azure ofrece [cinco formas de filtrar por documento](https://learn.microsoft.com/en-us/azure/search/search-document-level-access-overview). Bedrock avisa de que [su filtro no sustituye a la autorización](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-acl.html). [OWASP](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/) pide permisos en el propio almacén | Filtra dentro de la consulta, y con KronIAM comprueba a la persona. Falta fuera de la búsqueda: T4-11 |
| **Multitenancy** | Azure propone [un índice o un servicio por cliente](https://learn.microsoft.com/en-us/azure/search/search-modeling-multitenant-saas-applications), o compartir. [Milvus](https://milvus.io/docs/multi_tenancy.md) gana escala a cambio de aislamiento. [Qdrant](https://qdrant.tech/documentation/manage-data/multitenancy/) desaconseja una colección por cliente, porque cada una cuesta | **Una base por cliente**: aquí es una fila, no una colección. Se mide con 1000: T5-07 |
| **Escalabilidad** | Databricks declara [320 millones de vectores por punto de acceso](https://docs.databricks.com/aws/en/ai-search/ai-search) | No es el objetivo. **Adoptar** publicar el límite: T5-07 |
| **Observabilidad** | Databricks puede [guardar las consultas](https://docs.databricks.com/aws/en/ai-search/ai-search) para analizar la calidad, en beta | Métricas y trazas **sin** contenido, a propósito. Se mantiene |
| **Integración** | [Azure](https://learn.microsoft.com/en-us/azure/search/agentic-retrieval-how-to-retrieve), [Databricks](https://learn.microsoft.com/en-us/azure/databricks/agents/mcp-tools/ai-search) y [Weaviate](https://docs.weaviate.io/weaviate/configuration/mcp-server) ofrecen MCP. [RAGFlow](https://github.com/infiniflow/ragflow), autohospedado, recomienda partir de 4 núcleos y 16 GB | **Adoptar** MCP de solo lectura (T4-08). La ventaja a conservar: una imagen, un PostgreSQL y una guía para agentes |

**Dónde puede ganar KronRAG:** un RAG completo que cabe en un portátil, sin enviar nada fuera, con permisos dentro de la consulta, citas que se pueden comprobar y una guía que un agente sigue solo. No va a ganar en número de conectores ni en miles de millones de vectores, y no lo intenta. [Kernel Memory](https://github.com/microsoft/kernel-memory), de Microsoft, también era un servicio RAG en Docker y hoy está archivado: el alcance se mantiene pequeño para poder sostenerlo.

## Arquitectura objetivo

La actual sirve: un paquete Python, una imagen con tres papeles y PostgreSQL como única fuente de verdad ([arquitectura](docs/arquitectura.md)). La 1.0.0 la completa; no la reescribe.

```mermaid
flowchart LR
  app["Aplicación"] -->|"API REST"| api
  agente["Agente"] -->|"MCP, solo lectura"| api
  cli["init · apply · load"] -->|"API REST"| api
  iam["KronIAM, opcional"] -.->|"token de la persona"| api
  subgraph img["Imagen de KronRAG"]
    api["api"]
    worker["worker"]
  end
  api --> pg[("PostgreSQL + pgvector")]
  worker --> pg
  worker --> files[("Originales: disco o S3")]
  worker -.->|"opcional"| ocr["Extractor con OCR"]
  worker -.->|"webhooks firmados"| app
  api -.-> llm["Modelos: incluido, KronLLM o compatible con OpenAI"]
```

| Requisito | Decisión para la 1.0.0 | Tareas |
|---|---|---|
| **Integración** | La API REST es el contrato. MCP y la línea de órdenes son dos formas de usarla, con las mismas claves y sin lógica propia. Todo lo que necesita un agente sale de la imagen | T4-08, T6-10, T6-11 |
| **MCP** | Dos herramientas, buscar y leer, en el puerto de la API. La [especificación vigente](https://modelcontextprotocol.io/specification/2026-07-28) no guarda estado entre peticiones, así que cabe en los procesos que ya hay. Convertir la API entera en herramientas es trabajo de KronMCP | T4-08 |
| **Asíncrono e idempotencia** | La cola sigue en PostgreSQL. Se repite sin miedo porque el identificador es **tuyo**: `external_id` en documentos y en bases, y `source_version` para el orden. No se añade la cabecera `Idempotency-Key`: es [un borrador del IETF](https://datatracker.ietf.org/doc/draft-ietf-httpapi-idempotency-key-header/) y aquí no aportaría nada | T1-20, T6-16 |
| **Webhooks** | Se encolan en la misma transacción que el cambio y se firman con [Standard Webhooks](https://github.com/standard-webhooks/standard-webhooks). Llevan identificadores, nunca contenido. Salen por `core/net.py`, como todo | T4-07 |
| **Aislamiento** | **Un cliente es una base**, y su clave solo ve esa base. Si un contrato exige separación física, otra instalación | T6-16, T5-11, T4-09, T4-12 |
| **Permisos** | Lista de quién puede ver cada documento, igual al buscar, listar, leer y descargar. Denegaciones y herencia se quedan en la aplicación, que ya las resuelve | T1-21, T1-22, T4-11 |
| **Versiones y citas** | Una cita es versión y posición, y seguirá siendo comprobable mientras la versión exista: en texto y en su archivo | T3-13 |
| **Modelos** | Un protocolo, el de OpenAI, más `/rerank`. KronLLM entra por ahí, sin código propio. Ningún servidor se declara compatible sin haberlo probado | T8-05 |
| **Motores vectoriales** | pgvector es el único de la 1.0.0. El puerto es interno y **no se promete** hasta que lo cumpla un segundo motor ([ADR-04](docs/decisiones.md#adr-04)) | T5-01, después |
| **Extracción** | El OCR es opcional: quien no lo use no paga su peso | T3-14, T3-07 |
| **Datos y recuperación** | Migrar al arrancar, volver atrás restaurando, y probar también la interrupción a medias | T6-21, T6-19, T5-14 |
| **Contrato** | Dentro de la 1.x nada se quita. Lo que se retire avisa antes con la cabecera `Deprecation` ([RFC 9745](https://www.rfc-editor.org/rfc/rfc9745.html)) | T6-01 |
| **KronRegistry** | Cada publicación deja un archivo con versión, huella de la imagen y contrato, para que la ficha se compruebe en vez de escribirse a mano | T6-20 |

Cada decisión pasa a [decisiones.md](docs/decisiones.md) con la tarea que la aplica.

**Descartado para la 1.0.0:**

| Qué | Por qué |
|---|---|
| Otra base de datos, un bus de mensajes o microservicios | PostgreSQL ya hace de cola, índice y catálogo. No hay medida que lo pida |
| Seguridad por filas de PostgreSQL | El permiso ya va en cada consulta, y [el dueño de la tabla se la salta](https://www.postgresql.org/docs/18/ddl-rowsecurity.html) si no se fuerza. Se reabre si T4-12 o T6-06 encuentran un cruce |
| `pg_textsearch` como requisito | Exige [precargar una biblioteca](https://github.com/timescale/pg_textsearch), que un PostgreSQL gestionado puede no permitir. Podría ser opcional: T5-10 |
| Agentes, flujos, chat con memoria y grafos dentro de KronRAG | Los tres proyectos ya tienen su conversación y sus reglas. KronRAG les da evidencia |
| Conectores | Ver la tabla anterior |

## Requisitos obligatorios de la 1.0.0

Se publica cuando **los catorce** tienen su evidencia enlazada. Los números son una propuesta ([P-04](#decisiones-del-propietario)); el equipo de referencia es de 4 núcleos y 16 GB, sin tarjeta gráfica.

| # | Requisito | Se cumple si | Tareas |
|---|---|---|---|
| R1 | Se instala solo con la imagen | La guía, seguida al pie de la letra, funciona en Windows, Linux y macOS con la imagen descargada | T6-08 |
| R2 | Un agente lo integra sin ayuda | 8 de cada 10 intentos terminan con las preguntas de control acertadas, sin abrir el código de KronRAG. Se publica el tiempo | T6-11 |
| R3 | Sincronizar no estropea nada | 1000 cargas, repeticiones y borrados desordenados acaban en el mismo estado que en orden | T1-20, T1-21 |
| R4 | Nadie ve lo que no debe | Cero fugas entre bases y entre personas en todas las rutas de la API y en MCP | T4-11, T4-12 |
| R5 | Un cliente no frena a otro | Con 1000 documentos en cola en una base, uno suelto en otra empieza en cuanto un worker queda libre | T5-11 |
| R6 | Encuentra lo que hay | Recall@10 de 0,85 o más en cada uno de los tres conjuntos de aceptación, con el modelo incluido | T6-18, T2-13 |
| R7 | Dice cuándo no sabe | Detecta 8 de cada 10 preguntas sin respuesta y no descarta más de 1 de cada 20 que sí la tienen, en preguntas no usadas para ajustarlo | T6-15 |
| R8 | Lee documentos reales | Error de caracteres del 5 % o menos en escaneados nítidos en español; las tablas conservan fila y columna | T3-07, T3-15 |
| R9 | Toda cita se comprueba | De cada cita se obtienen el texto exacto y el archivo de esa versión, aunque haya otra más nueva | T3-13 |
| R10 | Límites publicados | 100 000 fragmentos en una base, y 1000 bases, con 10 consultas a la vez: p95 de `/search` de 500 ms o menos. También lo medido con un millón, salga lo que salga | T5-07, T5-10 |
| R11 | Se recupera | Migra desde toda versión publicada; una migración cortada a medias se recupera; copia, restauración y cambio de clave maestra, ensayados | T6-21, T6-19 |
| R12 | Seguridad revisada | Cada amenaza con su prueba; nada crítico ni alto abierto; avisos privados activos | T6-06, P-03 |
| R13 | Contrato congelado | Política escrita, y la CI falla si se rompe | T6-01 |
| R14 | Sirve a los tres proyectos | Pasa las [tres pruebas de aceptación](#krondocs-kronflow-y-kronlearn), desde fuera y sin tocarlos | T6-22 |

### Gates

Valen para **todos** los ciclos. Un fallo se arregla o se escribe como límite; no se omite.

| Gate | Exige |
|---|---|
| G1 Código | Formato, análisis estático y tipos sin errores; dirección de dependencias comprobada |
| G2 Pruebas | Unidad, integración y contrato en verde contra PostgreSQL real. Cada criterio, con su prueba |
| G3 Seguridad | Toda ruta clasificada; pruebas de cruce entre organizaciones y de fuga de secretos; amenazas nuevas con prueba |
| G4 Contrato | OpenAPI sin cambios incompatibles no declarados |
| G5 Imagen | `amd64` y `arm64` construidas y probadas; SBOM; ninguna vulnerabilidad crítica sin excepción fechada |
| G6 Datos | Migra desde la versión anterior; copia y restauración probadas; `kronrag verify` limpio |
| G7 Calidad | Las métricas de regresión no bajan del umbral. Una estrategia nueva publica su comparación |
| G8 Interfaz | Teclado, contraste y axe en claro y oscuro, móvil y escritorio |
| G9 Documentación | Enlaces válidos; guías ejecutadas contra la imagen; `CHANGELOG` al día |

## KronDocs, KronFlow y KronLearn

Se ha leído su código, el 26 y el 27-12-2026, para saber qué pedirían. **No se cambian ni se empieza su integración antes de la 1.0.0.** T6-22 reproduce cada caso con datos inventados, usando KronRAG como lo haría la aplicación.

| | KronDocs | KronFlow | KronLearn |
|---|---|---|---|
| **Uso** | Inteligencia documental de empresa | Conocimiento y automatización comercial | Recuperar contenido de cursos |
| **Qué tiene hoy** | Un RAG completo: pgvector, texto completo, RRF, citas, OCR con Tesseract y tablas de PDF, con **el mismo modelo** que trae KronRAG | Lee todos los fragmentos del cliente y cuenta palabras en común (`retrieve_context_sources`) | Nada: el acompañante responde sin leer el curso (`continue_chat`) |
| **Qué exige** | OCR y tablas; permisos por dueño y asignación, que cambian al momento; elegir documentos; citas | Una base por cliente; solo documentos activos y los de cada agente; una nota de 0 a 1 para derivar a una persona por debajo de 0,35; el modelo externo, solo con permiso del cliente | Lecciones en Markdown que se republican; citar la lección; no mezclar versiones del curso; nada del estudiante |
| **Se resuelve con** | T3-07, T3-15, T4-11, T1-22, T6-17, T3-13 | T6-16, T6-15, T6-17, T5-11, T4-07 | T1-20, T1-21, T6-15 |
| **Prueba de aceptación** | 200 documentos, un tercio escaneados o con tablas, y 10 personas. Se retira un permiso y la búsqueda siguiente ya no lo ve | 50 clientes con documentos casi iguales. Cero cruces; lo que no está se señala; cargar uno no frena al resto | Un curso de 30 lecciones, republicado. Cita la versión vigente; una respuesta de examen no cargada no aparece |
| **No se prueba aquí** | Que mejore lo que ya tiene: eso lo dirá su piloto | Su política de modelos externos: sigue mandando KronFlow | Que ayude a aprender |

## Ciclos

### 0.3.0: comprobar lo publicado

Se publicó el 27-12-2026, para `amd64` y `arm64`. [Comprobada](docs/operacion.md#comprobado-con-la-imagen-publicada) en Linux `amd64` y, con salvedades, en Windows. Faltan macOS, con [guide.yml](.github/workflows/guide.yml), y repetir Windows descargándola.

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T6-08 | Comprobar la 0.3.0 como la recibe la gente: la [guía para agentes](docs/agente.md) desde un proyecto vacío y con la imagen descargada | P0 | — | 2 | Funciona en Windows, Linux y macOS, y la 0.2.0 se actualiza sin perder datos | Registro de las tres ejecuciones, con la huella de la imagen |

### 0.4.0: cargar sin sorpresas

Primero lo que hoy puede enseñar o perder datos.

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T1-21 | Volver a cargar no abre permisos. Lo que no se envía se conserva; para quitarlo hay que decirlo | P0 | T6-08 | 2 | Recargar sin `allowed_principals` ni `attributes` no los cambia, en las tres formas de carga | Prueba por cada forma. Es incompatible: `!` y nota en el registro de cambios |
| T1-20 | Cargas en orden. `source_version` opcional, un número de la aplicación | P0 | T1-21 | 5 | Una versión menor o igual con otro contenido da `409` y un `code` propio; repetir la misma no hace nada; un borrado con versión gana a una carga más vieja que llegue después | R3: 1000 operaciones barajadas con semilla fija y con workers en paralelo |
| T6-17 | Filtrar por tus identificadores: `external_ids` en `/search`, `/context` y `/answers` | P0 | T6-08 | 2 | Da lo mismo que `document_ids`; uno ajeno o inexistente no se distingue | Pruebas de búsqueda y de permisos |
| T6-16 | Una base por cliente. Un alcance crea y borra bases sin ser `admin`; la base lleva un `external_id` único; bases y claves, paginadas | P0 | T6-08 | 5 | Repetir la creación devuelve la misma base; la clave solo toca las bases que creó; listar 1000 no hace una consulta por base | Pruebas de alcance y número de consultas |
| T1-22 | Permisos y atributos en bloque, por `external_id` | P0 | T1-21 | 3 | 1000 documentos en una petición, todo o nada, con efecto en la búsqueda siguiente y sin reindexar | Prueba de atomicidad y de auditoría |
| T3-13 | El archivo de una versión: `version_id` al descargar | P0 | T6-08 | 2 | Desde una cita guardada se baja el original de entonces; si venció por plazo, se dice | R9, con tres versiones y una caducada |

### 0.5.0: medir antes de mejorar

Sin esto no se puede defender ninguna mejora de los ciclos siguientes.

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T6-18 | Tres conjuntos de aceptación: documentos de empresa, atención comercial y cursos. Inventados o con licencia libre | P0 | P-04 | 8 | Cada uno, 100 preguntas o más, una quinta parte sin respuesta, con el pasaje correcto anotado y partido en ajuste y prueba | Archivos en `tests/`, con procedencia y licencia; resultado de partida publicado |
| T2-13 | Medir por pasaje, además de por documento | P0 | T6-18 | 3 | Recall y nDCG de pasaje en consola, API y `kronrag evaluate`; lo ya medido no cambia | Casos calculados a mano |
| T6-15 | Saber cuándo falta evidencia. `/search` y `/context` dicen `sufficient`, `insufficient` o `unknown` | P0 | T6-18, T2-13 | 8 | R7. Si el modelo incluido no llega, contesta `unknown` y se documenta qué reordenador hace falta | Curva de aciertos y errores con las preguntas de prueba, en [evaluación](docs/evaluacion.md) |
| T8-05 | Modelos y servidores reales: embeddings, respuestas y reordenado | P0 | T6-18 | 5 | Probados Ollama y vLLM o Text Embeddings Inference, con tabla de versión y resultado. OpenAI y Azure, si hay P-05. KronLLM, cuando publique una versión | Guion repetible en `deploy/`; lo no probado se dice |

### 0.6.0: documentos reales

KronDocs ya lee escaneados y tablas: sin este ciclo, cambiar a KronRAG sería perder.

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T3-14 | Elegir el extractor midiendo: Tesseract en la imagen frente a Docling como servicio | P0 | T6-18 | 5 | 40 páginas (escaneadas, a columnas, con tablas): errores, segundos, memoria, tamaño y licencia. Gana el más ligero que cumpla R8 | Tabla publicada y decisión en [decisiones.md](docs/decisiones.md) |
| T3-07 | OCR y diseño de página, también en PNG, JPEG y TIFF. Opcional | P0 | T3-14 | 8 | R8. La versión dice qué extractor y qué páginas pasaron por OCR; la cita conserva la página; con el extractor caído se reintenta y no se publica a medias | Pruebas con archivos hostiles, límites de páginas y tiempo |
| T3-15 | Tablas de PDF: filas y columnas, con la cabecera en cada fragmento | P0 | T3-14 | 5 | Las preguntas de tabla mejoran frente a la 0.5.0 y ninguna otra empeora con claridad | Comparación por pasaje con su intervalo |
| T5-13 | No calcular dos veces el mismo embedding | P1 | T6-08 | 5 | Reindexar cambiando solo la búsqueda no llama al modelo; aislado por organización; se borra con el documento | Llamadas contadas y prueba de borrado |

### 0.7.0: muchos clientes a la vez

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T4-11 | Los mismos permisos al listar, leer y descargar que al buscar | P0 | T1-21 | 5 | En una base que exige identidad, nadie lista ni baja lo que no encontraría. Una clave de servicio puede verlo todo solo si se le concede | Matriz de persona, documento y ruta |
| T4-12 | Cruce entre clientes en **todas** las rutas, generado desde OpenAPI | P0 | T4-11, T6-16 | 3 | Una ruta nueva sin su caso hace fallar la CI | R4 |
| T5-11 | Cola justa entre bases, y cancelar trabajos | P0 | T6-16 | 5 | R5. Se cancela lo que está en cola; hay métrica de espera, sin una etiqueta por cliente | Prueba con 1000 trabajos y dos workers |
| T6-19 | Cambiar la clave maestra | P0 | T6-08 | 3 | Una orden vuelve a cifrar todo; si se corta, se repite; la clave vieja deja de servir | Prueba con corte a mitad |
| T4-09 | Cuotas y ritmo, por clave y por base: consultas, documentos y espacio | P1 | T6-16 | 5 | `429` con `Retry-After`; sin configurarlas no cambia nada | Prueba con varios procesos de API |
| T5-12 | Borrar una base grande por partes | P1 | T6-08 | 3 | 100 000 fragmentos sin bloquear al resto; deja de verse al momento; un corte se reanuda | Prueba de corte y `kronrag verify` limpio |
| T4-10 | Consultar la auditoría: filtros, páginas y exportación | P1 | T6-08 | 3 | Por fecha, actor, acción y objeto; sin contenido | Prueba de contrato y de fuga |

### 0.8.0: integrar en segundos

Lo medido hoy, en un portátil y con las imágenes ya descargadas: entre 25 y 35 segundos en dejar la instancia, la base y la clave. **Hasta T6-11, «en segundos» es una meta.**

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T6-10 | Configuración declarativa. `kronrag apply` lee conexiones, bases, búsqueda y claves de un archivo. Sustituye a `preparar.py` | P0 | T6-16 | 5 | Repetirlo no duplica; enseña qué cambiaría antes de hacerlo; no borra sin pedirlo; los secretos van aparte | Dos aplicaciones seguidas, la segunda sin cambios |
| T4-08 | Servidor MCP: buscar y leer, con los permisos de la clave | P0 | T4-11 | 5 | Un agente lo usa sin escribir código. No hay herramienta que escriba. Lo encontrado va marcado como no fiable. Si la base exige identidad, exige el token | Cliente oficial de MCP en la CI, y R4 |
| T4-07 | Webhooks: documento listo o fallido, y reindexación terminada | P0 | T1-20 | 5 | Firmados; se reintentan con espera; el mismo `webhook-id` en cada intento; un `410` los apaga; no llegan a redes internas sin permiso | Receptor que falla, tarda y repite; firma comprobada con una biblioteca ajena |
| T4-13 | Versiones de KronIAM probadas | P0 | T6-08 | 2 | La CI pasa con la 1.0.1 y con la última publicada | Trabajo de CI |
| T6-02 | Ejemplos mínimos: FastAPI, Django, Express y Next.js | P0 | T4-07 | 3 | Cargan, buscan y verifican un webhook, sin dependencias de más | Se ejecutan en la CI |
| T6-20 | Ficha comprobable para KronRegistry | P1 | T6-08 | 2 | Cada publicación deja un JSON con versión, huellas, contrato y capacidades enlazadas a su prueba. Cambiar el registro es de su repositorio | Validado contra el esquema del registro |
| T6-11 | Medir la integración con agentes: tres agentes y cuatro proyectos de ejemplo | P0 | T6-10, T4-08, T6-02 | 5 | R2. Se publica también lo que falla | Transcripciones, tiempos y preguntas de control |

### 0.9.0: escala y recuperación

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T5-14 | PostgreSQL con pgvector 1.0, [publicada el 8-12-2026](https://github.com/pgvector/pgvector/blob/master/CHANGELOG.md). La CI ya prueba las dos, pero `compose.yaml` trae la 0.8.7. Va antes que T5-07, para medir una sola vez | P1 | T6-08 | 3 | Se actualiza una instalación con datos; la 0.8.7 sigue probada mientras se admita | Ensayo de actualización y recall frente a la exacta |
| T5-07 | Carga y límites publicados: 20 000, 100 000 y un millón de fragmentos; 1000 bases; 1, 10 y 50 consultas a la vez | P0 | T5-11 | 8 | Método, equipo, p50, p95, memoria, tiempo de carga y recall frente a la exacta | Guion repetible y tabla en [operación](docs/operacion.md#rendimiento-medido) |
| T5-10 | BM25 que aguante las palabras comunes | P0 | T5-07 | 8 | p95 de 200 ms o menos con 100 000 fragmentos, sin perder calidad ni ver documentos ajenos. `pg_textsearch`, como mucho, opcional | R10, y la regresión de códigos intacta |
| T6-21 | Actualizar y volver atrás desde cada versión publicada | P0 | T6-08 | 3 | R11. Con datos, con una migración cortada y con el disco lleno | Ensayo en la CI con las imágenes publicadas |

### 1.0.0: congelar y aceptar

Se publica antes una `1.0.0-rc.1`, con autorización del propietario. Desde ella solo entran correcciones; si una cambia el contrato, hay otra candidata.

| ID | Objetivo y alcance | P | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|---|
| T6-01 | Contrato 1.0: API, `code`, alcances, webhooks, MCP, variables, órdenes y copias | P0 | T1-20, T4-07, T4-08, T6-10, T6-15, T4-11 | 3 | R13. Qué no cambia, cuánto se mantiene cada versión y con cuánto aviso se retira algo | La CI compara con la última publicada |
| T6-06 | Revisión de seguridad, mejor si la hace otra persona | P0 | P-03, T4-12, T4-08, T4-07, T3-07 | 5 | R12. Si no hubo revisor externo, se dice | Informe con cada amenaza y su prueba |
| T1-19 | Teclado y lector de pantalla | P1 | T5-11 | 2 | Una persona completa el recorrido de la consola | Notas de la sesión |
| T6-22 | Aceptación de los tres proyectos, desde fuera | P0 | T6-15, T6-17, T1-22, T3-13, T3-07, T3-15, T4-12, T5-11, T4-07, T5-10, T8-05 | 8 | R14 y R6, con la imagen candidata y solo con la API | Tres guiones y sus resultados, fallos incluidos |
| T6-07 | Publicar la 1.0.0 | P0 | T6-01, T6-06, T6-22, T6-11, T6-21, T6-19, T4-13, P-01 | 3 | Los catorce requisitos, con su enlace. Imagen firmada, SBOM y notas. Una candidata no mueve `latest` | R1 repetido con la imagen descargada |

## Después de la 1.0.0

Todo es **P2** y se elige por demanda. Una estrategia nueva nace apagada y se compara con los conjuntos de T6-18: si no mejora, no se incluye. Los gates valen igual.

### Pilotos

**Cambiar esos repositorios requiere autorización del propietario.** Van de menos a más riesgo.

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T6-03 | KronFlow: sustituir por dentro `retrieve_context_sources`, sin cambiar lo que devuelve. Usa `/context` y embeddings locales | T6-07 | 8 | Sus pruebas pasan y encuentra más que hoy | Las mismas preguntas en los dos |
| T6-05 | KronLearn: cargar las lecciones publicadas, nunca las claves de respuesta ni datos del estudiante. Responde su `LLMGateway`, que respeta el consentimiento | T6-07 | 5 | El acompañante cita la lección; sin KronRAG, responde como hoy | Recorrido con KronRAG apagado |
| T6-04 | KronDocs: quién ve qué lo decide su WorkspaceControl, que actualiza `allowed_principals` | T6-03 | 8 | Permisos por persona de punta a punta. **Si no gana, no se hace** | Las mismas preguntas en los dos |

### Integración y perfiles

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T6-13 | Perfiles por uso: atención, normas, documentación técnica y cursos | T6-10, T6-18 | 5 | Cada uno mejora al de fábrica en sus preguntas; si no, no se incluye | Comparación publicada |
| T6-14 | En inglés: guía, README y mensajes. `code` no cambia | T6-07 | 5 | Un agente integra solo con la guía en inglés; calidad medida con documentos en inglés | Repetir T6-11 y un conjunto en inglés |
| T6-23 | Más ejemplos: Spring, .NET, Go, LangChain y LlamaIndex | T6-02 | 5 | Mínimos y ejecutados en la CI | Trabajo de CI |

### Equipos y gobierno

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T4-01 | Roles y permisos en la consola, por organización, proyecto, base y fuente | T4-11 | 8 | Una sola decisión, que deniega por defecto. Hoy toda cuenta de la consola administra todo | Matriz de roles y rutas |
| T4-03 | OpenID Connect en la consola | T4-01 | 5 | KronIAM y otro proveedor; `sub` como clave | Prueba con los dos |
| T4-02 | Organizaciones, proyectos y colecciones desde la consola | T4-01 | 5 | Se crean, cambian y borran sin tocar la base de datos | Pruebas de consola y de cruce |
| T4-06 | Exportar e importar una base entre instancias, con o sin vectores | T6-01 | 5 | La importada responde lo mismo | Comparación de resultados |

### Fuentes

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T3-01 | Fuente con sincronización programada, incremental y con historial | T1-20 | 8 | Una baja en origen es una baja aquí | Origen que cambia, falla y vuelve |
| T3-02 | Contrato de conector y guía | T3-01 | 5 | Uno de ejemplo en otro paquete, sin tocar el núcleo. Un agente escribe otro solo con la guía | Los dos pasan el mismo conjunto |
| T3-06 | API REST y bases de datos, de solo lectura y con plantilla sin código | T3-01 | 8 | Una consulta que escribe se rechaza | Prueba con PostgreSQL |
| T3-03 | Sitios web y sitemaps | T3-01 | 5 | Respeta `robots.txt`, dominio y profundidad | Sitio local con trampas |
| T3-05 | GitHub, por rama y ruta | T3-01 | 5 | Cita con enlace a la línea | Repositorio de prueba |
| T3-04 | S3 y Azure Blob | T3-01 | 5 | No descarga lo que no cambió, por su etiqueta | Descargas contadas |

### Documentos difíciles

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T3-08 | Imágenes y gráficos como texto | T3-07 | 5 | La descripción va marcada como generada y no se cita como literal | Preguntas sobre gráficos |
| T3-09 | Idioma, entidades y clasificación | T3-07 | 5 | Metadatos filtrables, con procedencia | Precisión publicada |
| T3-12 | Nombres y direcciones antes de indexar, con las reglas de los demás [datos sensibles](docs/seguridad.md#datos-sensibles) | T3-07 | 5 | Servicio opcional; precisión y cobertura publicadas en español | Frases anotadas |
| T3-11 | Contenido malicioso: ClamAV opcional, texto oculto y señales de inyección | T3-07 | 5 | Falsos positivos publicados | Archivos hostiles y limpios |

### Recuperación

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T2-06 | Padre e hijo, y jerárquica: buscar en pequeño y entregar la sección | T2-13 | 5 | Mejora por pasaje; la cita sigue siendo literal | Comparación con su intervalo |
| T2-07 | Reescritura, multi-query y HyDE | T2-13 | 5 | Mejora, con el coste por consulta a la vista | Igual |
| T2-08 | Compresión de contexto | T2-13 | 3 | Solo elimina; nunca reescribe una cita | Igual, y prueba de literalidad |
| T2-10 | Chunking semántico, por tokens y para código | T2-13 | 5 | Cada uno, comparado con `structure` | Igual |
| T2-14 | Comprobar que la respuesta se apoya en sus fuentes, frase a frase | T6-15 | 5 | Error publicado, y tiempo añadido visible | Respuestas anotadas por una persona |
| T9-05 | Recuperación adaptativa | T2-06, T2-07 | 8 | Elige estrategia por consulta; la elección se explica y se mide | Comparación con la mejor fija |
| T5-08 | Caché de embeddings de consulta | T5-07 | 2 | Aislada por organización | Ahorro medido |

### Conectores empresariales

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T7-03 | Mapa de identidades, del origen al principal de KronRAG | T3-02 | 5 | Una identidad sin mapa no ve nada | Matriz de identidades |
| T7-01 | Google Drive, con sus permisos | T7-03 | 8 | Un cambio de permiso llega en un plazo declarado | Cuenta de prueba |
| T7-02 | SharePoint y OneDrive, con grupos de Entra ID | T7-03 | 8 | Igual | Cuenta de prueba |

### Motores y modelos

Se abre cuando alguien supere el límite que publique T5-07. Si el tercer adaptador copia código de otro, se corrige antes el contrato.

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T5-01 | Qdrant, el segundo motor. El puerto deja de recibir una sesión de base de datos | T5-07 | 8 | Los dos pasan el mismo conjunto de contrato; permisos dentro del motor; consistencia tras un corte | Conjunto de contrato y prueba de corte |
| T8-04 | Migrar entre motores | T5-01 | 5 | Sin volver a pagar embeddings | Llamadas contadas |
| T5-02 | OpenSearch, léxica y vectorial | T5-01 | 8 | Pasa el conjunto de contrato | Conjunto de contrato |
| T8-01 | Elasticsearch, Weaviate, Milvus, Chroma y Pinecone, uno por cambio | T5-01 | 8 | Igual, cada uno | Conjunto de contrato |
| T8-02 | Azure AI Search | T5-01 | 5 | Igual | Conjunto de contrato |
| T8-03 | Cohere, Google y Hugging Face nativos | T8-05 | 5 | Los tipos de entrada propios de cada uno | Llamadas reales |

### Grafos e imágenes

| ID | Objetivo y alcance | Depende | Pts | Se acepta cuando | Prueba y evidencia |
|---|---|---|---|---|---|
| T9-01 | Entidades y relaciones con procedencia | T3-09 | 8 | Cada arista cita su fragmento; coste estimado antes de lanzar | Muestra revisada a mano |
| T9-02 | Recuperación con grafo | T9-01 | 8 | Mejora en preguntas de varios pasos; se publica dónde empeora | Comparación con su intervalo |
| T9-03 | Resúmenes de comunidades | T9-01 | 8 | Actualización incremental | Coste de cambiar un documento |
| T9-04 | Ver el grafo en la consola | T9-01 | 5 | Con alternativa en tabla | axe y teclado |
| T10-01 | Experimento: embeddings de imagen y texto | T3-08 | 8 | Se sabe si encuentra gráficos que el texto extraído pierde | Informe, aunque salga mal |
| T10-02 | Experimento: la página como imagen | T3-08 | 8 | Se sabe si compensa su almacenamiento | Informe, aunque salga mal |
