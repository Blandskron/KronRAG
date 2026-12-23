# Roadmap de KronRAG

**Estado:** E1 [publicada](https://hub.docker.com/r/blandskron/kronrag) como 0.1.0. De E2, hechas T2-01 a T2-04 y T2-11. **Siguiente:** las P0 de la [auditoría](#prioridades-tras-la-auditoría) y T1-15, medir con un modelo real. Sin fechas: no hay velocidad medida. El tamaño (S, M, L) es relativo, no un compromiso.

## Orden

Las P0 de la [auditoría](#prioridades-tras-la-auditoría) no esperan a su etapa: van antes que lo que queda de E2.

| Etapa | Al terminar se puede… | Versión | Clase |
|---|---|---|---|
| [E1](#e1-primer-recorrido) | Levantar KronRAG, cargar documentos y consultarlos por API con citas | 0.1 | Esencial |
| [E2](#e2-evaluación-y-recuperación) | Saber si un cambio mejora la recuperación, y mejorarla | 0.2 | Esencial |
| [E3](#e3-fuentes-y-documentos) | Mantener fuentes sincronizadas y leer documentos difíciles | 0.3 | Esencial |
| [E4](#e4-organizaciones-y-gobierno) | Dar servicio a varios equipos con permisos y políticas | 0.4 | Esencial |
| [E5](#e5-operación-y-escala) | Operarlo en producción, con réplicas y otro motor vectorial | 0.5 | Esencial |
| [E6](#e6-estabilización) | Depender de él: contrato congelado | **1.0** | Esencial |
| [E7](#e7-conectores-empresariales) | Indexar Drive y Microsoft 365 respetando sus permisos | 1.1 | Avanzada |
| [E8](#e8-más-motores-y-modelos) | Usar el motor o el modelo que ya se tiene | 1.2 | Avanzada |
| [E9](#e9-grafos-y-recuperación-adaptativa) | Responder preguntas de varios pasos y sobre todo el corpus | 1.3 | Avanzada |
| [E10](#e10-multimodal) | Buscar en imágenes y gráficos | 1.4 | Experimental |

```mermaid
flowchart LR
  E1 --> E2 --> E3 --> E4 --> E5 --> E6
  E6 --> E7
  E6 --> E8
  E6 --> E9
  E6 --> E10
```

Hasta la 1.0 el orden es fijo, salvo esas P0: E2 va primero porque sin medir no se puede juzgar nada de lo que sigue. Después se elige por demanda.

## Quality gates

Los cumple **toda** etapa antes de cerrarse. Un fallo se arregla o se escribe como límite; no se omite.

| Gate | Exige |
|---|---|
| G1 Código | Formato, análisis estático y tipos sin errores; dirección de dependencias comprobada |
| G2 Pruebas | Unidad, integración y contrato en verde contra PostgreSQL real. Cada criterio de aceptación, con su prueba |
| G3 Seguridad | Toda ruta clasificada; pruebas de cruce entre organizaciones y de fuga de secretos; amenazas de la etapa con prueba |
| G4 Contrato | OpenAPI sin cambios incompatibles no declarados |
| G5 Imagen | `amd64` y `arm64` construidas y probadas; SBOM; ninguna vulnerabilidad crítica sin excepción fechada |
| G6 Datos | Migra desde la versión anterior; copia y restauración probadas; `kronrag verify` limpio |
| G7 Calidad RAG | Las métricas del conjunto de regresión no bajan del umbral. Una estrategia nueva publica su comparación |
| G8 Interfaz | Teclado, contraste y axe en claro y oscuro, móvil y escritorio |
| G9 Documentación | Enlaces válidos; guías ejecutadas contra la imagen; `CHANGELOG` al día |

Las pruebas usan proveedores de modelos **simulados**. Una prueba con un modelo real se hace aparte y se dice. Publicar exige autorización del propietario.

## E1. Primer recorrido

**Objetivo observable:** una persona ajena levanta KronRAG, crea una base, carga documentos, configura embeddings y consulta por API.

| ID | Tarea | Criterios de aceptación | Estado |
|---|---|---|---|
| T1-01 | Modelo de datos con organización | Toda fila de cliente lleva `organization_id`; la prueba de cruce recorre las rutas | Hecho |
| T1-02 | Primer propietario, sesión y claves de API | Código de un uso; alcances, bases permitidas, caducidad y revocación | Hecho |
| T1-03 | Salida de red protegida | IP fijada, sin redes privadas salvo autorizadas, metadatos de nube siempre bloqueados | Hecho |
| T1-04 | Ingestión de archivos, texto y URL | PDF, DOCX, XLSX, PPTX, TXT, MD, HTML, CSV, JSON y XML; tamaño, tipo real y bombas de compresión | Hecho |
| T1-05 | Trabajos duraderos | Un worker que muere a mitad no pierde ni duplica; reintentos y fallidos visibles | Hecho |
| T1-06 | Chunking | `structure`, `recursive` y `fixed`; el texto es literal y con posición, página y sección | Hecho |
| T1-07 | Embeddings | Protocolo de OpenAI, por lotes, con prefijos; dimensión comprobada | Hecho |
| T1-08 | Índices y reindexación | Cambio atómico; lo cargado mientras tanto no se pierde | Hecho |
| T1-09 | Búsqueda semántica, léxica e híbrida | BM25 y RRF; filtros de metadatos y permisos dentro de la consulta | Hecho |
| T1-10 | Contexto y respuestas | Presupuesto de tokens; citas comprobadas; ausencia de evidencia; streaming | Hecho |
| T1-11 | Versiones, duplicados y borrado | La versión anterior responde hasta que la nueva está lista; borrar elimina todo | Hecho |
| T1-12 | Consola | De cero a la primera consulta sin salir de ella; claro y oscuro | Hecho |
| T1-13 | Métricas de recuperación | `kronrag evaluate` con Recall, Precision, MRR y nDCG, y umbral para CI | Hecho |
| T1-14 | Imagen y Compose | Sin privilegios, sistema de solo lectura; copia y restauración probadas | Hecho en `amd64` y `arm64` |
| T1-15 | Prueba con un modelo real | Un modelo de embeddings y uno de respuestas, medidos con un conjunto público | **Pendiente** |
| T1-16 | CI, `arm64`, SBOM y vulnerabilidades | La CI los comprueba en cada cambio | Hecho |
| T1-17 | Accesibilidad con axe | Toda pantalla, en claro y oscuro, sin desbordar a 375 px | Hecho |
| T1-18 | Rendimiento | Medición repetible, con equipo y método | Hecho con datos sintéticos |
| T1-19 | Teclado y lector de pantalla | Recorrido completo por una persona | **Pendiente** |

## E2. Evaluación y recuperación

**Objetivo observable:** se comparan dos configuraciones con el mismo conjunto y se activa la mejor con un dato, no con una impresión.

| ID | Tarea | Depende | Criterios de aceptación | Tamaño |
|---|---|---|---|---|
| T2-01 | Conjuntos de evaluación en la plataforma (**hecho**) | E1 | Versionados, importables y por base | M |
| T2-02 | Ejecuciones y comparación (**hecho**) | T2-01 | Dos índices o configuraciones lado a lado, con latencia y costo | L |
| T2-03 | Configuraciones de recuperación con versión (**hecho**) | T2-01 | Publicar y volver atrás; cada consulta dice cuál usó | M |
| T2-04 | Métricas de respuesta (**hecho**) | T2-02 | Fidelidad, relevancia, citas exactas y cobertura, con modelo juez y su sesgo declarado | L |
| T2-05 | Reranking | T2-02 | Protocolo `/rerank`; comparación publicada; si falla, se responde sin él y se avisa | M |
| T2-06 | Padre e hijo, y jerárquica | T2-02 | Busca en pequeño, entrega la sección | M |
| T2-07 | Reescritura, multi-query y HyDE | T2-02 | Apagadas; costo por consulta visible | M |
| T2-08 | Compresión de contexto | T2-04 | Solo elimina; nunca reescribe una cita | S |
| T2-09 | Embeddings en el proceso | T2-02 | Un modelo multilingüe pequeño, con hash fijado, sin servicio aparte ni cuenta | M |
| T2-10 | Chunking semántico, por tokens y para código | T2-02 | Cada uno, comparado con `structure` | M |
| T2-11 | Regresión en CI (**hecho**) | T2-02 | Una orden falla si baja del umbral | S |
| T2-12 | Conjunto de referencia con modelo real | T1-15 | 200 preguntas o más en español, con documentos sustituidos, restringidos, hostiles y preguntas sin respuesta; Recall@10 y nDCG@10 de cada modo, publicados | M |

## Prioridades tras la auditoría

Auditoría interna del 23-12-2026. Las P0 van antes que cualquier tarea sin empezar; las P1 y P2, antes que el resto de su etapa.

| Prioridad | Tarea | Qué falta hoy | Propuesta | Está hecho cuando |
|---|---|---|---|---|
| **P0** Seguridad | T4-04 | Los `principals` los afirma la aplicación: quien tenga la clave puede pedir como cualquiera | La API acepta, junto a la clave, el token de persona de KronIAM. Se valida firma, emisor, audiencia y caducidad, y `sub`, grupos y roles pasan a ser los principales. Una base puede exigirlo | Con esa exigencia, una petición sin token válido responde 401 y `principals` en el cuerpo, 422. Probado contra un KronIAM real |
| **P0** Seguridad | T3-10 | El texto se indexa y se envía al modelo tal como llega | Un paso entre extraer y fragmentar, con reglas por base: avisar, enmascarar o rechazar. Primero, patrones con dígito de control (RUT, tarjeta, IBAN) y correos; después, un detector de nombres como servicio opcional. Se guarda tipo y posición, nunca el valor | Con «enmascarar», el valor no está en fragmentos, vectores, texto extraído ni en lo que recibió el modelo. Precisión y cobertura publicadas por tipo |
| **P0** Seguridad | T4-05 | Borrar un documento lo quita de los dos índices en una transacción. No caducan las versiones sustituidas ni los registros de consultas y actividad | Plazo por base para documentos y versiones, y por organización para registros, con un trabajo diario. Cada borrado deja constancia sin contenido | `kronrag verify` encuentra cero restos vencidos en tablas y archivos. Las copias de seguridad, con su plazo escrito |
| **P1** Calidad | T2-05 | No hay reordenación: decide la fusión | Protocolo `/rerank` sobre los candidatos ya filtrados por permisos, con tiempo límite. La posición y la nota de antes se conservan en `signals` | Mejora nDCG@10 en T2-12 con un intervalo que no incluye el cero, y se publica su latencia. Si falla, responde la fusión y lo avisa |
| **P1** Calidad | T1-15 | La búsqueda semántica nunca se ha medido con un modelo real | Un modelo multilingüe abierto y un conjunto público en español | Tabla con Recall@10 y nDCG@10 por modo, repetible con una orden |
| **P2** Evaluación | T2-12 | La regresión de la CI es léxica y sobre textos inventados | El conjunto de T1-15 más casos propios de contratos y facturas | La CI falla si Recall@10 o nDCG@10 bajan del umbral en modo híbrido |
| **P2** Observabilidad | T5-04 | Hay métricas por etapa, sin trazas | Un tramo por búsqueda con `gen_ai.operation.name=retrieval`, hijos por etapa, y la versión de la configuración, el número de fragmentos y sus identificadores. La convención aún cambia: se fija su versión | Una consulta se sigue de KronDocs a PostgreSQL. Una prueba comprueba que ni la pregunta ni el texto salen en la traza |

## E3. Fuentes y documentos

**Objetivo observable:** una fuente cambia fuera y la base lo refleja sola: altas, cambios y bajas.

| ID | Tarea | Depende | Criterios de aceptación | Tamaño |
|---|---|---|---|---|
| T3-01 | Fuente con sincronización | E1 | Programada, incremental, con historial; una baja en origen es una baja aquí | L |
| T3-02 | Contrato de conector y guía | T3-01 | Uno de ejemplo, en otro paquete, sin tocar el núcleo | M |
| T3-03 | Sitios web y sitemaps | T3-01 | Respeta `robots.txt`, dominio y profundidad | M |
| T3-04 | S3 y Azure Blob | T3-01 | Por etiqueta de contenido, sin descargar lo que no cambió | M |
| T3-05 | GitHub | T3-01 | Por rama y ruta, con enlace a la línea | M |
| T3-06 | API REST y bases de datos | T3-01 | Consulta de solo lectura; plantilla de documento sin código | L |
| T3-07 | OCR y diseño de página | E1 | Servicio aparte (Docling); la base dice qué extractor usó | L |
| T3-08 | Imágenes y gráficos como texto | T3-07 | Descripción marcada como generada | M |
| T3-09 | Idioma, entidades y clasificación | T3-01 | Metadatos filtrables, con procedencia | M |
| T3-10 | Datos sensibles | E1 | Detectar, avisar, enmascarar o rechazar **antes** de fragmentar, indexar o llamar a un modelo; errores medidos en español ([P0](#prioridades-tras-la-auditoría)) | L |
| T3-11 | Análisis de contenido malicioso | E1 | ClamAV opcional; señales de inyección, con sus falsos positivos publicados | M |

## E4. Organizaciones y gobierno

**Objetivo observable:** dos organizaciones comparten la instancia sin verse, y cada persona ve solo lo suyo.

| ID | Tarea | Depende | Criterios de aceptación | Tamaño |
|---|---|---|---|---|
| T4-01 | Roles y permisos | E1 | Una decisión, deniega por defecto; por organización, proyecto, base y fuente | L |
| T4-02 | Organizaciones, proyectos y colecciones | T4-01 | Se administran desde la consola | M |
| T4-03 | OpenID Connect en la consola | T4-01 | KronIAM y otro proveedor; `sub` como clave | M |
| T4-04 | Tokens de persona en la API | E1 | Los principales salen del token de KronIAM, no de la petición ([P0](#prioridades-tras-la-auditoría)) | M |
| T4-05 | Retención y borrado | E1 | Por base y por tipo de registro; se comprueba que el dato desaparece ([P0](#prioridades-tras-la-auditoría)) | M |
| T4-06 | Exportar e importar una base | E1 | De una instancia a otra, con o sin vectores | M |
| T4-07 | Webhooks | E1 | Firmados, con reintento y registro | M |
| T4-08 | Servidor MCP | T4-01 | Buscar y leer con los permisos de la clave; solo lectura | M |
| T4-09 | Cuotas y ritmo | T4-01 | Por clave y organización; almacenamiento y consultas | M |
| T4-10 | Consulta de auditoría | T4-01 | Filtros y exportación | S |

## E5. Operación y escala

**Objetivo observable:** con réplicas y un millón de fragmentos, se cumplen objetivos publicados de latencia y recall.

| ID | Tarea | Depende | Criterios de aceptación | Tamaño |
|---|---|---|---|---|
| T5-01 | Qdrant | E2 | Mismo conjunto de contrato que pgvector; consistencia comprobada tras un corte | L |
| T5-02 | OpenSearch | T5-01 | Léxica y vectorial | L |
| T5-03 | Archivos en S3 | E1 | Migración desde el volumen | M |
| T5-04 | OpenTelemetry | E1 | Traza de una consulta y de una ingestión, sin contenido, con las convenciones de IA generativa ([P2](#prioridades-tras-la-auditoría)) | M |
| T5-05 | Alertas y panel | E1 | Reglas de Prometheus probadas | S |
| T5-06 | Kubernetes | T5-03 | Probado en CI con un clúster efímero; workers independientes | M |
| T5-07 | Carga y límites publicados | T5-01 | Método, equipo, p50, p95 y recall frente a exacta | L |
| T5-08 | Caché de embeddings de consulta | T5-07 | Aislada por organización; ahorro medido | S |
| T5-09 | Copia y recuperación | T5-03 | Ensayo completo con tiempos | M |

## E6. Estabilización

| ID | Tarea | Depende | Criterios de aceptación | Tamaño |
|---|---|---|---|---|
| T6-01 | Contrato 1.0 | E5 | Qué no cambia, por escrito y con prueba | S |
| T6-02 | Ejemplos por lenguaje y framework | T6-01 | Python, JavaScript, Java, .NET, Go; LangChain y LlamaIndex; ejecutados en CI | M |
| T6-03 | Piloto en KronFlow | T6-01 | Sus pruebas pasan; calidad comparada con su RAG actual. Requiere autorización en su repositorio | L |
| T6-04 | Piloto en KronDocs | T6-03 | Permisos por persona, de punta a punta | L |
| T6-05 | KronLLM, KronLearn y Agnara | T6-01 | Probados cuando exista su versión | M |
| T6-06 | Revisión de seguridad | E5 | Cada amenaza con evidencia; lo pendiente, publicado | M |
| T6-07 | Publicar la 1.0 | todas | Imagen firmada, SBOM y notas; autorización del propietario | S |

## E7. Conectores empresariales

| ID | Tarea | Criterios de aceptación | Tamaño |
|---|---|---|---|
| T7-01 | Google Drive | Permisos heredados; un cambio de permiso llega en un plazo declarado | L |
| T7-02 | SharePoint y OneDrive | Igual, con grupos de Entra ID | L |
| T7-03 | Mapa de identidades | De la identidad de origen al principal de KronRAG | M |

## E8. Más motores y modelos

| ID | Tarea | Criterios de aceptación | Tamaño |
|---|---|---|---|
| T8-01 | Elasticsearch, Weaviate, Milvus, Chroma y Pinecone | Uno por cambio, con el conjunto de contrato | L |
| T8-02 | Azure AI Search | Igual | M |
| T8-03 | Cohere, Google y Hugging Face nativos | Tipos de entrada propios de cada uno | M |
| T8-04 | Migrar entre motores | Sin volver a pagar embeddings | M |

## E9. Grafos y recuperación adaptativa

| ID | Tarea | Criterios de aceptación | Tamaño |
|---|---|---|---|
| T9-01 | Entidades y relaciones con procedencia | Cada arista cita su fragmento; costo estimado antes de lanzar | L |
| T9-02 | Recuperación con grafo | Mejora medida en preguntas de varios pasos; se publica dónde empeora | L |
| T9-03 | Resúmenes de comunidades | Actualización incremental | L |
| T9-04 | Ver el grafo en la consola | Con alternativa en tabla | M |
| T9-05 | Recuperación adaptativa | Elige estrategia por consulta; la elección se explica y se mide | L |

## E10. Multimodal

Cada experimento termina en **adoptar, repetir o retirar**, con datos.

| ID | Experimento | Pregunta | Tamaño |
|---|---|---|---|
| T10-01 | Embeddings de imagen y texto | ¿Encuentra gráficos que el texto extraído pierde? | L |
| T10-02 | Página como imagen | ¿Compensa su almacenamiento? | L |

## Trazabilidad

Cada punto del encargo, dónde se resuelve. Lo que no aparece aquí no está planificado.

| Encargo | Etapa |
|---|---|
| **1.** Investigación, arquitectura, roadmap | Hecho: [investigación](docs/investigacion.md), [arquitectura](docs/arquitectura.md) |
| **2.** Archivos de oficina, texto, HTML, CSV, JSON, XML, URL; carga manual, API, asíncrona; tamaño, tipo, SSRF, duplicados | E1 |
| **2.** Imágenes, escaneados, sitios, sitemaps, REST, bases de datos, GitHub, S3, Azure Blob, personalizadas, programada, contenido malicioso | E3 |
| **2.** Google Drive, SharePoint, OneDrive | E7 |
| **3.** Texto, tablas, estructura, limpieza, trazabilidad | E1 |
| **3.** OCR, imágenes, idioma, metadatos, clasificación, entidades, información sensible | E3 |
| **4.** Fijo, recursivo, por estructura, con solape, tablas · tokens, semántico, padre e hijo, código | E1 · E2 |
| **5.** OpenAI, Azure OpenAI, Ollama, KronLLM y compatibles; pgvector; versiones y reindexación | E1 |
| **5.** Modelo local en el proceso · Cohere, Google, Hugging Face | E2 · E8 |
| **5.** Qdrant, OpenSearch · los demás motores | E5 · E8 |
| **6.** Semántica, BM25, híbrida, filtros, RRF | E1 |
| **6.** Reranking, reescritura, multi-query, HyDE, compresión, padre, jerárquica | E2 |
| **6.** Multilingüe | E1 con un modelo multilingüe; medida en E2 |
| **6.** GraphRAG, grafos, adaptativa · multimodal | E9 · E10 |
| **7.** Contexto, citas, falta de evidencia, instrucciones, streaming, solo recuperación | E1 |
| **8.** Bases, metadatos, versiones, incremental, duplicados, borrado, reindexación, historial, errores, copias | E1 |
| **8.** Fuentes · colecciones, proyectos, retención, exportación | E3 · E4 |
| **9.** Claves, aislamiento, permisos por base y documento, cifrado, auditoría | E1 |
| **9.** KronIAM, RBAC, retención · ACL heredadas · contenido malicioso | E4 · E7 · E3 |
| **10.** Recall, Precision, MRR, nDCG, latencia · el resto | E1 · E2 |
| **11.** API versionadas, tareas · evaluaciones · webhooks, MCP | E1 · E2 · E4 |
| **11.** KronFlow, KronDocs, KronLLM, Agnara, KronLearn, ejemplos | E6; ejemplos básicos en E1 |
| **12.** Asistente, panel, bases, documentos, fragmentos, modelos, playground, citas, tareas | E1 |
| **12.** Evaluaciones · fuentes · motores · grafo | E2 · E3 · E5 · E9 |
| **13.** Prometheus, registros, salud, reintentos, lotes, idempotencia, fallidos | E1 |
| **13.** OpenTelemetry, alertas, caché | E5 |
| **14.** Docker, Compose, variables, CI, SBOM · Kubernetes | E1 · E5 |
| **15.** Documentación, Swagger, ReDoc, ADR, amenazas, licencia | E1; página pública, al activar Pages (P-05) |

## Riesgos del plan

| Riesgo | Señal | Respuesta |
|---|---|---|
| Alcance excesivo para un solo mantenedor | Una etapa crece más de la mitad | Se recorta la etapa; no se baja un gate |
| Los conectores crecen sin fin | Un tercer conector copia código de otro | Se corrige el contrato antes de seguir |
| Calidad que no se generaliza | Mejora en el conjunto propio y empeora en otro | Se publican los dos; no cambia el valor por defecto |
| BM25 en SQL no escala | p95 por encima de 200 ms en una base real; con datos sintéticos ya se supera a 20 000 fragmentos | Adaptador `pg_textsearch` ([ADR-06](docs/decisiones.md#adr-06)) |
| KronDesignSystem es alfa | Cambio incompatible | Copia fijada con hash |
