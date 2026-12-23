# Investigación: qué existe y qué aprovecha KronRAG

Consultado el 2026-12-23. **Leído** significa que se abrió la fuente original; **buscador**, que solo se leyó su resumen en una búsqueda y hay que confirmarlo antes de depender de ello.

## Conclusión

1. **El hueco es de operación y de contrato, no de funciones.** Las plataformas completas piden varios servicios o limitan su licencia. Las bibliotecas no piden nada, pero cada equipo vuelve a construir ingestión, permisos, trabajos y API.
2. **Recuperar y generar son productos distintos.** Una aplicación debe poder pedir solo pasajes, sin LLM. En casi todas las plataformas la recuperación existe para alimentar su propio chat o agente.
3. **Lo avanzado no gana siempre.** GraphRAG y el chunking semántico mejoran unas tareas y empeoran otras, a más costo. Por eso la evaluación va antes que ellos en el [roadmap](../ROADMAP.md).
4. **Los fallos de seguridad se repiten:** direcciones que elige el usuario, plantillas que ejecutan código y archivos servidos sin comprobar de quién son. Aquí se excluyen por diseño ([seguridad](seguridad.md)).

## Plataformas

Licencias y versiones: API de GitHub, leídas el 2026-12-23.

| Plataforma | Lo mejor | Límite para este objetivo | Qué toma KronRAG | Fuente |
|---|---|---|---|---|
| **RAGFlow** 1.1.0, Apache-2.0 | Comprensión profunda de documentos: diseño, OCR y tablas | Recomienda 4 CPU, 16 GB de RAM y 50 GB de disco. Motor de documentos, base de datos, objetos y caché aparte | Ver los fragmentos antes de confiar en ellos | Leído: [README](https://github.com/infiniflow/ragflow) |
| **Dify** 1.21.0, Apache modificada | Producto completo, con flujos y bases de conocimiento | Su licencia **prohíbe operar un entorno multi-tenant** sin autorización escrita | Playground de recuperación junto a la configuración | Leído: [licencia](https://github.com/langgenius/dify/blob/main/LICENSE) |
| **Onyx** 6.0.0, MIT y comercial | Muchos conectores empresariales | Las carpetas `ee` llevan licencia comercial | Conector como pieza con sincronización propia | Leído: [licencia](https://github.com/onyx-dot-app/onyx/blob/main/LICENSE) |
| **Haystack** 3.6.0, Apache-2.0 | Pipelines explícitos; Hayhooks los publica por HTTP o MCP | Es un framework: identidad, trabajos y administración quedan fuera | Configuración declarativa y versionada | Buscador: [Haystack](https://github.com/deepset-ai/haystack) |
| **LlamaIndex** 0.14.26, MIT | Relaciones entre nodos, recuperación por jerarquía | Biblioteca | Recuperar pequeño y entregar con contexto | Buscador: [LlamaIndex](https://github.com/run-llama/llama_index) |
| **LangChain** 1.x, MIT | Integraciones | Biblioteca, orientada a agentes | Divisor recursivo por separadores | Buscador: [LangChain](https://github.com/langchain-ai/langchain) |
| **Microsoft GraphRAG** 3.3.0, MIT | Preguntas sobre todo el corpus | «No es una oferta con soporte oficial» y su indexación «puede ser cara» | Etapa opcional tras la 1.0 | Leído: [README](https://github.com/microsoft/graphrag) |
| **LightRAG** 1.5.x, MIT | Grafo más barato; PostgreSQL como almacén único | Sus almacenes por defecto son para pruebas, no para producción | Confirma PostgreSQL como almacén único | Leído: [README](https://github.com/HKUDS/LightRAG) |
| **Unstructured** 0.27, Apache-2.0 | Particionado en elementos tipados | Muchas dependencias | Modelo intermedio de bloques con tipo | Buscador: [Unstructured](https://github.com/Unstructured-IO/unstructured) |
| **Docling** 2.159, MIT | Diseño y tablas en local. 1,57 páginas por segundo en un Xeon, según su artículo | Modelos y PyTorch; OCR lento en CPU | Extractor opcional en un servicio aparte, no en la imagen base | Buscador: [informe](https://arxiv.org/html/2501.17887v1) |
| **Azure AI Search** | Híbrida con RRF y reranking posterior; control de acceso por documento | Ligado a Azure; ACL nativas en vista previa | RRF como fusión y filtro de permisos **dentro** de la consulta | Buscador: [híbrida](https://learn.microsoft.com/azure/search/hybrid-search-overview), [acceso](https://learn.microsoft.com/azure/search/search-document-level-access-overview) |

## Almacenamiento

| Opción | A favor | En contra | Fuente |
|---|---|---|---|
| **PostgreSQL con pgvector** 0.8 y 1.0 | Documento, fragmento y vector cambian en **una transacción**. Un servicio. Copias conocidas | Un índice HNSW por dimensión, con expresión y parcial | Leído: [README](https://github.com/pgvector/pgvector) |
| **Qdrant** 1.21, Apache-2.0 | Partición por tenant y filtros en el grafo | Segundo servicio, sin transacción con los metadatos. El filtro de tenant lo pone el cliente | Buscador: [multitenancy](https://qdrant.tech/documentation/manage-data/multitenancy/) |
| **pg_textsearch** 1.6, PostgreSQL | BM25 con índice propio | Exige `shared_preload_libraries`: no sirve en cualquier PostgreSQL gestionado | Leído: [README](https://github.com/timescale/pg_textsearch) |
| **ParadeDB** 0.28, AGPL-3.0 | BM25 completo | Licencia incompatible con distribuirlo como predeterminado | API de GitHub |

`ts_rank` de PostgreSQL **no es BM25**: no usa la frecuencia del término en la colección. KronRAG calcula BM25 en SQL sobre `tsvector` ([ADR-06](decisiones.md#adr-06)).

## Recuperación: qué dicen las mediciones ajenas

| Hecho | Consecuencia | Fuente |
|---|---|---|
| Añadir contexto a cada fragmento y combinar con BM25 bajó los fallos en los 20 primeros de 5,7 % a 2,9 %; con reranking, a 1,9 % | Híbrida por defecto. Título y sección se indexan con el fragmento, sin LLM. Reranking es lo primero de la 0.2 | Buscador: [Anthropic](https://www.anthropic.com/engineering/contextual-retrieval) |
| El chunking semántico no compensa su costo de forma consistente | No es el predeterminado | Buscador: [Vectara](https://arxiv.org/abs/2410.13070) |
| Un estudio de 2026 con 36 estrategias ve ventaja en las que respetan la estructura, y mal resultado en el corte fijo por caracteres | `structure` por defecto | Buscador: [preprint](https://arxiv.org/abs/2603.06976) |
| RAG y GraphRAG son complementarios: el primero en hechos sueltos, el segundo en razonamiento de varios pasos y resúmenes, con más costo | GraphRAG es una opción por base, medida antes | Buscador: [comparación](https://arxiv.org/abs/2502.11371) |

Son resultados de otros corpus. **Ninguno demuestra nada sobre los tuyos:** para eso está `kronrag evaluate`.

## Fallos ajenos que condicionan el diseño

| Qué ocurrió | Regla en KronRAG | Fuente |
|---|---|---|
| RAGFlow, CVE-2026-49951: SSRF por un `base_url` sin validar al registrar un modelo | Toda salida pasa por `core.net`: resuelve, comprueba y fija la IP | Buscador: [OpenCVE](https://app.opencve.io/cve/CVE-2026-49951) |
| RAGFlow, CVE-2026-28797 y CVE-2026-45312: inyección en plantillas Jinja2 hasta ejecutar código | Las instrucciones son texto. No hay motor de plantillas | Buscador: [NVD](https://nvd.nist.gov/vuln/detail/CVE-2026-45312) |
| Dify, CVE-2025-0184: SSRF al importar un DOCX | Los extractores no abren la red ni siguen referencias externas | Buscador: [NVD](https://nvd.nist.gov/vuln/detail/CVE-2025-0184) |
| Dify, CVE-2026-41947 y siguientes: acceso a archivos sin la autorización debida | Un archivo se sirve por su documento, acotado a la organización | Buscador: [avisos](https://github.com/advisories?query=dify) |
| OWASP LLM09:2026 (vectores) y LLM01:2026 (inyección, también la indirecta) | Permisos dentro de la consulta; contenido recuperado marcado como no confiable | Buscador: [OWASP](https://genai.owasp.org/llm2026/llm092026-vector-and-embedding-weaknesses/) |

## Qué hay ya en el ecosistema

| Proyecto | Qué tiene | Qué aporta a KronRAG |
|---|---|---|
| **KronFlow** | RAG propio en `backend/agent`: PDF, DOCX, CSV, TXT y MD, con fragmentos en su base | Primer candidato a consumidor. Su umbral de derivación necesita saber cuándo falta evidencia |
| **KronDocs** | Acceso a documentos y agentes con permisos por persona | Exige permisos por documento, no solo por colección |
| **KronLLM** | En diseño, sin código. Tendrá `/v1/embeddings` y `/v1/chat/completions` compatibles con OpenAI | KronRAG usa ese mismo contrato: será una conexión más |
| **KronIAM** 1.0.1 | OpenID Connect, imagen y CI de referencia | Patrones de imagen, cifrado y código de instalación; acceso de equipos en la 0.4 |
| **KronDesignSystem** | 0.1.0-alpha.1 | Consola. Falta registrar la marca `kronrag` |

KronLearn y Agnara no están en la carpeta del ecosistema: no se ha revisado su código.

## Límites de esta investigación

- No se instaló ni ejecutó ninguna plataforma comparada.
- Las cifras de calidad son de sus autores y no se reprodujeron.
