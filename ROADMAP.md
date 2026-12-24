# Roadmap de KronRAG

Qué falta y en qué orden. Lo terminado sale de aquí: está en el [registro de cambios](CHANGELOG.md).

- **Un paquete es una versión menor**, y se publica entero. Dentro, las tareas van en el orden de la tabla.
- Los paquetes 1 a 3 van en ese orden: son la prioridad de la auditoría del 23-12-2026. Del 4 al 8 se pueden reordenar por demanda, si se respetan las dependencias.
- El identificador de una tarea no cambia aunque cambie de paquete.
- No hay fechas: no hay velocidad medida. El tamaño (S, M, L) es relativo, no un compromiso.

| Paquete | Al terminar se puede… |
|---|---|
| [1. Privacidad e identidad](#1-privacidad-e-identidad) · **P0** | Confiar en quién pregunta, no indexar datos personales sin querer y hacer que caduquen |
| [2. Calidad medida](#2-calidad-medida) · **P1** | Saber cómo recupera con modelos reales, y mejorarlo |
| [3. Observabilidad y operación](#3-observabilidad-y-operación) · **P2** | Seguir una consulta de punta a punta y operarlo con réplicas |
| [4. Equipos y gobierno](#4-equipos-y-gobierno) | Dar servicio a varios equipos con roles y cuotas |
| [5. Fuentes](#5-fuentes) | Mantener una base al día con lo que cambia fuera |
| [6. Documentos difíciles](#6-documentos-difíciles) | Leer escaneados, diseños complejos e imágenes |
| [7. Integración](#7-integración) | Conectarlo por MCP, webhooks y desde más lenguajes |
| [8. Escala](#8-escala) | Pasar del millón de fragmentos con límites publicados |
| [9. Versión 1.0](#9-versión-10) | Depender de él: contrato congelado |
| [Después de la 1.0](#después-de-la-10) | Conectores con permisos heredados, más motores, grafos e imágenes |

## Listo para cerrar un paquete

Un fallo se arregla o se escribe como límite; no se omite.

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

Las pruebas usan modelos **simulados**. Una prueba con un modelo real se hace aparte y se dice.

## 1. Privacidad e identidad

| ID | Tarea | Está hecho cuando | Tamaño |
|---|---|---|---|
| T4-04 | Tokens de persona en la API | Si la base lo exige, sin token válido de KronIAM responde 401, y `principals` en el cuerpo, 422. Probado contra un KronIAM real | M |
| T3-10 | Datos sensibles antes de indexar | Con «enmascarar», el valor no está en fragmentos, vectores, texto extraído ni en lo que recibió el modelo. Precisión y cobertura publicadas por tipo, en español | L |
| T4-05 | Retención y borrado | `kronrag verify` encuentra cero restos vencidos en tablas y archivos. Las copias de seguridad, con su plazo escrito | M |

- **T4-04.** Hoy los `principals` los afirma la aplicación: quien tenga la clave puede pedir como cualquiera. La API aceptará, junto a la clave, el token de la persona; se valida firma, emisor, audiencia y caducidad, y `sub`, grupos y roles pasan a ser los principales.
- **T3-10.** Hoy el texto se indexa y se envía al modelo tal como llega. Irá un paso entre extraer y fragmentar, con reglas por base: avisar, enmascarar o rechazar. Primero, correos y patrones con dígito de control (RUT, tarjeta, IBAN); después, un detector de nombres como servicio opcional. Se guarda tipo y posición, nunca el valor.
- **T4-05.** Hoy borrar un documento lo quita de los dos índices en una transacción, pero no caducan las versiones sustituidas ni los registros de consultas y actividad. Habrá un plazo por base para documentos y versiones, y por organización para registros. Cada borrado deja constancia sin contenido.

## 2. Calidad medida

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T1-15 | Medir con un modelo real | — | Un modelo de embeddings, uno de respuestas y un juez, con un conjunto público en español. Tabla con Recall@10 y nDCG@10 por modo, repetible con una orden | M |
| T2-12 | Conjunto de referencia | T1-15 | 200 preguntas o más, con documentos sustituidos, restringidos y hostiles, códigos y preguntas sin respuesta. La CI falla si el modo híbrido baja del umbral | M |
| T2-05 | Reranking | T2-12 | Mejora nDCG@10 con un intervalo que no incluye el cero, y se publica su latencia. Si falla, responde la fusión y lo avisa | M |
| T2-09 | Embeddings en el proceso | T2-12 | Un modelo multilingüe pequeño, con hash fijado, sin servicio aparte ni cuenta | M |

- **T2-05.** Protocolo `/rerank` sobre los candidatos ya filtrados por permisos, con tiempo límite. La posición y la nota anteriores se conservan en `signals`.

## 3. Observabilidad y operación

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T5-04 | OpenTelemetry | — | Una consulta se sigue desde la aplicación hasta PostgreSQL. Una prueba comprueba que ni la pregunta ni el texto salen en la traza | M |
| T5-05 | Alertas y panel | — | Reglas de Prometheus probadas | S |
| T5-03 | Archivos en S3 | — | Migración desde el volumen | M |
| T5-09 | Copia y recuperación | T5-03 | Ensayo completo con tiempos | M |
| T5-06 | Kubernetes | T5-03 | Probado en CI con un clúster efímero; workers independientes | M |

- **T5-04.** Un tramo por búsqueda con `gen_ai.operation.name=retrieval`, hijos por etapa, la versión de la configuración, el número de fragmentos y sus identificadores; y otro por ingestión. La convención aún cambia: se fija su versión.

## 4. Equipos y gobierno

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T4-01 | Roles y permisos | — | Una decisión, deniega por defecto, por organización, proyecto, base y fuente. Listar y descargar documentos también respeta sus permisos | L |
| T4-03 | OpenID Connect en la consola | T4-01 | KronIAM y otro proveedor; `sub` como clave | M |
| T4-02 | Organizaciones, proyectos y colecciones | T4-01 | Se administran desde la consola | M |
| T4-09 | Cuotas y ritmo | T4-01 | Por clave y organización; almacenamiento y consultas | M |
| T4-10 | Consulta de auditoría | T4-01 | Filtros y exportación | S |

## 5. Fuentes

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T3-01 | Fuente con sincronización | — | Programada, incremental, con historial; una baja en origen es una baja aquí | L |
| T3-02 | Contrato de conector y guía | T3-01 | Uno de ejemplo, en otro paquete, sin tocar el núcleo | M |
| T3-03 | Sitios web y sitemaps | T3-01 | Respeta `robots.txt`, dominio y profundidad | M |
| T3-04 | S3 y Azure Blob | T3-01 | Por etiqueta de contenido, sin descargar lo que no cambió | M |
| T3-05 | GitHub | T3-01 | Por rama y ruta, con enlace a la línea | M |
| T3-06 | API REST y bases de datos | T3-01 | Consulta de solo lectura; plantilla de documento sin código | L |

## 6. Documentos difíciles

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T3-07 | OCR y diseño de página | — | Servicio aparte (Docling); la base dice qué extractor usó | L |
| T3-08 | Imágenes y gráficos como texto | T3-07 | Descripción marcada como generada | M |
| T3-09 | Idioma, entidades y clasificación | T3-01 | Metadatos filtrables, con procedencia | M |
| T3-11 | Análisis de contenido malicioso | — | ClamAV opcional; señales de inyección, con sus falsos positivos publicados | M |

## 7. Integración

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T4-08 | Servidor MCP | T4-01 | Buscar y leer con los permisos de la clave; solo lectura | M |
| T4-07 | Webhooks | — | Firmados, con reintento y registro | M |
| T4-06 | Exportar e importar una base | — | De una instancia a otra, con o sin vectores | M |
| T6-02 | Ejemplos por lenguaje y framework | — | Python, JavaScript, Java, .NET, Go; LangChain y LlamaIndex; ejecutados en CI | M |

## 8. Escala

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T5-01 | Qdrant | T2-12 | Mismo conjunto de contrato que pgvector; consistencia comprobada tras un corte | L |
| T5-07 | Carga y límites publicados | T5-01 | Un millón de fragmentos: método, equipo, p50, p95 y recall frente a exacta | L |
| T5-08 | Caché de embeddings de consulta | T5-07 | Aislada por organización; ahorro medido | S |

## 9. Versión 1.0

Necesita los paquetes 1 a 8.

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T1-19 | Teclado y lector de pantalla | — | Recorrido completo por una persona | S |
| T6-06 | Revisión de seguridad | — | Cada amenaza con evidencia; lo pendiente, publicado | M |
| T6-01 | Contrato 1.0 | — | Qué no cambia, por escrito y con prueba | S |
| T6-03 | Piloto en KronFlow | T6-01 | Sus pruebas pasan; calidad comparada con su RAG actual. Requiere autorización en su repositorio | L |
| T6-04 | Piloto en KronDocs | T4-04, T6-03 | Permisos por persona, de punta a punta | L |
| T6-05 | KronLLM, KronLearn y Agnara | T6-01 | Probados cuando exista su versión | M |
| T6-07 | Publicar la 1.0 | todas | Imagen firmada, SBOM y notas; autorización del propietario | S |

## Después de la 1.0

Se eligen por demanda. Las estrategias nuevas nacen apagadas y se comparan con T2-12.

| ID | Tarea | Está hecho cuando | Tamaño |
|---|---|---|---|
| **Más estrategias de recuperación** | | | |
| T2-06 | Padre e hijo, y jerárquica | Busca en pequeño, entrega la sección | M |
| T2-07 | Reescritura, multi-query y HyDE | Costo por consulta visible | M |
| T2-08 | Compresión de contexto | Solo elimina; nunca reescribe una cita | S |
| T2-10 | Chunking semántico, por tokens y para código | Cada uno, comparado con `structure` | M |
| T9-05 | Recuperación adaptativa | Elige estrategia por consulta; la elección se explica y se mide | L |
| **Conectores empresariales** | | | |
| T7-03 | Mapa de identidades | De la identidad de origen al principal de KronRAG | M |
| T7-01 | Google Drive | Permisos heredados; un cambio de permiso llega en un plazo declarado | L |
| T7-02 | SharePoint y OneDrive | Igual, con grupos de Entra ID | L |
| **Más motores y modelos** | | | |
| T8-04 | Migrar entre motores | Sin volver a pagar embeddings | M |
| T5-02 | OpenSearch | Léxica y vectorial, con el conjunto de contrato | L |
| T8-01 | Elasticsearch, Weaviate, Milvus, Chroma y Pinecone | Uno por cambio, con el conjunto de contrato | L |
| T8-02 | Azure AI Search | Igual | M |
| T8-03 | Cohere, Google y Hugging Face nativos | Tipos de entrada propios de cada uno | M |
| **Grafos** | | | |
| T9-01 | Entidades y relaciones con procedencia | Cada arista cita su fragmento; costo estimado antes de lanzar | L |
| T9-02 | Recuperación con grafo | Mejora medida en preguntas de varios pasos; se publica dónde empeora | L |
| T9-03 | Resúmenes de comunidades | Actualización incremental | L |
| T9-04 | Ver el grafo en la consola | Con alternativa en tabla | M |
| **Imágenes**, como experimentos | | | |
| T10-01 | Embeddings de imagen y texto | Se sabe si encuentra gráficos que el texto extraído pierde | L |
| T10-02 | Página como imagen | Se sabe si compensa su almacenamiento | L |

## Riesgos del plan

| Riesgo | Señal | Respuesta |
|---|---|---|
| Alcance excesivo para un solo mantenedor | Un paquete crece más de la mitad | Se recorta el paquete; no se baja un gate |
| Los conectores crecen sin fin | Un tercer conector copia código de otro | Se corrige el contrato antes de seguir |
| Calidad que no se generaliza | Mejora en el conjunto propio y empeora en otro | Se publican los dos; no cambia el valor por defecto |
| BM25 en SQL no escala | p95 por encima de 200 ms en una base real; con datos sintéticos ya se supera a 20 000 fragmentos | Adaptador `pg_textsearch` ([ADR-06](docs/decisiones.md#adr-06)) |
| KronDesignSystem es alfa | Cambio incompatible | Copia fijada con hash |
