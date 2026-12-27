# Registro de cambios

Sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y [versionado semántico](https://semver.org/lang/es/). Hasta la 1.0, una versión menor puede traer cambios incompatibles, que se anotan aquí.

## Sin publicar

### Añadido

- **`kronrag init`**: la imagen da la carpeta que se copia a un proyecto, con los guiones y la guía de su misma versión. Ya no hay que descargar archivos sueltos.
- **`kronrag load`** deja una base con lo que hay en una carpeta, por la API: sube lo nuevo y lo cambiado, conserva permisos y atributos, y falla si algo falló. Con `--delete`, borra lo que ya no está. En el [kit](deploy/local), `kronrag.sh cargar docs`.

### Corregido

- Los trabajos que vencen a la misma hora se procesan por orden de llegada, y no en cualquiera.

## 0.2.0

**Al actualizar desde la 0.1.0:** haz una copia; las migraciones se aplican al arrancar y no se deshacen. Descarga también el `compose.yaml` nuevo. Reindexa las bases con códigos (RUT, contratos, SKU) para encontrarlos sin separadores. Nada más cambia hasta que lo configures: ni modelo incluido, ni reordenado, ni plazos.

### Añadido

- **Guía para agentes de código** ([docs/agente.md](docs/agente.md)), [llms.txt](llms.txt) y un [kit](deploy/local) que se copia al proyecto: arranca KronRAG, crea la base y una clave limitada a ella, y escribe `app.env`. Repetirlo no duplica nada.
- `compose.yaml` tiene una red `apps` para tus aplicaciones en Docker, donde no está la base de datos.
- Los logotipos de KronRAG y de BLANDSKRON, en la consola, el README y la página del proyecto.
- **Medir respuestas:** fidelidad, citas exactas, relevancia, cobertura y si calla cuando debe, con un modelo juez que cada ejecución pone a prueba. Las preguntas admiten `facts` y `answerable`.
- Los códigos (RUT, contratos, SKU, facturas) se encuentran aunque se escriban sin puntos, guiones o barras, o solo por su número. Lo ya indexado sigue igual hasta **reindexar**.
- Cada pasaje de `/context` y `/answers` lleva su `score`.
- Métricas `kronrag_retrieval_seconds{stage="total"}` y `kronrag_retrieval_results`.
- **Quién pregunta:** una base puede exigir el token de la persona, comprobado con KronIAM. Sus principales salen de él y la aplicación no puede afirmarlos.
- **Datos sensibles:** correos, RUT, tarjetas e IBAN se avisan, se enmascaran o hacen rechazar el documento, antes de indexar. [Qué encuentra y qué no](docs/seguridad.md#datos-sensibles).
- **Plazos** para documentos, versiones sustituidas y registros, con una revisión diaria. Sin configurarlos, nada caduca. `kronrag verify` avisa de lo vencido.
- `KRONRAG_PRIVATE_IDENTITIES`, para un KronIAM en tu red.
- **Modelo de embeddings incluido** en la imagen, `multilingual-e5-small`: buscar por significado sin cuenta, red ni otro servicio. La imagen crece 140 MB al descargarla y 290 MB en disco.
- **Reordenar** los primeros resultados con un modelo que hable `/rerank`. Apagado por defecto. Si falla o tarda más de `KRONRAG_RERANK_TIMEOUT`, se responde sin él y se avisa.
- **Trazas de OpenTelemetry**, desde tu aplicación hasta cada sentencia de PostgreSQL, sin la pregunta ni el texto. Apagadas si no se pone `OTEL_EXPORTER_OTLP_ENDPOINT`.
- **Archivos originales en S3** en lugar del volumen, y `kronrag move-files` para copiarlos. Probado con [versitygw](tests/test_s3.py); con Amazon S3, no.
- **Alertas de Prometheus y panel de Grafana** en [deploy/observability](deploy/observability).
- **Ensayo de copia y recuperación** con [deploy/recovery.py](deploy/recovery.py), con los archivos en el volumen o en S3, y sus [tiempos](docs/operacion.md#copia-de-seguridad).
- **Kubernetes**: [deploy/kubernetes](deploy/kubernetes), con la API y los workers por separado. Se [prueba](tests/test_kubernetes.py) en cada cambio con un clúster efímero de una máquina.
- `compose.yaml` admite el token de métricas, S3 y las trazas desde `.env`.
- **Medido con modelos reales**, en español: [resultados](docs/evaluacion.md#medido-con-modelos-reales), repetibles con `deploy/benchmark.py`. La CI vigila además un conjunto propio de más de 200 preguntas.

### Corregido

- **Al pasar de 10.000 fragmentos con un modelo de embeddings, dos workers construían a la vez el índice aproximado** y PostgreSQL los daba por interbloqueados. No se perdían documentos, pero la carga se arrastraba, los registros se llenaban de errores y la búsqueda seguía siendo exacta, más lenta. Afecta a la 0.1.0. Al actualizar, el índice se construye con la siguiente carga o al reindexar.
- Dos fragmentos con la misma puntuación por palabras podían salir en distinto orden de una consulta a otra. Ahora la misma consulta da siempre lo mismo.
- El primer fallo de un trabajo o de un modelo no se veía crecer en Prometheus: sus contadores nacían ya en 1. Ahora empiezan en cero.
- En Windows, cargar varios documentos a la vez podía rechazar alguno por una ruta que era correcta.

### Seguridad

- Un error de la base de datos ya no escribe en los registros valores de la sentencia, que podían ser texto de documentos o consultas.

## 0.1.0

Primera versión, con imagen en [Docker Hub](https://hub.docker.com/r/blandskron/kronrag).

### Añadido

- Bases de conocimiento con documentos en PDF, Word, Excel, PowerPoint, texto, Markdown, HTML, CSV, JSON y XML, o desde una página web.
- Procesamiento en segundo plano, con reintentos, versiones, detección de duplicados y reindexación sin parar de responder.
- Fragmentación por estructura, recursiva y fija, con posición exacta, página y sección.
- Búsqueda semántica, léxica (BM25) e híbrida, con filtros y permisos por documento.
- Contexto para tu propio modelo y respuestas con citas comprobadas, también en streaming.
- Modelos compatibles con la API de OpenAI. Funciona sin ninguno.
- Consola, claves de API con alcances, auditoría, métricas de Prometheus y `kronrag evaluate`.
- Evaluación en la plataforma: conjuntos de preguntas con versión, ejecuciones y comparación pregunta a pregunta, por API y en la consola.
- La configuración de búsqueda tiene versiones: se publica desde la consola o la API, se vuelve atrás sin reindexar, y cada consulta dice cuál usó.
- `kronrag evaluate` compara con un informe anterior y falla si la recuperación empeora.
- Imagen sin privilegios y Compose con PostgreSQL y pgvector.
