# Decisiones de arquitectura

**Revisar si** dice qué hecho obligaría a reabrir cada una. Para apartarte de una, cámbiala aquí con el motivo, en el mismo cambio.

## Pendientes del propietario

| ID | Decisión | Hace falta para |
|---|---|---|
| P-01 | Confirmar Apache-2.0 ([ADR-16](#adr-16)) | Aceptar contribuciones |
| P-02 | Logotipo y color de KronRAG, y registrar la marca en KronDesignSystem | Consola. Mientras, la marca `blandskron` y un nombre en texto |
| P-03 | Proteger `main` y `develop`, y activar los avisos privados de seguridad en GitHub | Aceptar contribuciones |
| P-04 | **Resuelta:** imagen publicada en Docker Hub desde la 0.1.0 ([ADR-20](#adr-20)) | — |
| P-05 | Activar GitHub Pages | Página del proyecto |

## ADR-01

**Monolito modular en una imagen, con papeles `all`, `api` y `worker`.**

- **Porque** la ingestión y las consultas escalan distinto, pero comparten dominio y base. Un papel de proceso da esa separación sin red ni contratos internos.
- **Descartado:** un servicio por etapa del pipeline.
- **Revisar si** un extractor pesado (Docling, OCR) entra: irá en un servicio aparte, nunca en esta imagen.

## ADR-02

**FastAPI para todo. Sin Django.**

| Opción | A favor | En contra |
|---|---|---|
| Django y DRF | Patrones de KronIAM, administración, migraciones | Sus ventajas (formularios, sesiones, admin) pesan poco aquí: el producto es una API JSON |
| Django y FastAPI, como KronLLM | Cada plano con lo suyo | Dos frameworks y dos esquemas OpenAPI para un solo dominio |
| **FastAPI, SQLAlchemy y Alembic** | Un framework, un OpenAPI. SQL explícito, que la recuperación necesita | Hay que escribir sesión y permisos: poco, y con pruebas |

- **La consola es un cliente más** de la API pública: lo que hace una pantalla, lo puede hacer un programa.
- **Código síncrono** en hilos. Una consulta es un par de sentencias SQL y una llamada HTTP. Una respuesta en streaming ocupa un hilo mientras dura.
- **Regla:** ninguna transacción queda abierta mientras se llama a un proveedor.
- **Revisar si** una medición muestra que los hilos limitan el streaming antes que el proveedor.

## ADR-03

**PostgreSQL con pgvector, obligatorio. Sin Redis, sin almacén de objetos y sin SQLite.**

- **Porque** documento, versión, fragmentos, vectores y trabajo cambian en **una transacción**. Es la única forma sencilla de garantizar que lo borrado deja de aparecer.
- **Descartado:** SQLite para probar, como en KronIAM. Obligaría a mantener dos motores vectoriales y dos léxicos con resultados distintos.
- **Coste:** la primera prueba son dos contenedores.
- **Los archivos originales** van a un volumen; S3, en la 0.5.

## ADR-04

**Los motores vectoriales son adaptadores tras un puerto. En la 0.1 hay uno: pgvector.**

- **Porque** un puerto con una sola implementación es una hipótesis. Se da por bueno cuando el segundo (Qdrant, 0.5) pase el mismo conjunto de contrato.
- **Coste declarado:** un motor externo pierde la transacción única. Necesitará una cola de cambios y una comprobación de consistencia.
- PostgreSQL sigue siendo la fuente de verdad con cualquier motor: un índice externo siempre se puede reconstruir.

## ADR-05

**Búsqueda exacta hasta 10 000 fragmentos por índice; HNSW a partir de ahí.**

- **Porque** la búsqueda exacta no pierde resultados y no hay que mantenerla. HNSW cambia exactitud por velocidad, y solo interesa cuando hace falta.
- **Cómo:** un índice HNSW **parcial por índice de conocimiento**, con la dimensión en la expresión, como documenta pgvector. Hasta 2000 dimensiones con `vector`; hasta 4000, con `halfvec`; por encima, exacta.
- **El umbral** sale de una medición: la exacta crece unos 5 ms por cada 1000 fragmentos y, con la máquina ocupada, varias veces más. HNSW se queda cerca de los 12 ms. Es configurable. Los datos están en [operación](operacion.md#rendimiento-medido).
- **Revisar si** con un modelo real el recall de HNSW baja de 0,95.

## ADR-06

**BM25 calculado en SQL sobre `tsvector`.**

- **Porque** `ts_rank` no es BM25, y las extensiones que sí lo son exigen AGPL o precargar una biblioteca, algo que un PostgreSQL gestionado puede no permitir.
- **Ventaja:** las estadísticas se calculan solo sobre lo que esa consulta puede ver. La frecuencia de un término no revela documentos ajenos.
- **Códigos:** PostgreSQL parte «CT-2024-00123» en trozos que nadie escribe. Se indexa también el código sin separadores y sus cifras, al guardar y al consultar. En [14 búsquedas](../tests/regression/codigos.json) de RUT, contratos, SKU y facturas, recall@10 pasó de 0,86 a 1.
- **Coste:** crece con los fragmentos que contienen los términos. Con palabras que están en casi todos, 5000 fragmentos ya rozan los 200 ms de p95: [mediciones](operacion.md#rendimiento-medido).
- **Revisar si** supera 200 ms de p95 en una base real: `pg_textsearch` sería un adaptador opcional.

## ADR-07

**Híbrida con Reciprocal Rank Fusion por defecto; solo léxica si no hay modelo de embeddings.**

- **Porque** RRF usa posiciones, no puntuaciones: no hay que normalizar escalas que no son comparables.
- **Consecuencia:** la puntuación de fusión **no mide relevancia absoluta**. Cada resultado devuelve además su similitud y su BM25.
- Una base sin embeddings funciona: es útil el primer minuto y no exige cuenta en ningún proveedor.

## ADR-08

**El texto de un fragmento es siempre un trozo literal del documento extraído.**

- `fragmento.text == version.text[char_start:char_end]`, y una orden lo comprueba (`kronrag verify`).
- **Porque** una cita solo es verificable si se puede volver a encontrar. Con posiciones exactas, unir vecinos o quitar solapes no inventa texto.
- **Lo añadido** (título, sección, cabecera de la tabla) va en otro campo, `context`: se indexa, y se devuelve por separado.

## ADR-09

**Tamaños en caracteres; presupuesto de contexto en tokens estimados, y se dice.**

- **Porque** cada modelo cuenta distinto y su tokenizador puede no estar disponible. Un número exacto de otro modelo sería falsa precisión.
- La estimación tira hacia arriba: un token por cada tres caracteres, y uno por carácter en escrituras sin espacios.
- **Revisar si** un modelo local entra en el proceso (0.2): traerá su tokenizador.

## ADR-10

**Un solo adaptador de modelos en la 0.1: el protocolo de OpenAI**, propio y sobre `httpx`.

- **Porque** lo hablan OpenAI, Azure OpenAI (ruta `/openai/v1`), Ollama, vLLM, LM Studio y, según su diseño, KronLLM.
- **Descartados** los SDK y LiteLLM, por lo mismo que en [KronLLM](https://github.com/Blandskron/KronLLM/blob/main/docs/decisiones.md#adr-05): reintentos ocultos y dependencias.
- Cada conexión declara si es `local` o `external`: la consola dice cuándo el contenido sale del equipo.

## ADR-11

**Un índice es inmutable en su configuración. Reindexar crea otro y cambia al terminar.**

- Guarda modelo, dimensión, prefijos y chunking. Cambiar cualquiera exige reindexar, y la base sigue respondiendo con el anterior.
- Los documentos que llegan durante la reindexación entran en los dos.
- **Porque** mezclar vectores de dos modelos da resultados sin sentido, y no da error.

## ADR-12

**Trabajos en PostgreSQL, con arrendamiento. Sin Celery.**

- `FOR UPDATE SKIP LOCKED`, reintentos con espera creciente y estado `failed` visible, que hace de cola de fallidos.
- El resultado se escribe en la misma transacción que comprueba el arrendamiento: un trabajo repetido no duplica nada.
- **Revisar si** la cola limita la ingestión, medido.

## ADR-13

**La extracción corre en un proceso aparte, sin secretos en su entorno y con límites.**

- **Porque** un PDF es entrada hostil. Un bucle infinito o una bomba de compresión acaban con ese proceso, no con el servicio.
- **Límite:** es el mismo usuario del sistema. No es un aislamiento fuerte; para eso, el `worker` va en su propio contenedor.
- **Coste:** cerca de medio segundo de arranque por documento.

## ADR-14

**Permisos dentro de la consulta. Un documento restringido no aparece si la petición no presenta un principal suyo.**

- `allowed_principals` en el documento; `principals` en la petición. Son texto opaco: los define la aplicación.
- **Porque** filtrar después de recuperar deja huecos y revela que algo existe.
- **Quién lo afirma:** la aplicación, con su clave. Una clave de búsqueda equivale a confiar en ella para decir quién pregunta. Tokens de persona verificados con KronIAM, en la 0.4.

## ADR-15

**Lo recuperado es dato, nunca instrucción. Sin herramientas ni plantillas ejecutables.**

- El prompt separa los pasajes con un delimitador aleatorio por petición y lo dice en el mensaje de sistema. Los caracteres invisibles se quitan al extraer.
- **No elimina la inyección indirecta.** Limita su efecto: el modelo de respuestas no tiene herramientas ni ve credenciales, y las citas se comprueban contra lo entregado.
- La API devuelve `"trust": "untrusted"` en cada pasaje, para quien construya un agente encima.

## ADR-16

**Apache-2.0, con la marca fuera de la licencia.** Por confirmar (P-01).

- Es la de KronIAM, KronFlow y KronLLM. Permiten usarlo todas las dependencias incluidas; `psycopg` es LGPL-3.0 y se usa como biblioteca sin modificar.

## ADR-17

**Consola en JavaScript sin compilación, con KronDesignSystem copiado.**

- Versión exacta con hash, sin CDN ni Node en la imagen, como KronIAM.
- **Coste:** exige JavaScript. Es una herramienta de administración, y la API hace lo mismo sin él.

## ADR-18

**La evaluación va antes que las estrategias avanzadas.**

- Reranking, HyDE, multi-query, compresión y grafos nacen apagados, y solo se recomiendan con una medición en un conjunto de datos propio.
- La 0.1 ya trae las métricas de recuperación y una orden para medirlas.

## ADR-19

**La configuración de búsqueda se publica por versiones, y volver atrás reactiva la antigua.**

- Una versión no cambia. Publicar crea la siguiente solo si algo es distinto; volver a la 1 la deja en uso con su número, sin crear una copia.
- Vale desde la siguiente consulta, sin reindexar. Lo que sí lo exige va en el índice (ADR-11).
- Cada consulta devuelve y anota la versión de cada base, y si la petición la cambió. No anota qué cambió.
- **Porque** sin el número no se sabe si un mal resultado viene de antes o de después de un cambio.

## ADR-20

**La imagen se publica en `blandskron/kronrag` al llegar a `main` una versión nueva.**

- El propietario decide la versión en `pyproject.toml` al fusionar en `main`. Si ya está en Docker Hub, no se publica nada: un número no se sobrescribe. `latest` es la última versión, no el último commit.
- Se suben las imágenes que pasaron la CI, sin construir otras, para `amd64` y `arm64`, y se firma su procedencia.
- `compose.yaml` fija la versión, y una prueba comprueba que es la de `pyproject.toml`.
- **Porque** construir de nuevo publicaría algo que nadie ha probado.

## ADR-21

**Las respuestas las juzga otro modelo, frase a frase, y cada ejecución comprueba al juez.**

- El juez dice qué pasajes respaldan cada frase; el código divide las frases, compara con lo citado y calcula. No se le pide una nota global ni se le enseñan las citas: las daría por buenas.
- **Sesgos conocidos** de un modelo que juzga: aprueba lo que escribiría él, prefiere respuestas largas y se deja influir por el orden y por el texto que juzga. Por eso se avisa si juez y modelo son el mismo, no se comparan notas de jueces distintos y, en hasta 10 preguntas, se le dan una frase copiada de sus pasajes y otra de documentos ajenos.
- **Límite:** esos controles son fáciles. Un juez que los falla no sirve; uno que los pasa puede fallar con matices. No sustituyen revisar a mano una muestra.
- Un veredicto ilegible se repite una vez y, si sigue mal, esa pregunta no puntúa. Un fallo de red repite el trabajo desde lo ya medido.
- **Descartado:** RAGAS y similares. Traen sus dependencias, sus instrucciones en inglés y sus propias llamadas de red.
