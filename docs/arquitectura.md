# Arquitectura

Una imagen, una base de datos y un volumen, o S3. Primero, cómo es; después, [por qué](#decisiones).

## Piezas

```mermaid
flowchart LR
  App[Aplicación o agente] -->|clave de API| API
  Admin[Administrador] -->|sesión| Consola --> API
  subgraph KronRAG
    API --> Acceso[Permisos]
    API --> Recuperación --> Generación
    Worker[Workers] --> Extracción --> Fragmentación
  end
  API --> PG[(PostgreSQL + pgvector)]
  Worker --> PG
  API --> Archivos[(Volumen o S3)]
  Worker --> Archivos
  API -.->|"¿de quién es este token?"| KronIAM
  Recuperación -.->|embedding de la consulta| Modelos[Modelos compatibles con OpenAI]
  Generación -.-> Modelos
  Recuperación -.->|reordenar| Modelos
  Worker -.->|embeddings| Modelos
```

Las líneas de puntos son opcionales: sin modelos hay búsqueda por palabras, y los embeddings puede calcularlos el modelo incluido, sin salir del proceso.

`KRONRAG_ROLE` decide qué hace cada proceso: `all`, `api` o `worker`.

## Módulos

| Módulo | Qué hace |
|---|---|
| [core](../kronrag/core) | Configuración, base de datos, cifrado, red de salida, S3, registros, métricas y trazas |
| [access](../kronrag/access) | Quién es y qué puede hacer: sesiones, claves, alcances, tokens de persona y auditoría |
| [catalog](../kronrag/catalog) | Conexiones con modelos |
| [extraction](../kronrag/extraction) | De un archivo a texto con estructura, en un proceso aparte |
| [chunking](../kronrag/chunking) | Del texto a fragmentos con posición |
| [providers](../kronrag/providers) | Contrato y adaptadores de modelos: compatibles con OpenAI e incluido |
| [stores](../kronrag/stores) | Contrato y adaptador de motores vectoriales, y condición de visibilidad |
| [ingestion](../kronrag/ingestion) | Bases, documentos, versiones, datos sensibles, plazos, trabajos y reindexación |
| [retrieval](../kronrag/retrieval) | Señales, fusión, filtros y contexto |
| [generation](../kronrag/generation) | Respuesta y comprobación de citas |
| [evaluation](../kronrag/evaluation) | Conjuntos, ejecuciones, comparación, métricas y juez de respuestas |
| [kit.py](../kronrag/kit.py) | `kronrag init`: lo que se copia a un proyecto |
| [load.py](../kronrag/load.py) | `kronrag load`: una carpeta, por la API y desde fuera del servicio |
| [api](../kronrag/api) | HTTP. Compone lo demás; nadie lo importa |
| [console](../kronrag/console) | Consola: un cliente de la API |

Una [prueba](../tests/test_contract.py) comprueba en qué dirección se importan. Otra, que solo `core/net.py` sale a la red.

## Un documento, de principio a fin

```mermaid
sequenceDiagram
  participant A as Aplicación
  participant K as API
  participant P as PostgreSQL
  participant W as Worker
  participant M as Modelo
  A->>K: Archivo, texto o URL
  K->>K: Tamaño, tipo real y duplicados
  K->>P: Documento, versión y trabajo (una transacción)
  K-->>A: 202 y el identificador del trabajo
  W->>P: Toma el trabajo, con arrendamiento
  W->>W: Extrae en un proceso aparte, oculta datos sensibles y fragmenta
  W->>M: Embeddings, por lotes
  W->>P: Fragmentos, vectores y cambio de versión (una transacción)
```

Hasta el último paso responde la versión anterior. Si el worker muere, el arrendamiento caduca y otro lo repite sin duplicar.

## Una consulta

1. La clave da la organización, los alcances y las bases permitidas. Si la base lo exige, KronIAM dice quién es la persona.
2. Se calcula el embedding de la consulta, si la base tiene modelo. Si el modelo falla, responde la búsqueda por palabras y lo dice en `warnings`.
3. Cada señal busca **solo** entre lo que la consulta puede ver: organización, base, principales y filtros van en la misma sentencia SQL.
4. RRF une las señales.
5. Si la base lo pide, un modelo reordena los primeros. Si falla, vale el orden anterior y lo dice en `warnings`.
6. `/search` devuelve fragmentos; `/context`, un texto dentro de un presupuesto; `/answers`, una respuesta con sus citas comprobadas.

## Datos

```mermaid
erDiagram
  ORGANIZATION ||--o{ USER_ACCOUNT : tiene
  ORGANIZATION ||--o{ API_KEY : tiene
  ORGANIZATION ||--o{ CONNECTION : tiene
  ORGANIZATION ||--o{ KNOWLEDGE_BASE : tiene
  ORGANIZATION ||--o{ IDENTITY_SOURCE : tiene
  IDENTITY_SOURCE |o--o{ KNOWLEDGE_BASE : "la exige"
  KNOWLEDGE_BASE ||--o{ KNOWLEDGE_INDEX : "uno activo"
  KNOWLEDGE_BASE ||--o{ DOCUMENT : contiene
  DOCUMENT ||--o{ DOCUMENT_VERSION : "una vigente"
  DOCUMENT_VERSION ||--o{ CHUNK : "se parte en"
  KNOWLEDGE_INDEX ||--o{ CHUNK : agrupa
  CHUNK ||--o| CHUNK_VECTOR : "puede tener"
```

## Ampliarlo

| Para añadir | Implementa | Se comprueba con |
|---|---|---|
| Un motor vectorial | `VectorStore`, en [stores](../kronrag/stores/__init__.py) | Las pruebas de [búsqueda](../tests/test_search.py) y [resistencia](../tests/test_resilience.py) |
| Un proveedor de modelos | Los protocolos de [providers](../kronrag/providers/__init__.py) | Las de [respuestas](../tests/test_answers.py) |
| Un formato | Una función en [formats.py](../kronrag/extraction/formats.py) y su tipo en [detect.py](../kronrag/extraction/detect.py) | Las de [extracción](../tests/test_extraction.py) |

Todavía no hay complementos externos: el contrato de conectores es la tarea T3-02 del [roadmap](../ROADMAP.md).

## Decisiones

**Revisar si** dice qué hecho obligaría a reabrir cada una. Para apartarte de una, cámbiala aquí con el motivo, en el mismo cambio. Las que esperan al propietario están en el [roadmap](../ROADMAP.md#decisiones-del-propietario).

### ADR-01

**Monolito modular en una imagen, con papeles `all`, `api` y `worker`.**

- **Porque** la ingestión y las consultas escalan distinto, pero comparten dominio y base. Un papel de proceso da esa separación sin red ni contratos internos.
- **Descartado:** un servicio por etapa del pipeline.
- **Revisar si** un extractor pesado (Docling, OCR) entra: irá en un servicio aparte, nunca en esta imagen.

### ADR-02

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

### ADR-03

**PostgreSQL con pgvector, obligatorio. Sin Redis ni SQLite, y con S3 solo si se quiere.**

- **Porque** documento, versión, fragmentos, vectores y trabajo cambian en **una transacción**. Es la única forma sencilla de garantizar que lo borrado deja de aparecer.
- **Descartado:** SQLite para probar, como en KronIAM. Obligaría a mantener dos motores vectoriales y dos léxicos con resultados distintos.
- **Coste:** la primera prueba son dos contenedores.
- **Los archivos originales** van a un volumen o a S3 ([ADR-29](#adr-29)).

### ADR-04

**Los motores vectoriales son adaptadores tras un puerto. Hoy hay uno: pgvector.**

- **Porque** un puerto con una sola implementación es una hipótesis. Se da por bueno cuando el segundo (Qdrant, T5-01) pase el mismo conjunto de contrato.
- **Coste declarado:** un motor externo pierde la transacción única. Necesitará una cola de cambios y una comprobación de consistencia.
- PostgreSQL sigue siendo la fuente de verdad con cualquier motor: un índice externo siempre se puede reconstruir.

### ADR-05

**Búsqueda exacta hasta 10 000 fragmentos por índice; HNSW a partir de ahí.**

- **Porque** la búsqueda exacta no pierde resultados y no hay que mantenerla. HNSW cambia exactitud por velocidad, y solo interesa cuando hace falta.
- **Cómo:** un índice HNSW **parcial por índice de conocimiento**, con la dimensión en la expresión, como documenta pgvector. Hasta 2000 dimensiones con `vector`; hasta 4000, con `halfvec`; por encima, exacta.
- **El umbral** sale de una medición: la exacta crece unos 5 ms por cada 1000 fragmentos y, con la máquina ocupada, varias veces más. HNSW se queda cerca de los 12 ms. Es configurable. Los datos están en [operación](operacion.md#rendimiento-medido).
- **Uno a la vez:** construir o retirar un índice pide un turno entre todos los procesos. PostgreSQL da por interbloqueados dos `CREATE INDEX CONCURRENTLY` en la misma tabla.
- **Revisar si** con un modelo real el recall de HNSW baja de 0,95.

### ADR-06

**BM25 calculado en SQL sobre `tsvector`.**

- **Porque** `ts_rank` no es BM25, y las extensiones que sí lo son exigen AGPL o precargar una biblioteca, algo que un PostgreSQL gestionado puede no permitir.
- **Ventaja:** las estadísticas se calculan solo sobre lo que esa consulta puede ver. La frecuencia de un término no revela documentos ajenos.
- **Códigos:** PostgreSQL parte «CT-2024-00123» en trozos que nadie escribe. Se indexa también el código sin separadores y sus cifras, al guardar y al consultar. En [14 búsquedas](../tests/regression/codigos.json) de RUT, contratos, SKU y facturas, recall@10 pasó de 0,86 a 1.
- **Coste:** crece con los fragmentos que contienen los términos. Con palabras que están en casi todos, 5000 fragmentos ya rozan los 200 ms de p95: [mediciones](operacion.md#rendimiento-medido).
- **Revisar si** supera 200 ms de p95 en una base real: `pg_textsearch` sería un adaptador opcional.

### ADR-07

**Híbrida con Reciprocal Rank Fusion por defecto; solo léxica si no hay modelo de embeddings.**

- **Porque** RRF usa posiciones, no puntuaciones: no hay que normalizar escalas que no son comparables.
- **Consecuencia:** la puntuación de fusión **no mide relevancia absoluta**. Cada resultado devuelve además su similitud y su BM25.
- Una base sin embeddings funciona: es útil el primer minuto y no exige cuenta en ningún proveedor.

### ADR-08

**El texto de un fragmento es siempre un trozo literal del documento extraído.**

- `fragmento.text == version.text[char_start:char_end]`, y una orden lo comprueba (`kronrag verify`).
- **Porque** una cita solo es verificable si se puede volver a encontrar. Con posiciones exactas, unir vecinos o quitar solapes no inventa texto.
- **Lo añadido** (título, sección, cabecera de la tabla) va en otro campo, `context`: se indexa, y se devuelve por separado.

### ADR-09

**Tamaños en caracteres; presupuesto de contexto en tokens estimados, y se dice.**

- **Porque** cada modelo cuenta distinto y su tokenizador puede no estar disponible. Un número exacto de otro modelo sería falsa precisión.
- La estimación tira hacia arriba: un token por cada tres caracteres, y uno por carácter en escrituras sin espacios.
- El modelo incluido (ADR-26) trae su tokenizador, pero no sirve para contar los tokens de otro: el presupuesto es del modelo que responde.

### ADR-10

**Un solo adaptador para modelos externos: el protocolo de OpenAI**, propio y sobre `httpx`.

- **Porque** lo hablan OpenAI, Azure OpenAI (ruta `/openai/v1`), Ollama, vLLM, LM Studio y, según su diseño, KronLLM.
- **Descartados** los SDK y LiteLLM, por lo mismo que en [KronLLM](https://github.com/Blandskron/KronLLM/blob/main/docs/decisiones.md#adr-05): reintentos ocultos y dependencias.
- Cada conexión declara si es `local` o `external`: la consola dice cuándo el contenido sale del equipo.

### ADR-11

**Un índice es inmutable en su configuración. Reindexar crea otro y cambia al terminar.**

- Guarda modelo, dimensión, prefijos y chunking. Cambiar cualquiera exige reindexar, y la base sigue respondiendo con el anterior.
- Los documentos que llegan durante la reindexación entran en los dos.
- **Porque** mezclar vectores de dos modelos da resultados sin sentido, y no da error.

### ADR-12

**Trabajos en PostgreSQL, con arrendamiento. Sin Celery.**

- `FOR UPDATE SKIP LOCKED`, reintentos con espera creciente y estado `failed` visible, que hace de cola de fallidos.
- El resultado se escribe en la misma transacción que comprueba el arrendamiento: un trabajo repetido no duplica nada.
- **Revisar si** la cola limita la ingestión, medido.

### ADR-13

**La extracción corre en un proceso aparte, sin secretos en su entorno y con límites.**

- **Porque** un PDF es entrada hostil. Un bucle infinito o una bomba de compresión acaban con ese proceso, no con el servicio.
- **Límite:** es el mismo usuario del sistema. No es un aislamiento fuerte; para eso, el `worker` va en su propio contenedor.
- **Coste:** cerca de medio segundo de arranque por documento.

### ADR-14

**Permisos dentro de la consulta. Un documento restringido no aparece si la petición no presenta un principal suyo.**

- `allowed_principals` en el documento; `principals` en la petición. Son texto opaco: los define la aplicación.
- **Porque** filtrar después de recuperar deja huecos y revela que algo existe.
- **Volver a cargar no abre un documento.** Lo que la petición no dice se conserva, y quitar la restricción exige un `null` escrito. Antes bastaba con olvidar el campo.
- **Quién lo afirma:** la aplicación, con su clave. Una clave de búsqueda equivale a confiar en ella para decir quién pregunta. Una base puede exigir que lo diga KronIAM ([ADR-22](#adr-22)).

### ADR-15

**Lo recuperado es dato, nunca instrucción. Sin herramientas ni plantillas ejecutables.**

- El prompt separa los pasajes con un delimitador aleatorio por petición y lo dice en el mensaje de sistema. Los caracteres invisibles se quitan al extraer.
- **No elimina la inyección indirecta.** Limita su efecto: el modelo de respuestas no tiene herramientas ni ve credenciales, y las citas se comprueban contra lo entregado.
- La API devuelve `"trust": "untrusted"` en cada pasaje, para quien construya un agente encima.

### ADR-16

**Apache-2.0, con la marca fuera de la licencia.** Por confirmar ([P-01](../ROADMAP.md#decisiones-del-propietario)).

- Es la de KronIAM, KronFlow y KronLLM. Permiten usarlo todas las dependencias incluidas; `psycopg` es LGPL-3.0 y se usa como biblioteca sin modificar.

### ADR-17

**Consola en JavaScript sin compilación, con KronDesignSystem copiado.**

- Versión exacta con hash, sin CDN ni Node en la imagen, como KronIAM.
- **Coste:** exige JavaScript. Es una herramienta de administración, y la API hace lo mismo sin él.

### ADR-18

**La evaluación va antes que las estrategias avanzadas.**

- Reranking, HyDE, multi-query, compresión y grafos nacen apagados, y solo se recomiendan con una medición en un conjunto de datos propio.
- Cómo se mide: [evaluación](evaluacion.md).

### ADR-19

**La configuración de búsqueda se publica por versiones, y volver atrás reactiva la antigua.**

- Una versión no cambia. Publicar crea la siguiente solo si algo es distinto; volver a la 1 la deja en uso con su número, sin crear una copia.
- Vale desde la siguiente consulta, sin reindexar. Lo que sí lo exige va en el índice (ADR-11).
- Cada consulta devuelve y anota la versión de cada base, y si la petición la cambió. No anota qué cambió.
- **Porque** sin el número no se sabe si un mal resultado viene de antes o de después de un cambio.

### ADR-20

**La imagen se publica en `blandskron/kronrag` al llegar a `main` una versión nueva.**

- El propietario decide la versión en `pyproject.toml` al fusionar en `main`. Si ya está en Docker Hub, no se publica nada: un número no se sobrescribe. `latest` es la última versión, no el último commit.
- Se suben las imágenes que pasaron la CI, sin construir otras, para `amd64` y `arm64`, y se firma su procedencia.
- `compose.yaml` fija la versión, y una prueba comprueba que es la de `pyproject.toml`.
- **Porque** construir de nuevo publicaría algo que nadie ha probado.

### ADR-21

**Las respuestas las juzga otro modelo, frase a frase, y cada ejecución comprueba al juez.**

- El juez dice qué pasajes respaldan cada frase; el código divide las frases, compara con lo citado y calcula. No se le pide una nota global ni se le enseñan las citas: las daría por buenas.
- **Sesgos conocidos** de un modelo que juzga: aprueba lo que escribiría él, prefiere respuestas largas y se deja influir por el orden y por el texto que juzga. Por eso se avisa si juez y modelo son el mismo, no se comparan notas de jueces distintos y, en hasta 10 preguntas, se le dan una frase copiada de sus pasajes y otra de documentos ajenos.
- **Límite:** esos controles son fáciles. Un juez que los falla no sirve; uno que los pasa puede fallar con matices. No sustituyen revisar a mano una muestra.
- Un veredicto ilegible se repite una vez y, si sigue mal, esa pregunta no puntúa. Un fallo de red repite el trabajo desde lo ya medido.
- **Descartado:** RAGAS y similares. Traen sus dependencias, sus instrucciones en inglés y sus propias llamadas de red.

### ADR-22

**Una base puede exigir el token de la persona. Se le pregunta a KronIAM, no se descifra.**

- Los tokens de acceso de KronIAM son opacos, sin firma que validar: su contrato manda preguntar por ellos (RFC 7662). Tiene una ventaja: una suspensión se nota en 60 segundos, sin esperar a que caduque.
- La clave dice qué aplicación llama; `X-KronRAG-User-Token`, quién pregunta. Hacen falta las dos cosas: el token no da alcances ni bases.
- **Lo exige la base, no la petición**, y lo comprueba el servicio de búsqueda, no solo la API. Un token enviado a una base que no lo exige es un error: ignorarlo haría creer que protege algo.
- Los principales llevan prefijo (`user:`, `role:`): sin él, un rol llamado como el identificador de alguien daría su acceso.
- Se comprueba la organización: un rol solo vale en la suya, y otra podría conceder el que quisiera.
- **Si KronIAM no responde, no se responde.** El secreto y el token solo van al servidor configurado, aunque su descubrimiento diga otro.
- **Coste:** una llamada más cada 60 segundos por persona y proceso.

### ADR-23

**Lo que caduca lo borra un trabajo diario. Por defecto, nada caduca.**

- Los plazos son de la base (documentos y versiones) y de la organización (registros). Un valor por defecto borraría sin avisar los datos de quien actualiza.
- Un documento cuenta desde su última carga con contenido nuevo. Cambiar sus permisos no lo renueva: si no, editar alargaría el plazo sin querer.
- Usa la misma cola y el mismo borrado que las demás tareas. Al ser una revisión diaria, un plazo mal puesto se puede corregir antes de que actúe.
- Cada borrado queda en la actividad, con el identificador y el plazo, y `kronrag verify` avisa si algo vencido sigue ahí.

### ADR-24

**Los datos sensibles se buscan entre extraer y fragmentar, por su forma y su dígito de control.**

- Ahí se cubre todo de una vez: texto guardado, fragmentos, vectores y modelos. Al consultar ya sería tarde.
- Correo, RUT, tarjeta e IBAN. Con dígito de control se inventa poco, y no hace falta otro modelo ni dependencia.
- **Descartado por ahora:** nombres y direcciones. Exigen un modelo de lenguaje; irá como servicio opcional (T3-12). Presidio trae spaCy y sus modelos.
- El original se conserva tal cual: sin él no se podría cambiar de regla. Quien no pueda guardarlo, que lo limpie antes de cargarlo.
- Cambiar la regla no toca lo ya cargado hasta pedirlo: volver a procesar cuesta embeddings. La base avisa mientras tanto.
- Si lo ya publicado pasa a estar prohibido, deja de responder al procesarlo de nuevo.

### ADR-25

**Reordenar es opcional, posterior a la fusión y prescindible: si falla, responde la fusión y lo avisa.**

- Un modelo lee la pregunta junto a cada uno de los primeros candidatos y decide su orden. Se habla el protocolo `/rerank` de llama.cpp, vLLM, Jina y Cohere.
- **Recibe solo lo que la consulta ya podía ver.** Tras la llamada se vuelven a comprobar los permisos: podrían haber cambiado mientras tanto.
- `score` sigue siendo la nota de la fusión, y la del modelo va en `signals.rerank`: así una nota no cambia de escala según la configuración.
- Cuántos se reordenan va con la configuración publicada (ADR-19); el modelo, con la base. Lo no enviado queda detrás, en su orden.
- Bases con modelos distintos no se reordenan juntas: sus notas no se comparan.
- **Coste:** es lo más lento de una consulta. Nace apagado; cuánto mejora y cuánto tarda está en [evaluación](evaluacion.md#medido-con-modelos-reales).

### ADR-26

**La imagen trae un modelo de embeddings pequeño, `multilingual-e5-small`, que corre en el mismo proceso.**

- Con él se busca por significado desde el primer minuto, sin cuenta, red ni otro contenedor.
- Es una conexión más, con `builtin` en lugar de dirección. No es la opción por defecto: quien solo busca por palabras no paga su memoria.
- **Fijado por su huella** al construir la imagen y al cargarlo. Nada se descarga en marcha. Licencia MIT.
- Se ejecuta con ONNX Runtime en CPU, cuantizado a 8 bits. **Descartado:** PyTorch, que añade gigabytes, y descargarlo la primera vez, que rompe una instalación sin red.
- **ONNX Runtime envía datos de uso a Microsoft** en sus versiones oficiales. Aquí está apagado, en la imagen y en el código, antes de cargarlo. Una prueba lo vigila.
- **Límites:** lee hasta 512 tokens de cada fragmento, y otra CPU cambia los vectores en milésimas. bge-m3, mayor, [encuentra más](evaluacion.md#medido-con-modelos-reales).
- **Coste:** 140 MB más de descarga y 290 MB más en disco, la mitad del modelo y la mitad de ONNX Runtime y NumPy.

### ADR-27

**La calidad se mide de dos maneras: en cada cambio, con vectores grabados; a mano, con modelos reales.**

- **En la CI**, un conjunto propio de más de 200 preguntas y los vectores que dio el modelo incluido, guardados en el repositorio. Sin descargas, con el mismo resultado siempre. Si cambia un texto o la fragmentación, la prueba pide volver a grabarlos.
- **A mano**, `deploy/benchmark.py` sirve los modelos con llama.cpp y mide el mismo conjunto y SQAC, público y escrito en español. Todo fijado por huella.
- El que responde y el juez son de familias distintas (ADR-21).
- **Descartado:** los conjuntos traducidos del inglés, que miden también la traducción, y copiar SQAC aquí: su licencia, CC BY-SA 4.0, no es la de este repositorio.
- **Límite:** el conjunto propio lo escribió quien escribió el código. Vigila que nada empeore; para saber cómo irá con tus documentos, mide con los tuyos.

### ADR-28

**Trazas con OpenTelemetry, apagadas si no se dice adónde enviarlas y sin contenido.**

- Se encienden con `OTEL_EXPORTER_OTLP_ENDPOINT`. Se usan los nombres de variables de OpenTelemetry, que ya conoce quien opera uno.
- Un tramo por petición, otro por búsqueda con sus etapas, uno por llamada a un modelo, uno por sentencia de PostgreSQL y uno por trabajo. Si quien llama envía `traceparent`, su traza y la de KronRAG son la misma.
- **La ingestión es otra traza, enlazada a la de la carga:** puede empezar horas después.
- **Llevan identificadores, recuentos y tiempos.** Ni la pregunta, ni el texto, ni títulos, ni la sentencia SQL, ni el mensaje de un error. Una [prueba](../tests/test_tracing.py) los busca en los bytes que recibe el recolector.
- Los nombres son los de la convención de IA generativa **0.1.0**, que aún está en desarrollo. Cambiar de versión es un cambio que se anota.
- Salen por `core/net.py`, como todo. **Descartado:** el exportador oficial, que trae su propio cliente HTTP, y la instrumentación automática, que escribiría direcciones y sentencias enteras.
- **Límite:** un recolector caído pierde trazas. No frena ni rompe nada.

### ADR-29

**Los archivos originales van al volumen o a S3, con un cliente propio de cuatro operaciones.**

- Con S3, varias máquinas comparten los archivos y se puede separar la API de los workers. Sin él, nada cambia.
- Guardar, leer, borrar y listar, firmado con Signature V4. La firma se comprueba con los ejemplos que publica AWS. El recorrido entero se prueba además con versitygw, un servidor que no es nuestro.
- **Descartado:** el SDK de AWS. Trae su propia red y busca credenciales en direcciones que KronRAG bloquea siempre.
- **Consecuencia:** solo valen claves fijas. Los permisos que AWS da a la máquina o al pod no se usan.
- El archivo se sube antes de confirmar la versión, con la transacción abierta: así nunca queda una versión sin archivo. Un S3 lento alarga esa carga.
- `kronrag move-files` copia el volumen y no lo borra: volver atrás es quitar la variable.

### ADR-30

**Para Kubernetes se distribuye Kustomize, con la API y los workers por separado, y sin PostgreSQL ni S3.**

- Kustomize viene con `kubectl` y se lee como es. **Descartado:** Helm, que añade plantillas y otra herramienta para dos despliegues.
- Los pods no tienen disco: archivos en S3 y la clave maestra en un `Secret`. Cumplen el perfil `restricted`.
- La base de datos y el S3 los pone quien opera: sus copias y su disponibilidad son decisiones suyas.
- La prueba levanta k3s dentro de un contenedor: arranque y migración a la vez, workers a cero y a tres, y la pérdida de una API. Se ejecuta en cada cambio.

### ADR-31

**Un agente instala KronRAG con lo que da la imagen y sin permisos de administración.**

- `kronrag init` da [deploy/local](../deploy/local), `compose.yaml` y la [guía](agente.md): guiones, instrucciones e imagen son de la misma versión. **En tar y por la salida estándar:** montar la carpeta del proyecto pide `--user` en Linux, falla con Docker sin root y Git Bash cambia la ruta.
- Se copian al proyecto. Es la forma de [KronIAM](https://github.com/Blandskron/KronIAM/tree/main/deploy/local): quien conoce una conoce la otra.
- **El alta va por la API pública**, desde dentro del contenedor: el equipo solo necesita Docker.
- **La contraseña de la cuenta es al azar y nadie la ve.** La persona pone la suya. El agente se queda con una clave de esa base, que no administra.
- **Descartado:** guardar una clave de administración para repetir el alta. Repetirla solo comprueba que lo que hay funciona; una segunda aplicación se añade en la consola.
- **La red `apps` solo tiene KronRAG:** en la de siempre, el servicio `db` de la aplicación y el nuestro responderían al mismo nombre.
- El [motor declarativo](#adr-41) hace ahora el alta; `preparar.py` queda como un adaptador del kit anterior.

### ADR-32

**El orden de las cargas lo dice la aplicación, con un número suyo, y una carga con versión dice el estado entero.**

- `source_version` solo se compara: menor llega tarde, igual es la misma. Las fechas de llegada no sirven, porque un reintento viejo llega después. Es lo que hace [Elasticsearch con sus versiones externas](https://www.elastic.co/docs/api/doc/elasticsearch/operation/operation-index).
- **Obliga a enviar `attributes` y `allowed_principals`.** Conservar lo que no se dice ([ADR-14](#adr-14)) no vale aquí: si la versión 4 llega antes que la 3 y calla los permisos que puso la 3, el documento quedaría abierto.
- **Una baja deja una marca,** con la huella SHA-256 del `external_id` y no su texto. Un identificador fácil de adivinar se puede comprobar contra ella. No caduca: se va con la base o con una carga más nueva.
- **Sin versión no se puede pisar lo que la tiene.** Un olvido en un solo sitio desharía el orden de los demás.
- **Descartado:** una versión por campo, que admitiría cargas parciales en cualquier orden, a cambio de un estado difícil de explicar; y rechazar por fecha de modificación, que depende de relojes distintos.

### ADR-33

**Una base por cliente, con propiedad de una clave gestora y un identificador externo inmutable.**

- `bases:manage` sin `admin` deriva sus bases de la clave que las creó, incluso si tiene otros alcances. El propietario sigue pudiendo administrar todas las bases de la organización; la clave gestora no puede cambiar configuración ni crear otras claves.
- El identificador de la base es único dentro de la organización. La creación se serializa por organización: repetir `external_id` devuelve la fila existente sin modificarla, incluso con reintentos concurrentes. Otra clave no recibe una base ajena.
- Listar bases o claves va por `limit` y `offset`; se cuentan las filas autorizadas. Los recuentos de documentos, índices y fragmentos se reúnen por página, sin una consulta por base.
- Las bases existentes no cambian de propietario al migrar. Revocar una clave no destruye las bases que creó: sus datos quedan bajo control del administrador.
- [Pruebas](../tests/test_bases.py) de propiedad, reintentos concurrentes y paginación de 1000 bases.

### ADR-34

**Actualizar metadatos por lote en la misma base.**

- El PATCH exige `documents:write`, comprueba la base y selecciona solo los documentos de esa
  organización y base. Un identificador ausente cancela el lote completo.
- Se bloquean las filas en orden de identificador interno en una única transacción.
  Solo se cambian los atributos y permisos indicados, sin tocar el índice ni las versiones.
- Se registra `document.update` por documento en la misma transacción, sin valores ni identificadores
  externos en la auditoría. Comparte la semántica de edición directa del PATCH individual.
- [Pruebas](../tests/test_document_batch.py) de 1000 documentos, atomicidad, aislamiento,
  auditoría y búsqueda inmediata.

### ADR-35

**Requisitos de aceptación de la 1.0.0 confirmados.**

El 29-12-2026 el propietario confirmó P-04: los catorce requisitos y sus umbrales del
[roadmap](../ROADMAP.md#requisitos-obligatorios-de-la-100) son obligatorios. No se rebajan para
aceptar una medición. El modelo incluido se mide por separado en tres conjuntos controlados,
con ajuste y prueba separados por documento; se informa el resultado real, también si no llega
al objetivo, y los experimentos posteriores no ajustan parámetros en el corte de prueba.

### ADR-36

**La suficiencia de evidencia no sale de la nota de fusión.** La respuesta de búsqueda y contexto
expone `sufficient`, `insufficient` o `unknown`, sin cambiar la recuperación ni el comportamiento
generativo. Una búsqueda completa sin pasajes es insuficiente. Un umbral administrado solo
se usa con la señal y huella del índice, conexión, modelo y configuración que se calibraron;
resultados incompletos o sin calibración no se hacen pasar por certeza.
La [primera medición](evaluacion.md#primera-calibración-29-12-2026) no alcanza R7 con el modelo
incluido: no se activa umbral de fábrica, y T6-24 queda como gate de la 1.0.0.


### ADR-37

**El reordenador mide relevancia; no sustituye una prueba de que la pregunta se puede contestar.**

La [calibración real](evaluacion.md#calibración-con-reordenador-real-29-12-2026)
de bge-reranker-v2-m3 cumple Recall@10 en prueba, pero no R7 en ninguno de los tres conjuntos
y añade varios segundos por consulta en CPU. No se habilita de fábrica. La siguiente
medición buscará una señal explícita de contestabilidad con nueva prueba reservada;
no se rebaja R7 ni se reutilizan sus respuestas para ajustar. Se conserva ADR-36.
El [ensayo de contestabilidad con Granite](evaluacion.md#resultado-del-protocolo-de-contestabilidad-pr-52)
también falla en los tres nuevos cortes (0% detección con umbral elegido en ajuste),
con p95 total de 12,8–19,9 s en CPU. No se adopta el verificador ni se cambia la
política. Siguiente ensayo con una señal de respuesta nula extractiva, pesos
verificados y un nuevo conjunto reservado; sin reutilizar las pruebas ni bajar
umbrales. El [ensayo extractivo](evaluacion.md#resultado-de-contestabilidad-extractiva-pr-56)
tampoco supera R7: detecta 100%, 95% y 35% con falsos rechazos del 15%, 10%
y 0%, respectivamente. Aunque el p95 total es 0,52–0,94 s en corpus pequeño,
no cumple ambos requisitos por dominio ni se adopta como política ni modelo
de imagen. Una futura señal debe evaluar suficiencia de la cita y
correspondencia pregunta-entidad con nuevo conjunto reservado. La [verificación
NLI de una proposición](evaluacion.md#resultado-de-verificación-nli-pr-62)
combinada con el lector cumple en comercial (85 % detección, 0 % FR), pero
no en empresa (75 %/5 %) ni cursos (60 %/0 %); cuatro desconocidos y p95
4,74–7,94 s. No se adopta una política específica por dominio elegida sobre
el conjunto de prueba. Se mantiene ADR-36 y el estado unknown; T6-24 sigue abierta.

### ADR-38

**Separar leer caracteres de reconstruir filas y columnas.**

La [comparación de OCR](evaluacion.md#comparación-de-ocr-29-12-2026) de 40 páginas
demuestra que Tesseract es ligero y exacto con el patrón nítido, pero no entrega
celdas; Docling estructura las tablas, con coste y errores de lectura mayores.
No se elige todavía un extractor de producción: ninguna opción satisface R8.
Se conserva OCR opcional y se medirá una combinación con detección estructural
en un patrón independiente, con revisión de licencias de los artefactos concretos.
La [segunda comparación independiente](evaluacion.md#segunda-comparación-de-ocr-y-estructura-29-12-2026)
confirma que ningún candidato cumple ambas condiciones: Docling con preset EasyOCR
tiene CER global 4,9195 %, pero forma 15/16, y su CER de tablas es 5,4047 %.
Tesseract con geometría recupera 8/8 cuadrículas, no las otras ocho tablas.
La [tercera prueba](evaluacion.md#resultado-del-tercer-patrón-ocr-30-12-2026)
reduce CER de tablas a 1,0095 % con OCR por regiones pero solo conserva 10/16
formas y falla en columnas. Docling EasyOCR conserva 14/16 formas, CER de
las tablas 9,7651 %. No se cambia el extractor; separar detección de layout
y estructura de la lectura de cada región en un cuarto patrón independiente.
La [cuarta prueba](evaluacion.md#resultado-del-cuarto-patrón-ocr-30-12-2026)
no satisface R8: el candidato combinado rechaza siete páginas por geometría
incompleta, CER global 16,3515 % y forma 10/16. Docling Tesseract sí cumple
CER simple y columnas, no tablas. No se activa ningún candidato.
Evaluar un detector de tablas distinto con una nueva hipótesis y corpus
independiente, sin cambiar los requisitos ni ajustar con la prueba vista.
No elegir modelo o redistribuir pesos sin comprobar las licencias concretas.
El preset Tesseract de Docling se verificó con 40 llamadas CLI spa en cada
comparación; pierde la forma en nueve tablas de la segunda y seis de la
tercera. Se mantienen los umbrales. T3-14, T3-07 y T3-15 siguen abiertas;
no se añade peso a la imagen base.
La [quinta comparación](evaluacion.md#resultado-del-quinto-patrón-ocr-30-12-2026)
de Docling EasyOCR y PP-StructureV3 tampoco cumple R8. Docling tiene
CER ≤ 5 % en las tres clases, forma 13/16; Paddle consigue CER de
columnas 0,3526 % pero CER de tablas 15,9257 %, forma 11/16 y 39/40
páginas procesadas. El límite del detector permite completar el ensayo
sin superar 8 GiB, no corrige las tablas. Se mantiene OCR opcional sin
extractor seleccionado; no combinar ganadores a posteriori. Reabrir
investigación solo con hipótesis materialmente nueva y corpus no visto.

### ADR-39

**Cola justa por base, sin interrumpir trabajos concedidos.**

- Los candidatos elegibles se ordenan por cantidad de arrendamientos vigentes de su
  organización y base, después por el último turno concedido (primero los no atendidos),
  y finalmente por hora de elegibilidad e ID. Los trabajos sin base tienen un turno por
  organización. No se recorre el historial de trabajos terminados para conocer el turno.
- Una tabla `job_dispatch` guarda únicamente el último turno de cada base y del
  mantenimiento por organización. Un cerrojo de transacción PostgreSQL serializa la
  decisión; `FOR UPDATE OF job SKIP LOCKED` evita disputar una fila bloqueada. Se libera
  antes de ejecutar, y los workers siguen procesando en paralelo. Los vencidos se pueden
  reclamar con un nuevo arrendamiento. La migración 0009 no modifica los trabajos existentes.
- Cancelar es transaccional, solo de trabajos en cola; bloquea la misma fila que el
  worker reclama y conserva lo publicado. El mantenimiento obligatorio permanece en cola.
  Los cambios relacionados y su auditoría se escriben en la misma transacción.
- [Pruebas](../tests/test_jobs.py): 1000 trabajos en una base, dos workers, llegada de
  un documento real en otra, turno cuando se libera uno; carrera de cancelación y
  permisos; reintento; protección del índice activo; histograma sin identificadores.
- Se medirá el coste del despacho en la prueba de carga T5-07. No se promete una
  latencia máxima de cola ni se expropia a un worker que ya tomó un trabajo.

### ADR-40

**Cuotas configurables, compartidas por los procesos de API, sobre recursos lógicos.**

- Política opcional por clave y por base. La ventana de consultas y cargas se
  guarda en PostgreSQL por recurso y operación, sin contenido de peticiones.
  Tanto la clave como cada base de la consulta deben tener cupo; cualquier
  rechazo revierte los demás consumos de esa admisión. La API responde 429
  con `Retry-After` y código estable.
- Las admisiones comparten un cerrojo de política y solo las cuotas configuradas
  serializan la contabilidad de ritmo o capacidad, por recurso y en orden fijo.
  El cambio administrativo espera a las admisiones anteriores. No se usa un
  contador distribuido en memoria ni se retiene el cerrojo durante la llamada al
  modelo. Las cuotas no conceden permisos.
- La capacidad usa recuentos de documentos y suma de tamaños de las versiones
  retenidas en la misma transacción en que se admite una versión nueva.
  Los cerrojos se obtienen antes de bloquear el documento y antes de guardar su
  original. Se atribuyen los documentos y versiones nuevos a su clave real, sin
  inferir atribución histórica. Las bajas liberan cupo sin un contador a corregir;
  no se pretende medir el tamaño físico de PostgreSQL o S3.
- [Contrato](integrar.md#cuotas-y-ritmo) y [pruebas](../tests/test_quotas.py)
  con dos procesos HTTP separados, la misma base PostgreSQL, rechazo y
  `Retry-After`, límites compartidos, deduplicación y aislamiento.

### ADR-41

**El plan declarativo usa el contrato REST, con configuración sin secretos.**

- `kronrag apply` lee JSON versionado y resuelve conexiones y bases por nombre.
  Solo modifica campos de base declarados; una conexión inmutable divergente se
  registra con otro nombre elegido por quien administra. Se prueban embeddings
  nuevos o que aún no tengan dimensión. Plan antes de cualquier mutación y
  `--yes` explícito antes de ejecutar.
- La clave de aplicación tiene identificador externo único por organización,
  incluso si dos altas coinciden. Alcances y bases explícitos. La migración 0011
  no asigna identificadores a claves anteriores. Una clave homónima no gestionada,
  revocada o con contrato distinto detiene el plan, en vez de reemplazarla.
- La CLI abre su conexión de administración desde `core.net.operator_client`: destino
  explícito del operador, HTTPS remoto, sin proxies ni redirecciones automáticas.
  La política de IP fijada del servidor para proveedores, fuentes e identidad no cambia.
- Los secretos de proveedor se resuelven desde variables de entorno; el secreto
  nuevo de aplicación se escribe inmediatamente en un archivo privado separado.
  No se guardan claves de administración ni se recuperan secretos existentes.
  Si se corta entre dar de alta una clave y guardar el secreto, no se duplica al repetir.
- Los cambios son llamadas REST ordenadas, no una transacción global; repetir
  converge sin borrar recursos omitidos ni iniciar reindexación automáticamente.
  El arranque inicial del kit usa el mismo motor con una sesión de la cuenta recién
  creada y mantiene la salida privada `app.env`; el guion legado es un adaptador.
- [Contrato de uso](agente.md#configuración-declarativa-varios-recursos) y
  [pruebas](../tests/test_apply.py): plan sin escrituras, dos aplicaciones,
  una revisión de búsqueda al cambiarla, casos de conflicto y secreto separado.


### ADR-42

**Transición hacia BM25 de bloques binarios, sin cambiar el contrato aún.**

- La [tercera comparación T5-10](operacion.md#comparación-de-alternativas-bm25-t5-10) mostró el potencial de calcular las aportaciones con NumPy sobre bloques autorizados en SQL. El IDF y la media deben seguir siendo exclusivamente visibles (ADR-06); no se cachean resultados ni ACL.
- El UUID sigue siendo la identidad y el desempate. El número int64 de fragmento es interno y no cambia durante su vida; los números pueden ser dispersos, por lo que el algoritmo debe acotar memoria por número de ocurrencias, no por máximo ID.
- PostgreSQL conserva la fuente de verdad (ADR-04). El estado por organización/índice/documento y los bloques son derivados. La migración los reconstruye, las modificaciones los invalidan y eliminan en la misma transacción, la publicación los recompone; los borrados en cascada no dejan bloques. Si hay un documento visible sin estado listo, la ruta nueva deberá usar la consulta exacta de ADR-06.
- El motor candidato se habilita en develop tras comprobar permisos, invalidación y ranking en CI; no implica aceptación de rendimiento, publicación ni cambio de R10/T5-10.

- El motor vectorizado del producto lee estadísticas y bloques en una transacción de ranking REPEATABLE READ READ ONLY; comprueba el ámbito y los permisos en SQL incluso al resolver los números a UUID. La carga de texto se hace en una transacción nueva antes de entregarlo o enviarlo al reordenador. No se llama a modelos en la transacción de ranking. Las pruebas incluyen revocación concurrente.
- Se limita a un millón de ocurrencias y cien mil candidatos al desempate por consulta, con compresión de IDs dispersos y ventana densa únicamente si está acotada por el número de ocurrencias. Ante estado visible sucio, ausente, datos inválidos o exceso de esos límites vuelve a la consulta exacta, sin truncar resultados ni relajar permisos. La medición a escala debe determinar si estos límites son prácticos.

- El perfil transaccional de ambos corpus confirma que la consulta de bloques domina; ni desmaterializar ni el join directo mejoran, y CLUSTER no justifica bloqueo de producción. Se conserva la consulta actual. Siguiente candidato: reducir amplificación SQL con segmentos derivados, estadísticas y bloques filtrados por autorización previa en la misma instantánea, invalidación, límites y fallback. T5-10/R10 siguen abiertos; no se modifica el gate. [Resultados](operacion.md#perfil-transaccional-pr-50-30-12-2026-utc).
- El [ensayo de segmentos](operacion.md#resultados-de-segmentos-pr-58-30-12-2026-utc) mejora ambos corpus, pero a diez clientes p95 común 403/509 ms sin API no cumple T5-10. No se adopta ni su invalidación global ni su esquema. Una nueva variante debe mantener permisos, exactitud e invalidación antes de volver a medir R10.
- Ensayo aislado siguiente (T5-10, [guion](../deploy/segment_bm25.py)): comparar lectura de bloques completos, manifiesto frío y manifiesto con reutilización de bytes. La autorización de todos los miembros y las estadísticas se calculan de nuevo por consulta; solo se reutiliza un bloque cuya huella SHA-256 y frecuencia hayan sido leídas del manifiesto autorizado en la misma instantánea. Las claves incluyen organización e índice (sin texto ni consulta); los segmentos parciales se leen por documento y los estados sucios no usan el manifiesto. El almacén efímero se acota a 64 MiB de carga útil y 8192 entradas, con expulsión LRU. No se introduce caché de ACL ni de resultados, persistencia ni cambios de producto. La invalidación global y la memoria residual son límites del ensayo; no se adopta el diseño si no se demuestra equivalencia, revocación y mejora de latencia. El ensayo no mide la API ni permite cerrar R10.
- [Resultado del manifiesto](operacion.md#resultados-de-manifiestos-pr-64-30-12-2026-utc): 2400 consultas equivalentes y cero fallos, pero p95 común caliente de 294/539 ms a diez clientes, incluso con todos los hits. El almacenamiento derivado y el coste de la recomposición no justifican activar la variante; se mantiene el motor del producto y la regla de no cachear permisos/resultados. T5-10/R10 pendientes.
