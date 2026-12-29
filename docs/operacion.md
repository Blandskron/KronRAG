# Instalar y operar

## Instalar

Necesitas [Docker](https://docs.docker.com/get-started/get-docker/) con Compose, 2 núcleos y 4 GB de memoria. Los pasos están en el [README](../README.md#a-mano).

- La contraseña de `KRONRAG_DB_PASSWORD`, solo con letras y números, porque va dentro de una dirección: `openssl rand -hex 24`.
- ¿Caducó el código para crear tu cuenta? `docker compose exec kronrag kronrag setup-code`.
- Compose descarga la versión que fija `compose.yaml`; si no está publicada, la construye. Para usar tu código, añade `--build`.
- **Varias instalaciones en un equipo:** cada una, con su `COMPOSE_PROJECT_NAME` y su `KRONRAG_PORT` en `.env`. El [kit para agentes](../deploy/local) lo hace solo.
- **Tu aplicación, en otro Compose:** únela a la red `<proyecto>_apps` y llama a `http://kronrag:8060`. En esa red no está la base de datos.

### La imagen

| Etiqueta | Para qué |
|---|---|
| Un número, como `0.3.0` | Instalar. No se sobrescribe |
| `latest` | Probar. Es la última versión publicada |

Las dos sirven para `linux/amd64` y `linux/arm64`. Las que acaban en `-amd64` y `-arm64` son sus piezas.

- Corre sin privilegios, con el usuario `10001`, y admite el sistema de archivos en solo lectura.
- No lleva claves ni contraseñas: cada instalación genera las suyas en `/data`.
- Se publica exactamente la que pasó las pruebas, con la procedencia firmada: `gh attestation verify oci://docker.io/blandskron/kronrag:<versión> --owner Blandskron`.

## Conectar modelos

Se hace en la consola, en **Modelos**. Vale cualquier servicio con la API de OpenAI:

| Servicio | Dirección | Ejemplo de modelo de embeddings |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | `text-embedding-3-small` |
| Azure OpenAI | `https://<recurso>.openai.azure.com/openai/v1` | El nombre de tu despliegue |
| Ollama en otro contenedor | `http://ollama:11434/v1` | `bge-m3` |
| Ollama en tu equipo | `http://host.docker.internal:11434/v1` | `bge-m3` |

**Sin conectar nada:** en **Modelos**, pulsa **Usar el modelo incluido**. Es `multilingual-e5-small`, viene en la imagen y calcula los embeddings ahí mismo, sin red ni cuenta. Es pequeño y solo lee unos 1500 caracteres de cada fragmento: para más calidad, conecta otro. [Cuánto se nota](evaluacion.md#medido-con-modelos-reales).

Un modelo en tu red necesita permiso en `KRONRAG_PRIVATE_PROVIDERS`. Compose ya autoriza los dos de Ollama, y puede levantarlo:

```bash
docker compose --profile ollama up -d --wait
docker compose exec ollama ollama pull bge-m3
```

**Probado con modelos reales** servidos por llama.cpp. OpenAI, Azure OpenAI, Ollama, vLLM y LM Studio hablan el mismo protocolo, pero con ellos no se ha probado.

Algunos modelos piden un prefijo. En E5, `query: ` y `passage: `. Míralo en su ficha y ponlo en **Opciones de embeddings**.

**Reordenar.** Un tercer tipo de modelo lee la pregunta con los primeros resultados y decide cuál va antes. Necesita un servicio con `/rerank`, como llama.cpp o vLLM: Ollama no lo tiene. Conéctalo con el uso **Reordenar**, elígelo en la base y di en **Búsqueda** cuántos reordena; con 0 está apagado. Recibe el texto de esos fragmentos y alarga cada consulta: **mide antes de encenderlo**. Si falla o tarda más de `KRONRAG_RERANK_TIMEOUT`, se responde sin reordenar y `warnings` lo dice.

## Configuración

| Variable | Por defecto | Para qué |
|---|---|---|
| `KRONRAG_DATABASE_URL` | — | PostgreSQL con pgvector 0.8 o posterior. Probado con PostgreSQL 18. Obligatoria |
| `KRONRAG_PUBLIC_URL` | `http://localhost:8060` | Dirección de la consola. Con `https://`, las cookies exigen cifrado |
| `KRONRAG_DATA_DIR` | `/data` en la imagen | Archivos originales y clave maestra |
| `KRONRAG_MASTER_KEY_FILE` | `<datos>/master.key` | Clave maestra en otro sitio, como un secreto de Docker |
| `KRONRAG_ROLE` | `all` | `all`, `api` o `worker` |
| `KRONRAG_WORKERS` | `2` | Documentos que se procesan a la vez |
| `KRONRAG_HOST`, `KRONRAG_PORT` | `0.0.0.0` en la imagen, `8060` | Dónde escucha |
| `KRONRAG_PRIVATE_PROVIDERS` | — | Modelos en tu red: `ollama:11434,10.0.0.5` |
| `KRONRAG_PRIVATE_SOURCES` | — | Sitios de tu red de los que se puede cargar una página |
| `KRONRAG_PRIVATE_IDENTITIES` | — | KronIAM en tu red: `kroniam:8000`. Solo ahí se admite `http://` |
| `KRONRAG_MAX_UPLOAD_MB` | `50` | Tamaño de un archivo |
| `KRONRAG_MAX_DOCUMENT_CHARS` | `20000000` | Texto de un documento |
| `KRONRAG_EXTRACTION_TIMEOUT`, `KRONRAG_EXTRACTION_MEMORY_MB` | `120`, `1024` | Límites de la extracción |
| `KRONRAG_PROVIDER_TIMEOUT` | `60` | Segundos que se espera a un modelo |
| `KRONRAG_RERANK_TIMEOUT` | `10` | Segundos que una consulta espera a que se reordene |
| `KRONRAG_MODELS_DIR` | `/opt/models` en la imagen | Dónde está el modelo incluido |
| `KRONRAG_JOB_ATTEMPTS`, `KRONRAG_JOB_LEASE` | `5`, `60` | Intentos de un trabajo y segundos hasta darlo por perdido |
| `KRONRAG_HNSW_THRESHOLD` | `10000` | Fragmentos desde los que la búsqueda pasa a ser aproximada |
| `KRONRAG_SESSION_HOURS` | `12` | Duración de una sesión |
| `KRONRAG_S3_BUCKET` | — | Contenedor de S3 para los originales. Sin él, van al volumen |
| `KRONRAG_S3_ENDPOINT`, `KRONRAG_S3_REGION` | La de AWS, `us-east-1` | Dirección de otro servicio compatible, y la región |
| `KRONRAG_S3_ACCESS_KEY_ID`, `KRONRAG_S3_SECRET_ACCESS_KEY` | — | Con permiso para guardar, leer, borrar y listar |
| `KRONRAG_S3_PREFIX` | — | Carpeta dentro del contenedor |
| `KRONRAG_METRICS_TOKEN` | — | Sin él, `/metrics` no existe |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | — | Adónde se envían las [trazas](#trazas). Sin ella, no hay |
| `OTEL_EXPORTER_OTLP_HEADERS` | — | Cabeceras para el recolector: `nombre=valor`, separadas por comas |
| `KRONRAG_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` o `ERROR` |

**Tu propio PostgreSQL:** crear la extensión `vector` exige un superusuario. Si tu usuario no lo es, que un administrador ejecute antes `CREATE EXTENSION vector; CREATE EXTENSION unaccent;`.

## Copia de seguridad

Hacen falta **las dos partes**: la base de datos y el volumen. Sin la clave maestra, que está en el volumen, las credenciales de los modelos no se pueden leer.

```bash
docker compose stop kronrag
docker compose exec -T db pg_dump -U kronrag -Fc kronrag > kronrag.dump
docker compose run --rm --no-deps -T --entrypoint tar kronrag -C /data -cf - . > datos.tar
docker compose start kronrag
```

En PowerShell, `>` estropea los binarios. Usa `cmd /c "… > archivo"`.

**Restaurar**, en una instalación nueva y vacía:

```bash
docker compose up -d --wait db
docker compose run --rm --no-deps -T --entrypoint tar kronrag -C /data -xf - < datos.tar
docker compose exec -T db pg_restore -U kronrag -d kronrag --exit-on-error < kronrag.dump
docker compose up -d --wait
docker compose exec kronrag kronrag verify
```

Una [prueba](../tests/test_image.py) hace exactamente esto, con otra contraseña y otros volúmenes, y comprueba que la búsqueda da lo mismo.

**Con los archivos en S3**, estas órdenes copian la base de datos y la clave maestra, **no los originales**. Protege el contenedor donde esté, con sus versiones activadas al menos tanto tiempo como guardes las copias: borrar un documento borra su archivo, y una copia anterior lo seguiría esperando. `kronrag verify` dice qué archivos faltan; lo demás sigue respondiendo, porque el texto está en la base de datos.

**Cuánto tarda**, con 12 000 fragmentos de 768 dimensiones (13 MB de copia de la base de datos), en segundos:

| | Archivos en el volumen | Archivos en S3 |
|---|---|---|
| Copiar, con KronRAG parado | 20 | 10 |
| Recuperar en una instalación vacía | 48 | 33 |
| De eso, la base de datos con sus índices | 25 | 21 |

Una sola medición en un portátil con Windows y Docker Desktop, con otras tareas en marcha: sirve de orden de magnitud. Al restaurar se reconstruye el índice vectorial, que crece con los fragmentos. Mide lo tuyo antes de prometer un plazo: `uv run python deploy/recovery.py kronrag:local 300`, con `--s3` para S3. Después de recuperar, 40 de 40 consultas encontraron su fragmento en primer lugar.

### Cuánto guardar las copias

**Una copia conserva lo que borres después de hacerla**, y KronRAG no puede limpiarla. Su plazo es el tuyo: si prometes borrar un dato en 90 días y guardas copias 30, tarda 120 en desaparecer del todo. Escríbelo donde declares tus plazos.

- **Recomendado: 30 días.** Bórralas con la regla de caducidad de donde las guardes.
- Al restaurar, vuelve lo que había. Lo vencido se borra solo el primer día; lo que borraste a mano, **no**: repítelo.

## Actualizar

Haz una copia y lee el [registro de cambios](../CHANGELOG.md): alguna versión pide reindexar. Después, `git pull` y `docker compose up -d --wait`: las migraciones se aplican al arrancar. Volver atrás es restaurar la copia.

**Con el kit**, desde la raíz del proyecto: `docker run --rm --pull always blandskron/kronrag init | tar -xf -` y `sh kronrag/kronrag.sh`. Sobrescribe `compose.yaml`, los guiones y la guía. No toca `.env`, `app.env` ni `compose.override.yaml`.

### Comprobado con la imagen publicada

El 28 de diciembre de 2026, siguiendo la [guía para agentes](agente.md) desde un proyecto vacío con [check_guide.py](../deploy/check_guide.py), que ejecuta las órdenes escritas en ella. Imagen `blandskron/kronrag:0.3.0`, `sha256:887c82cd32c5bdc921e412a4fa33acca0b5e502c3f4dc2521d4aff6bb923b858`.

| Sistema | Guía completa | De la 0.2.0 a la 0.3.0 |
|---|---|---|
| Linux `amd64`: Debian 13 y Docker 29.10, en un contenedor aparte | Sí | Sí |
| Windows 11, PowerShell 5.1 y Docker Desktop 29.9 | Con dos salvedades | Sí, con la primera |
| Linux `amd64` y `arm64`, en los equipos de GitHub | Sí | Sí |
| macOS 15 con Intel y Colima, en los de GitHub | Sí | Sí |

- **Primera salvedad:** Docker Desktop tenía una cuenta caducada. La imagen, con esa misma huella, se pasó desde el otro motor, y `init` se ejecutó sin `--pull always`.
- **Segunda:** con la guía que trae la 0.3.0, cargar un texto por la API falla con `400` en Git Bash. Se probó con la corregida, que irá en la próxima versión.
- Al actualizar se conservan `.env`, `app.env`, los documentos con sus identificadores, permisos y atributos, los originales y los resultados con su puntuación. `kronrag verify` termina bien.
- Son cuatro documentos cortos. No dice nada de una instalación grande.

Repítelo con `python deploy/check_guide.py new` y `python deploy/check_guide.py upgrade`. El flujo [guide.yml](../.github/workflows/guide.yml) hace lo mismo en Linux y macOS. Con Docker Desktop para Mac y con Apple Silicon no se ha probado.

## Vigilar

- `/health/live`: el proceso responde. `/health/ready`: la base de datos y los workers también. Un modelo caído no cuenta: reiniciar no lo arregla.
- `/metrics`, con `Authorization: Bearer <KRONRAG_METRICS_TOKEN>`, en formato Prometheus. Con papeles separados, léelo de cada contenedor.
- **Alertas y panel**, listos para copiar, en [deploy/observability](../deploy/observability): seis reglas de Prometheus con sus pruebas y un panel de Grafana. Los umbrales son un punto de partida.
- Los registros son JSON, con `request_id` y, si hay trazas, `trace_id`. No llevan contenido, consultas ni credenciales.
- Los trabajos fallidos están en **Trabajos**, con su motivo, y se reintentan desde el documento.
  La cola concede turnos primero a la base con menos workers ocupados y, en igualdad,
  a la que lleva más tiempo sin recibir un turno. El mantenimiento de cada organización
  tiene su propio turno. Dentro de una base se conserva el orden de elegibilidad.
  Desde **Trabajos** o la [API](integrar.md#cancelar-un-trabajo-en-cola) se puede cancelar
  una carga, evaluación o reindexado aún en cola; no los borrados obligatorios ni lo
  que ya se está ejecutando.

### Trazas

Con `OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4318`, KronRAG envía trazas por OTLP sobre HTTP a cualquier recolector de OpenTelemetry. Se ve cuánto tarda cada etapa de una búsqueda, cada modelo y cada sentencia de PostgreSQL.

- **Para seguir una consulta desde tu aplicación,** envía la cabecera `traceparent`. Las bibliotecas de OpenTelemetry la ponen solas.
- La ingestión de un documento va en otra traza, enlazada a la petición que lo cargó.
- **No llevan contenido:** ni la pregunta, ni textos, ni títulos. Sí llevan identificadores, nombres de modelos y puntuaciones.
- Valen también `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` y, para guardar solo una parte, `OTEL_TRACES_SAMPLER`.

## Archivos en S3

Los originales pueden ir a Amazon S3 o a un servicio compatible en lugar del volumen. Hace falta para repartir KronRAG en varias máquinas.

1. Crea el contenedor y una clave que pueda guardar, leer, borrar y listar en él. Los permisos que AWS da a la máquina no se usan: tiene que ser una clave.
2. Para KronRAG y pon las variables `KRONRAG_S3_*`.
3. Copia lo que ya hay: `docker compose run --rm kronrag move-files`. Si se corta, repítela: sigue donde estaba.
4. Arranca y comprueba con `kronrag verify`.

El volumen no se borra: volver atrás es quitar `KRONRAG_S3_BUCKET`, aunque lo cargado después se quedará en S3. **La clave maestra sigue en el volumen.**

## Escalar

Separa los papeles: los contenedores que quieras con `KRONRAG_ROLE=api` y con `worker`. Comparten la base de datos, los archivos y **la misma clave maestra**. En una máquina basta el volumen; en varias, pon los archivos en S3 y la clave en `KRONRAG_MASTER_KEY_FILE`.

## Kubernetes

[deploy/kubernetes](../deploy/kubernetes) tiene la API y los workers por separado, sin disco propio. **PostgreSQL con pgvector y el S3 los pones tú.**

```bash
kubectl create namespace kronrag
openssl rand -hex 32 > master-key      # guárdala también fuera del clúster
kubectl -n kronrag create secret generic kronrag \
  --from-file=master-key \
  --from-literal=database-url='postgresql://usuario:clave@servidor/kronrag' \
  --from-literal=s3-access-key-id='…' --from-literal=s3-secret-access-key='…'
```

Cambia la dirección y el contenedor en `kustomization.yaml`, y después:

```bash
kubectl -n kronrag apply -k deploy/kubernetes
kubectl -n kronrag exec deployment/kronrag-api -- kronrag setup-code
```

- Si escribes tus propios manifiestos, pon `enableServiceLinks: false`: con un servicio llamado `kronrag`, Kubernetes define `KRONRAG_PORT` y KronRAG no arranca.
- El `Service` se llama `kronrag`. La entrada con HTTPS depende de tu clúster y no viene.
- Los workers se escalan solos o a mano, sin tocar la API: `kubectl -n kronrag scale deployment/kronrag-worker --replicas=4`. `kronrag_jobs_waiting` cuenta los trabajos por estado;
  `kronrag_job_wait_seconds{kind="ingest"}` mide el tiempo elegible hasta tomar un turno
  (excluye la espera configurada para reintentos y el arrendamiento anterior). No hay
  etiquetas por cliente ni por base.
- Si ya tenías una instalación, usa **su** clave maestra: con otra, KronRAG no arranca.

## Si algo falla

| Pasa esto | Mira esto |
|---|---|
| Olvidaste la contraseña | `docker compose exec kronrag kronrag set-password tu@correo.com` |
| «Dirección no permitida» al conectar un modelo | Añade su nombre y puerto a `KRONRAG_PRIVATE_PROVIDERS` |
| Un PDF queda sin texto | Está escaneado. El OCR es la tarea T3-07 |
| «La clave maestra no es la de esta base de datos» | Recupera `master.key` de tu copia |
| `kronrag verify` dice que hay algo vencido sin borrar | ¿Hay un `worker` en marcha? Mira en **Trabajos** si falló «Borrar lo vencido» |
| Sospechas que algo no cuadra | `docker compose exec kronrag kronrag verify` |

## Cuotas de cliente

Los límites por clave y base se administran desde la [API](integrar.md#cuotas-y-ritmo).
Si una carga devuelve 429 por capacidad, revisa documentos y versiones retenidas o
cambia el límite; `Retry-After` no asegura que la capacidad se libere sola. Si es un
límite de ritmo, espera el intervalo indicado. No uses las cuotas de originales
como medida del disco y no confundas estos límites con los del proveedor de modelos.
Los 429 aparecen en las métricas HTTP por ruta y estado, sin etiquetas por cliente.

## Rendimiento medido

El 23 de diciembre de 2026, en un portátil con Intel Core i7-1165G7, Windows 11, Docker Desktop y PostgreSQL 18 con su configuración de fábrica. Datos **sintéticos**: fragmentos de 180 palabras y vectores de 768 dimensiones, con una décima parte de los documentos restringida. 40 consultas, de una en una. Mediana y p95, en milisegundos.

| Búsqueda | 5000 fragmentos | p95 | 20 000 fragmentos | p95 | Recall@10 |
|---|---|---|---|---|---|
| BM25, con palabras muy comunes | 91 | 178 | 233 | 396 | — |
| BM25, sin ellas | 10 | 13 | 20 | 31 | — |
| Vectorial exacta, sin identidad | 26 | 35 | 93 | 144 | 1.000 |
| Vectorial exacta, con identidad | 30 | 37 | 98 | 252 | 1.000 |
| Vectorial HNSW, sin identidad | 9 | 12 | 12 | 15 | 1.000 |
| Vectorial HNSW, con identidad | 12 | 15 | 11 | 14 | 1.000 |

- **Es el tiempo de la base de datos.** Falta sumar el del modelo que calcula el embedding de la consulta.
- El recall compara HNSW con la búsqueda exacta. Los vectores forman grupos bien separados: con los de un modelo real puede ser menor.
- «Muy comunes» son palabras presentes en casi todos los fragmentos. En español las habituales, como «el» o «de», no se indexan; con el idioma «Otro o varios», sí.
- Con otras tareas en marcha, la mediana de la exacta a 20 000 fragmentos llegó a 606 ms; la de HNSW, a 23.
- No se ha medido con consultas simultáneas ni con más de 20 000 fragmentos.

Repítelo con `uv run --with numpy python deploy/measure.py 20000 768`.


### Medición de carga en CI (T5-07)

[Guion reproducible](../deploy/measure_scale.py), [CI de escala](../.github/workflows/scale.yml).
Usa PostgreSQL 18 y pgvector 1.0.0 en Linux; no cambia la versión de
la imagen de producto (T5-14 sigue pendiente). Cada ejecución crea y borra su
propia base de datos. Se cargan 20 000, 100 000 o un millón de fragmentos
en una base principal, y otras 999 bases con 20 fragmentos cada una.
Vectores sintéticos normalizados de 384 dimensiones, 180 palabras por fragmento
con distribución de Zipf, y uno de cada diez documentos de la base principal
restringido. Se mide la carga de datos preparados, no la ingesta ni la extracción.

El cliente ASGI emite peticiones reales a `POST /api/v1/search`: autenticación,
autorización, consulta, fusión, auditoría y serialización. No incluye un proxy
ni transporte TCP del cliente. El proveedor de embeddings simulado en loopback
devuelve vectores fijos; la prueba no estima latencia de un modelo real ni
calidad semántica. Se compara Recall@10 de HNSW con la vectorial exacta para
diez consultas y se mide HNSW, BM25 e híbrida en lotes de 50 peticiones,
con uno, diez y cincuenta clientes simultáneos, en la base principal y
distribuidas entre bases secundarias. Se registran estados HTTP y fallos,
percentiles, tasa de peticiones, memoria, tamaño y tiempo de carga/índice.
Se comprueba que no aparezcan documentos restringidos ni de otra base.
Las 999 bases tienen datos; no se afirma que todas reciban consultas en cada
lote de 50. El índice HNSW solo se construye para la base principal.
La CI usa `maintenance_work_mem=2GB` y dos workers de mantenimiento en PostgreSQL.

~~~bash
uv run --locked python -m deploy.measure_scale 20000 scale-report.json
uv run --locked python -m deploy.measure_scale 100000 scale-report.json
uv run --locked python -m deploy.measure_scale 1000000 scale-report.json
~~~

**Sin resultados todavía:** R10 y T5-07 permanecen abiertos hasta medir los tres
tamaños. Superar 500 ms a 100 000 fragmentos y diez clientes será un fallo
experimental de R10, no un motivo para cambiar el umbral ni ocultar la medición.
