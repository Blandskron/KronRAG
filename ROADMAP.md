# Roadmap de KronRAG

**Adónde va:** quien necesita un RAG se lo pide a su agente de código y en segundos lo tiene funcionando en su proyecto, sea cual sea. Quien prefiere hacerlo a mano descarga la imagen y tiene una consola y una API.

Aquí está lo que falta y en qué orden. Lo terminado sale de aquí: está en el [registro de cambios](CHANGELOG.md).

| Orden | Paquete | Al terminar se puede… |
|---|---|---|
| 1 | [Publicar lo hecho](#publicar-lo-hecho) | Descargar una imagen que haga lo que dice el README |
| 2 | [Integrar en segundos](#integrar-en-segundos) | Pedírselo a un agente y no tocar nada más |
| 3 | [Pilotos](#pilotos) | Saber que sirve en proyectos reales: KronFlow, KronLearn y KronDocs |
| 4 | [Fuentes](#fuentes) | Mantener una base al día con lo que cambia fuera |
| 5 | [Documentos difíciles](#documentos-difíciles) | Leer escaneados, diseños complejos e imágenes |
| 6 | [Equipos y gobierno](#equipos-y-gobierno) | Dar servicio a varios equipos con roles y cuotas |
| 7 | [Escala](#escala) | Pasar del millón de fragmentos con límites publicados |
| 8 | [Versión 1.0](#versión-10) | Depender de él: contrato congelado |
| — | [Después de la 1.0](#después-de-la-10) | Más estrategias, conectores, motores, grafos e imágenes |

- **Un paquete es una versión menor**, y se publica entero. Dentro, las tareas van en el orden de la tabla.
- Los tres primeros van en ese orden. Del 4 al 7 se reordenan por demanda, si se respetan las dependencias.
- El identificador de una tarea no cambia aunque cambie de paquete.
- No hay fechas: no hay velocidad medida. El tamaño (S, M, L) es relativo, no un compromiso.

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

Las pruebas usan modelos **simulados** o vectores grabados de uno real. Lo medido con modelos reales está en [evaluación](docs/evaluacion.md#medido-con-modelos-reales) y se repite con `deploy/benchmark.py`.

## Publicar lo hecho

La imagen de Docker Hub es la 0.1.0 y el código va muy por delante: quien la descarga no tiene modelo incluido, ni reordenado, ni datos sensibles, ni plazos, ni S3. Nada de lo demás importa hasta que esto salga.

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T5-09 | Copia y recuperación | — | Ensayo completo con tiempos | M |
| T6-08 | Publicar la 0.2.0 | T5-09 | En Docker Hub, para las dos arquitecturas; la [guía para agentes](docs/agente.md), seguida desde un proyecto vacío con esa imagen; fuera los avisos del README y de la ficha de Docker Hub. Requiere autorización del propietario | S |

- **T5-09.** `deploy/recovery.py` está escrito y **no funciona**: falla con un 422 al crear la conexión del modelo simulado. Después, medir y publicar los tiempos. Falta también el ensayo con los archivos en S3.

## Integrar en segundos

Ya existe el camino: una [guía](docs/agente.md), un [kit](deploy/local) y [llms.txt](llms.txt). Falta que necesite menos pasos, que cubra lo que hoy exige la consola y saber cuánto acierta un agente de verdad.

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T6-09 | El kit sale de la imagen | T6-08 | `docker run … blandskron/kronrag init miapp` escribe la carpeta en Linux, macOS y Windows. Con la imagen basta: ni clonar ni descargar archivos sueltos, y la guía va dentro, en su versión | S |
| T6-10 | Configuración declarativa | T6-09 | `kronrag apply` lee un archivo con conexiones, bases, búsqueda y claves; repetirlo no duplica, y dice qué cambiaría antes de cambiarlo. Los secretos van aparte. Sustituye a `preparar.py` | M |
| T6-12 | Cargar una carpeta | — | `kronrag load` con `external_id` por ruta: sube lo nuevo y lo cambiado, borra lo que ya no está si se pide, espera y falla si algo falló | S |
| T4-08 | Servidor MCP | — | Buscar y leer con los permisos de la clave; solo lectura. Un agente lo usa sin escribir código | M |
| T6-02 | Ejemplos por lenguaje y framework | — | Django, FastAPI, Express, Next.js, Spring, .NET y Go; LangChain y LlamaIndex. Mínimos y ejecutados en CI | M |
| T6-13 | Perfiles por uso | T6-10 | Atención al cliente, normas internas, documentación técnica y cursos: chunking, búsqueda e instrucciones de partida, cada uno comparado con el de fábrica en preguntas de su tipo. Si no mejora, no se incluye | M |
| T6-14 | En inglés | — | Guía para agentes, README y mensajes de la API. `code` no cambia. Calidad medida también con documentos en inglés | M |
| T6-11 | Medir la integración con agentes | T6-10 | Varios agentes, sin ayuda, contra proyectos de ejemplo distintos: cuántos terminan, en cuánto tiempo y si sus preguntas aciertan. Se publica también lo que falla | M |

- **T4-08** ya no espera a los roles: la clave tiene hoy alcances y bases, y con eso basta para leer.
- **Hasta T6-11, «en segundos» es una meta.** Lo medido, en un portátil y con las imágenes ya descargadas: el kit tarda entre 25 y 35 segundos en dejar la instancia, la base y la clave. Descargarlas y conectar la aplicación va aparte.

## Pilotos

Revisados el 26-12-2026, leyendo su código. Van de menos a más riesgo. **Cambiar esos repositorios requiere autorización del propietario.**

| Proyecto | Qué tiene hoy | Qué ganaría |
|---|---|---|
| **KronFlow** | Un RAG propio: lee todos los fragmentos del cliente y cuenta palabras en común (`retrieve_context_sources`, en `operational`) | Mucho: no entiende sinónimos ni ordena bien, y crece con cada documento |
| **KronLearn** | Ninguno. El acompañante responde sin leer el curso (`continue_chat`, en `coaching`) | Una función nueva: responder con el material del curso y citarlo |
| **KronDocs** | Uno completo: pgvector, texto completo, RRF, citas y reordenado opcional, con **el mismo modelo** que trae KronRAG | Poco en calidad. Sí, dejar de mantener su propia ingestión y búsqueda |

Lo que piden y sirve a cualquiera:

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T6-15 | Saber cuándo falta evidencia | — | `/search` y `/context` dicen si lo encontrado basta, con su error publicado sobre las 22 preguntas sin respuesta del [conjunto de referencia](tests/reference) y otras tantas nuevas. Hoy `score` solo ordena, y por significado siempre aparece algo | L |
| T6-16 | Una base por cliente | — | Un alcance crea y borra bases sin ser `admin`; la base lleva un identificador tuyo, único; listar 1000 bases va paginado y sin una consulta por base | M |
| T6-17 | Filtrar por tus identificadores | — | Las consultas admiten `external_ids`, y no solo los `document_ids` de KronRAG | S |
| T4-07 | Webhooks | — | Firmados, con reintento y registro: avisan de que un documento está listo o falló, sin preguntar en bucle | M |

Y los pilotos:

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T6-03 | KronFlow | T6-15, T6-16, T6-17 | Sus pruebas pasan; calidad comparada con su búsqueda actual | L |
| T6-05 | KronLearn | T6-16 | El acompañante cita la lección; sin KronRAG, responde como hoy | M |
| T6-04 | KronDocs | T6-03, T4-07 | Permisos por persona, de punta a punta, y una comparación con las mismas preguntas. **Si no gana, no se hace** | L |

- **KronFlow.** Se sustituye por dentro de `retrieve_context_sources`, sin cambiar lo que devuelve. Una base por cliente. Deriva a una persona si la nota baja de 0,35, en una escala de 0 a 1: sin T6-15 no hay con qué decidirlo. Usa `/context`, porque la política de cada cliente decide si un modelo externo puede ver sus datos, y sigue mandando KronFlow. El modelo de embeddings, por lo mismo, tiene que ser local.
- **KronLearn.** Se cargan las lecciones de los cursos publicados (`content_markdown`), nunca las claves de respuesta ni datos del estudiante: así no hay nada que exportar o suprimir por persona. El texto lo sigue generando su `LLMGateway`, que respeta el consentimiento. Su PostgreSQL es el 16, sin pgvector: KronRAG lleva el suyo.
- **KronDocs.** Quién ve qué lo decide WorkspaceControl, no los roles de KronIAM: la aplicación pone los `principals` y la base **no** exige el token. Cada cambio de dueño o asignación actualiza `allowed_principals`, que vale al momento.
- **Agnara y KronLLM.** Con T4-08, Agnara lo usa por MCP. KronLLM es una conexión más, compatible con OpenAI, y se prueba cuando tenga versión.

## Fuentes

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T3-01 | Fuente con sincronización | — | Programada, incremental, con historial; una baja en origen es una baja aquí | L |
| T3-02 | Contrato de conector y guía | T3-01 | Uno de ejemplo, en otro paquete, sin tocar el núcleo. Un agente escribe otro solo con la guía | M |
| T3-06 | API REST y bases de datos | T3-01 | Consulta de solo lectura; plantilla de documento sin código | L |
| T3-03 | Sitios web y sitemaps | T3-01 | Respeta `robots.txt`, dominio y profundidad | M |
| T3-05 | GitHub | T3-01 | Por rama y ruta, con enlace a la línea | M |
| T3-04 | S3 y Azure Blob | T3-01 | Por etiqueta de contenido, sin descargar lo que no cambió | M |

## Documentos difíciles

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T3-07 | OCR y diseño de página | — | Servicio aparte (Docling); la base dice qué extractor usó | L |
| T3-08 | Imágenes y gráficos como texto | T3-07 | Descripción marcada como generada | M |
| T3-09 | Idioma, entidades y clasificación | T3-01 | Metadatos filtrables, con procedencia | M |
| T3-12 | Nombres y direcciones antes de indexar | — | Servicio opcional, con las mismas reglas que los demás [datos sensibles](docs/seguridad.md#datos-sensibles); precisión y cobertura publicadas en español | M |
| T3-11 | Análisis de contenido malicioso | — | ClamAV opcional; señales de inyección, con sus falsos positivos publicados | M |

## Equipos y gobierno

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T4-01 | Roles y permisos | — | Una decisión, deniega por defecto, por organización, proyecto, base y fuente. Listar y descargar documentos también respeta sus permisos | L |
| T4-03 | OpenID Connect en la consola | T4-01 | KronIAM y otro proveedor; `sub` como clave | M |
| T4-02 | Organizaciones, proyectos y colecciones | T4-01 | Se administran desde la consola | M |
| T4-09 | Cuotas y ritmo | T4-01 | Por clave y organización; almacenamiento y consultas | M |
| T4-10 | Consulta de auditoría | T4-01 | Filtros y exportación | S |
| T4-06 | Exportar e importar una base | — | De una instancia a otra, con o sin vectores | M |

## Escala

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T5-07 | Carga y límites publicados | — | Un millón de fragmentos y consultas simultáneas: método, equipo, p50, p95 y recall frente a exacta | L |
| T5-10 | BM25 que aguante | T5-07 | p95 por debajo de 200 ms en el tamaño que se publique como límite, o el límite dicho ([ADR-06](docs/decisiones.md#adr-06)) | M |
| T5-08 | Caché de embeddings de consulta | T5-07 | Aislada por organización; ahorro medido | S |

## Versión 1.0

Necesita los paquetes 1 a 3 y lo que se haya publicado del 4 al 7.

| ID | Tarea | Depende | Está hecho cuando | Tamaño |
|---|---|---|---|---|
| T1-19 | Teclado y lector de pantalla | — | Recorrido completo por una persona | S |
| T6-06 | Revisión de seguridad | — | Cada amenaza con evidencia; lo pendiente, publicado | M |
| T6-01 | Contrato 1.0 | T6-03 | Qué no cambia, por escrito y con prueba | S |
| T6-07 | Publicar la 1.0 | todas | Imagen firmada, SBOM y notas; autorización del propietario | S |

## Después de la 1.0

Se eligen por demanda. Las estrategias nuevas nacen apagadas y se comparan con el [conjunto de referencia](tests/reference).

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
| T5-01 | Qdrant | Mismo conjunto de contrato que pgvector; consistencia comprobada tras un corte | L |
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
| La guía se cumple, pero la integración es mala | Un agente termina y las preguntas de la persona no aciertan | T6-11 mide el resultado, no solo que arranque |
| Los pilotos piden cosas solo suyas | Una tarea sirve a un proyecto y a ninguno más | Se resuelve en ese proyecto, no aquí |
