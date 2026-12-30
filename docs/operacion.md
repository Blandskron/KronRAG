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
- Esta primera medición no incluía consultas simultáneas ni más de 20 000 fragmentos; la siguiente amplía ambos límites.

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

**Resultados del 29-12-2026.** [Ejecución de CI](https://github.com/Blandskron/KronRAG/actions/runs/52607671284), commit de prueba `376f39df0a39f0fd40873649c9b940c5742d954a` (PR #43), runners Ubuntu 24.04, x86-64, 4 CPU, 15 GiB de RAM, PostgreSQL 18.7/pgvector 1.0.0, contenedor con 3 GiB de memoria compartida.

| Principal | Total verificado (1000 bases) | Carga (s) | HNSW (s) | BD (bytes) | Pico PostgreSQL (bytes) | Pico Python (bytes) | Recall@10 HNSW | Exacta p50/p95 (ms) | HNSW p50/p95 (ms) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 20000 | 39980 | 26,90 | 3,57 | 246281919 | 2992476160 | 227758080 | 1,00 | 57,60 / 90,20 | 20,06 / 21,69 |
| 100000 | 119980 | 49,31 | 13,90 | 775460543 | 4280008704 | 228438016 | 0,99 | 118,93 / 153,81 | 17,08 / 21,45 |
| 1000000 | 1019980 | 445,65 | 361,68 | 6745200319 | 13850365952 | 229339136 | 0,86 | 2233,40 / 3063,92 | 92,80 / 489,46 |

La siguiente tabla muestra, en cada celda, **p50 (ms) / p95 (ms) / peticiones por segundo / respuestas correctas de 50**. Los percentiles incluyen los fallos; el tiempo se mide en la API ASGI.

| Modo | Base | Clientes | 20 000 | 100 000 | 1 000 000 |
|---|---|---:|---:|---:|---:|
| Vectorial | Principal | 1 | 19,71 / 22,93 / 49,64 / 50/50 | 15,55 / 16,49 / 64,37 / 50/50 | 28,47 / 206,81 / 16,76 / 50/50 |
| Vectorial | Principal | 10 | 181,20 / 204,72 / 54,37 / 50/50 | 140,62 / 164,41 / 68,46 / 50/50 | 178,03 / 301,36 / 49,32 / 50/50 |
| Vectorial | Principal | 50 | 768,16 / 880,49 / 52,13 / 50/50 | 1455,75 / 1513,29 / 32,53 / 50/50 | 762,75 / 836,26 / 52,37 / 50/50 |
| Vectorial | Distribuida | 1 | 18,40 / 19,84 / 53,90 / 50/50 | 14,74 / 17,03 / 59,74 / 50/50 | 17,25 / 54,72 / 50,31 / 50/50 |
| Vectorial | Distribuida | 10 | 164,55 / 182,01 / 59,41 / 50/50 | 135,29 / 153,28 / 72,90 / 50/50 | 141,35 / 162,10 / 68,33 / 50/50 |
| Vectorial | Distribuida | 50 | 679,03 / 774,18 / 55,58 / 50/50 | 576,18 / 671,62 / 64,91 / 50/50 | 629,59 / 741,60 / 58,48 / 50/50 |
| BM25 | Principal | 1 | 131,61 / 209,44 / 7,84 / 50/50 | 750,02 / 1678,86 / 1,43 / 50/50 | 5040,08 / 8312,51 / 0,21 / 50/50 |
| BM25 | Principal | 10 | 372,40 / 1071,83 / 18,58 / 50/50 | 1237,29 / 3304,19 / 5,49 / 50/50 | 14707,60 / 39988,40 / 0,45 / 50/50 |
| BM25 | Principal | 50 | 2086,51 / 2948,88 / 16,35 / 50/50 | 5796,37 / 8785,62 / 5,62 / 50/50 | 48566,34 / 104012,16 / 0,48 / 47/50 |
| BM25 | Distribuida | 1 | 21,42 / 24,35 / 48,19 / 50/50 | 19,82 / 24,07 / 53,90 / 50/50 | 120,29 / 184,21 / 11,63 / 50/50 |
| BM25 | Distribuida | 10 | 152,25 / 175,94 / 64,56 / 50/50 | 127,39 / 139,34 / 78,07 / 50/50 | 319,78 / 526,45 / 24,75 / 50/50 |
| BM25 | Distribuida | 50 | 600,69 / 705,23 / 57,87 / 50/50 | 535,00 / 635,73 / 68,58 / 50/50 | 1128,70 / 1832,49 / 26,63 / 50/50 |
| Híbrida | Principal | 1 | 140,21 / 224,52 / 7,40 / 50/50 | 477,66 / 802,81 / 2,15 / 50/50 | 5075,19 / 8467,40 / 0,21 / 50/50 |
| Híbrida | Principal | 10 | 438,63 / 1124,57 / 17,65 / 50/50 | 1249,54 / 3478,84 / 5,30 / 50/50 | 15411,84 / 40653,27 / 0,44 / 50/50 |
| Híbrida | Principal | 50 | 2228,92 / 3034,84 / 15,83 / 50/50 | 6365,13 / 9233,34 / 5,28 / 50/50 | 59019,52 / 107289,95 / 0,46 / 46/50 |
| Híbrida | Distribuida | 1 | 23,31 / 26,17 / 43,10 / 50/50 | 24,02 / 29,79 / 42,06 / 50/50 | 138,52 / 169,48 / 10,01 / 50/50 |
| Híbrida | Distribuida | 10 | 181,84 / 200,18 / 54,42 / 50/50 | 157,35 / 183,64 / 61,57 / 50/50 | 301,66 / 545,62 / 27,45 / 50/50 |
| Híbrida | Distribuida | 50 | 803,37 / 870,04 / 49,60 / 50/50 | 734,16 / 807,38 / 54,06 / 50/50 | 1183,33 / 2002,53 / 22,65 / 50/50 |

Los 2700 intentos de carga produjeron 2693 resultados correctos (900/900, 900/900 y 893/900 por escala). En un millón y 50 clientes hubo tres HTTP 500 en BM25 y cuatro en híbrida: los registros muestran agotar el grupo SQLAlchemy (10 conexiones y 20 adicionales, espera 30 s). Las búsquedas vectoriales respondieron correctamente en las tres escalas. No se observó ningún documento de otra base ni restringido en las respuestas comprobadas. Las búsquedas léxicas distribuidas devolvieron cinco respuestas vacías normales por lote de 50. El pico PostgreSQL incluye caché y memoria compartida del contenedor, no es exclusivamente RSS; no se extrapola a otros equipos.

**T5-07 medido, R10 no cumple.** A 100 000 fragmentos y 10 clientes, la híbrida principal llega a p95 3478,84 ms frente a los 500 ms exigidos (BM25: 3304,19 ms; vectorial: 164,41 ms). El trabajo siguiente T5-10 debe reducir el coste léxico sin perder ranking ni permisos y volver a probar la API. Un millón muestra que la vectorial sigue respondiendo, pero no es una capacidad de servicio garantizada: cayeron siete peticiones y la híbrida alcanzó p95 107289,95 ms a 50 clientes. No se cambia el umbral R10 ni se declara cumplido. Tampoco se presupone el comportamiento de la imagen de producto con pgvector 0.8.7; T5-14 mantiene su ensayo de actualización pendiente.

Informes JSON originales de CI (artefactos con retención de 30 días; la tabla anterior conserva las mediciones):

| Escala | Artefacto | SHA256 del ZIP |
|---:|---|---|
| 20 000 | [18179579320](https://github.com/Blandskron/KronRAG/actions/runs/52607671284/artifacts/18179579320) | `e9aab85baadc27e136d36f4c7e1335dc9a1b13d650f4938417234657d6159e98` |
| 100 000 | [18181742505](https://github.com/Blandskron/KronRAG/actions/runs/52607671284/artifacts/18181742505) | `039f5746e30cb2f343160703c2fddd990b9bd2782e984bf1dcecd5f58cb9c50e` |
| 1 000 000 | [18182843009](https://github.com/Blandskron/KronRAG/actions/runs/52607671284/artifacts/18182843009) | `9ce6cb01289ff4eee687a323d2d7a51f1a708c0bbf9e1b86f1fd7f8f5a1f4cc7` |


### Comparación de alternativas BM25 (T5-10)

[Guion](../deploy/measure_bm25.py) y [CI](../.github/workflows/bm25-comparison.yml).
Antes de cambiar el motor, compara la consulta actual, una agregación por ventana
para contar la frecuencia documental y una tabla invertida experimental de
frecuencias por fragmento (con índice que incluye los campos necesarios). La
tabla se crea únicamente en la base desechable, no se migra ni se mantiene en
producción. Los permisos y atributos se leen del documento actual en cada
consulta, y el tamaño y longitud media del corpus se calculan solo sobre lo visible.

Dos corpus de 100 000 fragmentos principales y 999 bases secundarias con 20
cada una: las 1000 plantillas del ensayo anterior y otras 100 000 plantillas
generadas con la misma distribución Zipf sin reutilización deliberada.
Se comprueba orden y puntuación contra BM25 actual con y sin identidad y
organización ajena, y se prueban filtros, códigos y cambio de permisos.
Se registran planes `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` para una consulta
frecuente y otra rara, espacio adicional y coste de construcción; se miden
50 peticiones **SQL**, no HTTP, para cada método, grupo de consultas
y concurrencia (1, 10, 50). Se mantienen los fallos en los percentiles.

~~~bash
uv run --locked python -m deploy.measure_bm25 repetido bm25-repetido.json
uv run --locked python -m deploy.measure_bm25 distinto bm25-distinto.json
~~~

Una mejora SQL no prueba R10: antes de cerrar
T5-10 se necesita integrar una solución transaccional, verificar sus
permisos y calidad, repetir la medición de API con el mismo corpus, y
conservar los objetivos de p95 ≤200 ms de BM25 y ≤500 ms de híbrida.

**Primera comparación: resultados del 29-12-2026.** [CI del PR #45](https://github.com/Blandskron/KronRAG/actions/runs/52623493359), commit de prueba `c079890790c1e5a4c32faabcbf755f365323fa9d`. En ambos corpus hubo 119 980 fragmentos en 1000 bases, 900/900 consultas SQL correctas por corpus y equivalencia de orden y puntuación en los tres ámbitos. Cada celda: p50 / p95 (ms) / consultas por segundo.

| Corpus | Consulta | Clientes | Actual | Ventana | Postings |
|---|---|---:|---:|---:|---:|
| distinto | común | 1 | 731,26 / 759,73 / 1,36 | 765,34 / 789,44 / 1,31 | 301,80 / 313,23 / 3,31 |
| distinto | común | 10 | 2930,51 / 3232,34 / 3,30 | 3085,36 / 3338,60 / 3,23 | 1305,67 / 1468,93 / 7,67 |
| distinto | común | 50 | 9487,74 / 15322,43 / 3,25 | 9962,50 / 15765,27 / 3,15 | 4595,90 / 6757,45 / 7,32 |
| distinto | rara | 1 | 191,64 / 244,96 / 5,16 | 187,84 / 248,08 / 5,25 | 104,75 / 122,14 / 9,38 |
| distinto | rara | 10 | 506,33 / 663,18 / 18,78 | 510,39 / 799,20 / 18,20 | 289,70 / 400,50 / 32,91 |
| distinto | rara | 50 | 1634,85 / 2444,44 / 19,80 | 1774,13 / 2454,58 / 19,88 | 1002,42 / 1507,01 / 31,85 |
| repetido | común | 1 | 707,89 / 721,16 / 1,42 | 724,77 / 737,96 / 1,38 | 252,32 / 257,82 / 3,95 |
| repetido | común | 10 | 2590,28 / 2808,39 / 3,82 | 2639,03 / 3033,42 / 3,73 | 1035,69 / 1166,45 / 9,48 |
| repetido | común | 50 | 8177,34 / 12978,00 / 3,80 | 8401,27 / 13216,12 / 3,76 | 3299,73 / 5171,50 / 9,53 |
| repetido | rara | 1 | 147,73 / 191,83 / 6,78 | 145,08 / 189,81 / 6,83 | 87,04 / 99,13 / 11,35 |
| repetido | rara | 10 | 501,03 / 705,45 / 18,57 | 469,11 / 643,05 / 19,98 | 282,92 / 342,31 / 34,38 |
| repetido | rara | 50 | 1498,15 / 2082,32 / 23,25 | 1631,51 / 2371,01 / 20,22 | 939,55 / 1467,19 / 33,01 |

| Corpus | Postings | Tamaño adicional (bytes) | Construcción (s) | Pico PostgreSQL (bytes) | Artefacto de planes y datos |
|---|---:|---:|---:|---:|---|
| distinto | 8205806 | 1890320384 | 18,20 | 5506940928 | [18187574997](https://github.com/Blandskron/KronRAG/actions/runs/52623493359/artifacts/18187574997), SHA256 `dc93f9a8b77e39742ca5913e9469f12c2f2bbe3fe5b6823fb765a4476e755d9c` |
| repetido | 8203929 | 1889468416 | 14,17 | 5503959040 | [18189155288](https://github.com/Blandskron/KronRAG/actions/runs/52623493359/artifacts/18189155288), SHA256 `ee2279f4a57902ca7aa59942dd4ed9dced0fa620a7f81c2190facf38d07bd160` |

La ventana no mejora consistentemente. Postings reduce p95 de consultas comunes con diez clientes de 3232,34 a 1468,93 ms en el corpus distinto (54,55 %), pero supone aproximadamente 1,89 GB adicionales y sigue por encima del objetivo de 200 ms incluso con un solo cliente para consultas comunes. No se incorpora como tabla de producto ni se declara T5-10/R10 cumplido.

**Segunda comparación:** bloques invertidos agrupados por documento y término, con frecuencia y estadísticas por documento precalculadas y arrays de identificadores densos ordenados por UUID, longitudes y frecuencias. Se cruzan con el documento y la condición de visibilidad actuales antes de expandir; la suma de estadísticas usa solo documentos visibles. El desempate sigue siendo el UUID. Se calculan IDF y longitud media una vez sobre los bloques visibles, no sobre el corpus global. La instantánea experimental es desechable, no refleja cambios de fragmentos; un diseño de producto necesitaría consistencia transaccional para ingesta, reindexación, borrado y recuperación. Se mantienen las mismas cardinalidades, consultas, comprobaciones y concurrencias; se registran construcción y espacio también de los bloques. No hay cambios de esquema productivo, ranking ni permisos.

**Segunda comparación: resultados del 29-12-2026.** [CI del PR #46](https://github.com/Blandskron/KronRAG/actions/runs/52628371902), commit de prueba `d643e71608a0ea0c1b1e99559cf78b88c4c7339f`. En ambos corpus 119 980 fragmentos, 1000 bases y 1200/1200 consultas SQL correctas por corpus. Equivalencia de orden/puntuación en cada uno de los tres ámbitos. Las latencias de esta tabla se comparan dentro de esta ejecución (distinto runner propio de cada corpus), no entre ejecuciones. Cada celda: p50 / p95 (ms) / consultas por segundo.

| Corpus | Consulta | Clientes | Actual | Ventana | Postings | Compacto |
|---|---|---:|---:|---:|---:|---:|
| repetido | común | 1 | 586,31 / 614,23 / 1,70 | 597,71 / 616,11 / 1,67 | 223,85 / 232,84 / 4,46 | 123,35 / 129,02 / 8,11 |
| repetido | común | 10 | 2250,82 / 2447,21 / 4,39 | 2337,35 / 2583,36 / 4,19 | 990,29 / 1197,17 / 9,83 | 582,46 / 713,25 / 16,85 |
| repetido | común | 50 | 7031,04 / 11324,35 / 4,38 | 7451,04 / 11956,49 / 4,12 | 3395,85 / 5261,48 / 9,38 | 2042,47 / 3113,92 / 15,77 |
| repetido | rara | 1 | 148,38 / 192,33 / 6,67 | 146,84 / 198,67 / 6,65 | 85,47 / 97,16 / 11,66 | 19,50 / 28,25 / 50,45 |
| repetido | rara | 10 | 395,30 / 583,82 / 23,02 | 395,23 / 520,86 / 24,54 | 234,42 / 279,80 / 41,70 | 77,70 / 152,30 / 116,20 |
| repetido | rara | 50 | 1372,89 / 1972,78 / 24,62 | 1410,90 / 1954,37 / 24,82 | 897,87 / 1192,70 / 39,65 | 401,55 / 538,26 / 84,77 |
| distinto | común | 1 | 989,16 / 1031,14 / 1,01 | 1025,47 / 1058,29 / 0,98 | 391,59 / 401,68 / 2,56 | 252,78 / 264,25 / 3,96 |
| distinto | común | 10 | 4084,83 / 4334,57 / 2,43 | 4228,50 / 4439,19 / 2,35 | 1765,52 / 1930,70 / 5,58 | 1118,14 / 1333,27 / 8,67 |
| distinto | común | 50 | 12832,96 / 20820,61 / 2,39 | 13227,92 / 21296,53 / 2,32 | 5693,26 / 9025,11 / 5,49 | 3553,20 / 5635,88 / 8,71 |
| distinto | rara | 1 | 251,73 / 328,44 / 3,88 | 243,99 / 328,86 / 4,02 | 127,35 / 144,59 / 7,76 | 33,93 / 50,07 / 27,48 |
| distinto | rara | 10 | 666,25 / 944,29 / 14,03 | 668,44 / 943,24 / 14,06 | 386,42 / 476,28 / 25,17 | 151,92 / 250,65 / 61,10 |
| distinto | rara | 50 | 2378,27 / 3385,26 / 14,35 | 2417,28 / 3416,40 / 14,29 | 1488,55 / 2011,07 / 23,68 | 693,83 / 881,19 / 52,12 |

| Corpus | Bloques | Compacto (bytes) | Construcción (s) | Pico PostgreSQL (bytes) | Artefacto |
|---|---:|---:|---:|---:|---|
| repetido | 3674375 | 1060691968 | 53,05 | 6345818112 | [18189278903](https://github.com/Blandskron/KronRAG/actions/runs/52628371902/artifacts/18189278903), SHA256 `8d3a517292e57bd241f9534c4750895f514849470d45b1a6a0e576d2f39c3481` |
| distinto | 3678532 | 1061060608 | 74,96 | 6384066560 | [18190129015](https://github.com/Blandskron/KronRAG/actions/runs/52628371902/artifacts/18190129015), SHA256 `5566efed2b547de003b8b8bf51f016963ea1764c6888a5328d2cff9242667f1a` |

El candidato compacto mejora las consultas comunes a diez clientes frente al actual: de 2447,21 a 713,25 ms (70,85 %) en el corpus repetido, y de 4334,57 a 1333,27 ms (69,24 %) en el distinto. La estructura ocupa unos 1,06 GB frente a 1,89 GB de postings. En consultas raras y un cliente llega a 28,25/50,07 ms de p95. Sin embargo con diez clientes y términos comunes no logra 200 ms; en el corpus distinto tampoco con un cliente (264,25 ms). T5-10/R10 no están cerrados.

**Tercera comparación:** convertir los bloques por documento y término en registros binarios (int32 big-endian para número local al índice, longitud y frecuencia); orden físico por término y sin caché de consultas. El SQL devuelve únicamente bloques autorizados por el documento actual, N, media y DF visibles. NumPy suma los aportes por número de fragmento (bincount); se mantiene un conjunto de candidatos que incluye todos los empates próximos al umbral y se redondea y desempata en una segunda consulta SQL que vuelve a exigir los permisos efectivos. Se capturan planes de ambas consultas, memoria de Python, coste de construcción, espacio del nuevo formato y latencia de ambas consultas más cálculo y transporte dentro de la misma medición. No se mide HTTP ni se presupone una mejora. Los bloques y mapeos son instantáneas de datos sintéticos, no están mantenidos transaccionalmente; una implementación de producto debe asegurar una única instantánea coherente, datos frescos, límites de memoria, reindexaciones y verificación exacta de puntajes/ranking. El experimento no sustituye una revisión y prueba de seguridad.

**Tercera comparación: resultados del 29-12-2026.** [CI del PR #47](https://github.com/Blandskron/KronRAG/actions/runs/52633099363), commit de prueba `83dce87df4a173b053b5901a0ba2ba5b6cc2a79f`. En ambos corpus 119 980 fragmentos, 1000 bases, 1500/1500 consultas correctas por corpus y equivalencia de orden/puntuación en los tres ámbitos. Celdas: p50 / p95 (ms) / consultas por segundo. La vectorizada incluye las dos consultas SQL, comunicación y el cálculo en Python, no HTTP.

| Corpus | Consulta | Clientes | Actual | Ventana | Postings | Compacto | Vectorizado |
|---|---|---:|---:|---:|---:|---:|---:|
| repetido | común | 1 | 752,92 / 789,39 / 1,33 | 777,45 / 811,68 / 1,28 | 308,54 / 323,68 / 3,23 | 186,85 / 204,17 / 5,32 | 22,53 / 25,95 / 43,81 |
| repetido | común | 10 | 3013,99 / 3299,86 / 3,29 | 3124,51 / 3355,93 / 3,18 | 1329,75 / 1519,02 / 7,42 | 805,34 / 925,94 / 12,22 | 131,43 / 209,69 / 70,52 |
| repetido | común | 50 | 9603,77 / 15083,70 / 3,30 | 9609,73 / 15656,28 / 3,17 | 4321,32 / 6816,11 / 7,24 | 2748,19 / 4046,07 / 11,69 | 632,51 / 738,29 / 61,62 |
| repetido | rara | 1 | 184,57 / 255,01 / 5,27 | 182,01 / 228,02 / 5,44 | 104,03 / 115,75 / 9,64 | 27,17 / 38,98 / 36,39 | 10,48 / 12,18 / 93,07 |
| repetido | rara | 10 | 533,90 / 722,88 / 17,98 | 551,90 / 706,78 / 17,29 | 304,25 / 358,78 / 31,80 | 106,71 / 208,18 / 85,57 | 39,90 / 60,73 / 222,71 |
| repetido | rara | 50 | 1833,82 / 2672,82 / 17,85 | 1647,70 / 2502,38 / 19,09 | 1270,63 / 1617,95 / 29,41 | 504,31 / 661,17 / 69,05 | 193,05 / 273,77 / 154,93 |
| distinto | común | 1 | 832,48 / 855,46 / 1,20 | 857,97 / 884,50 / 1,17 | 331,85 / 342,78 / 3,02 | 197,23 / 204,00 / 5,06 | 21,42 / 22,36 / 46,38 |
| distinto | común | 10 | 3384,17 / 3560,95 / 2,94 | 3543,47 / 3847,07 / 2,78 | 1493,04 / 1775,80 / 6,52 | 909,95 / 1123,16 / 10,75 | 144,75 / 189,17 / 72,70 |
| distinto | común | 50 | 10411,79 / 17214,98 / 2,89 | 11025,77 / 17783,62 / 2,80 | 5158,42 / 7534,62 / 6,44 | 2905,41 / 4495,62 / 10,92 | 657,68 / 750,90 / 58,58 |
| distinto | rara | 1 | 216,69 / 298,43 / 4,55 | 215,14 / 285,75 / 4,63 | 120,25 / 132,50 / 8,33 | 28,15 / 42,08 / 33,09 | 11,35 / 14,23 / 86,76 |
| distinto | rara | 10 | 564,26 / 793,18 / 16,81 | 565,55 / 756,59 / 16,47 | 330,50 / 391,08 / 29,35 | 117,19 / 198,01 / 76,63 | 48,15 / 75,85 / 191,11 |
| distinto | rara | 50 | 1882,00 / 2777,05 / 17,45 | 2180,62 / 3015,18 / 16,11 | 1302,64 / 1731,38 / 27,71 | 555,77 / 709,61 / 64,65 | 168,51 / 249,38 / 135,70 |

| Corpus | Bloques empaquetados + estadísticas y números (bytes) | Construcción de empaquetados (s) | Pico PostgreSQL (bytes) | Pico Python (bytes) | Artefacto |
|---|---:|---:|---:|---:|---|
| repetido | 830300160 | 23,86 | 7237062656 | 651812864 | [18193052046](https://github.com/Blandskron/KronRAG/actions/runs/52633099363/artifacts/18193052046), SHA256 `0a03425a11187937596418c88ef1a972809f8996d9ff8d4602fa2732a57d13a6` |
| distinto | 831021056 | 25,47 | 7218180096 | 912183296 | [18192462395](https://github.com/Blandskron/KronRAG/actions/runs/52633099363/artifacts/18192462395), SHA256 `bdd23bd83092357e48d3cd701a14b3d6b5e717b2fae180ce1a2425d4e2d359e1` |

El candidato vectorizado reduce la latencia p95 común con diez clientes de 3299,86 a 209,69 ms (93,65 %) en el repetido y de 3560,95 a 189,17 ms (94,69 %) en el distinto. Para un cliente carga común 25,95/22,36 ms. La estructura adicional experimental ocupa unos 0,83 GB. Se prefiere como candidato para llevar al producto, no como resultado de API: el repetido supera 200 ms con diez clientes, los dos superan 200 ms con cincuenta clientes, y la prueba no valida R10. Tampoco garantiza esos tiempos al introducir identificadores estables y mantenimiento de bloques.

**Primera etapa de almacenamiento productivo:** migración 0012 añade un número int64 de fragmento generado por PostgreSQL, estable durante la vida del fragmento sin reenumerar otros índices, y tablas de estado/bloques derivados por organización, índice y documento. Cada bloque guarda frecuencia documental y registros big-endian de 16 bytes (int64, int32, int32). Una modificación de fragmentos invalida y retira los bloques previos en la misma transacción; la ingestión recompone una vez por documento e índice al publicar, y los borrados en cascada quitan los datos derivados. El backfill parte de los fragmentos existentes. Operaciones SQL directas dejan el grupo sucio hasta reconstruirlo; la fase siguiente debe caer a BM25 SQL exacto si tiene datos sin bloques listos, nunca usar datos obsoletos. No se activa una ruta de recuperación nueva todavía. La migración requiere espacio adicional y bloqueo de DDL para reescribir el número y construir los bloques: ensayar actualización/recuperación con datos y espacio suficientes antes de publicar; volver a 0011 descarta exclusivamente los derivados y el número, no los fragmentos ni sus UUID. La prueba de la API debe registrar carga, tamaño, permisos y equivalencia, incluidos cambios concurrentes, y repetir R10.

**Coste del almacenamiento antes de activar la recuperación (PR #48):** [medición íntegra](https://github.com/Blandskron/KronRAG/actions/runs/52638110232), commit de prueba `d53e63c5c01db1b7777bd513079d3bb5ffcd0550`. El mismo perfil de T5-07: 999 bases adicionales con 20 fragmentos, 50 peticiones por modo, ámbito y concurrencia. Los tiempos aún corresponden a la búsqueda SQL anterior. No son comparación simultánea de runners.

| Fragmentos principales | Total | Carga (s) | HNSW (s) | BD (bytes) | Pico PostgreSQL (bytes) | API correctas | Recall@10 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 000 | 39980 | 57,16 | 3,50 | 559527615 | 4047470592 | 900/900 | 1,00 |
| 100 000 | 119980 | 184,59 | 14,47 | 1740887743 | 5263237120 | 900/900 | 1,00 |
| 1 000 000 | 1019980 | 2100,80 | 313,58 | 15082968767 | 14628229120 | 897/900 | 0,76 |

Artefactos con cada carga, latencia, recursos y estados HTTP:
- [20 000](https://github.com/Blandskron/KronRAG/actions/runs/52638110232/artifacts/18193888960), SHA256 `4d99ce6e49ef17caa6d80c2e9402c3dd6d7e4029864dc6b4e7b90fdd5fe17afc`.
- [100 000](https://github.com/Blandskron/KronRAG/actions/runs/52638110232/artifacts/18193253437), SHA256 `eebb033be7ac5e6cc4cf4c7254ba19e285efe47e6672e3636cd09b775e6123dd`.
- [1 000 000](https://github.com/Blandskron/KronRAG/actions/runs/52638110232/artifacts/18195549913), SHA256 `7091d724d7061112c8375baa18e1c2b40f796804588022780a43eb16e20c03f5`.

A 100 000 y diez clientes, BM25 p95 3566,16 ms e híbrida 3614,00 ms; a un millón, 37633,81 y 37270,96 ms. Tres HTTP 500 de híbrida principal a cincuenta clientes. El almacenamiento añade aproximadamente 0,97 GB a 100 000 y 8,34 GB al millón frente a la medición anterior. La carga tarda más (a un millón unos 35 minutos frente a 7,4 minutos); el coste debe ponderarse, no se afirma aceptación. R10 y T5-10 siguen pendientes.

**Recuperación productiva candidata:** ADR-42 activa los bloques solo dentro de una instantánea de ranking consistente. Mantiene una ruta exacta para documentos visibles no listos y consultas que exceden el límite de memoria. La lectura final de fragmentos usa permisos actuales en otra transacción. La próxima ejecución repite la escala completa por API, manteniendo cardinalidades, filtros, modos y concurrencias; las pruebas de equivalencia y revocación concurrente son adicionales, no sustituyen la medición.

**Primera recuperación por API con bloques (PR #49):** [CI de escala](https://github.com/Blandskron/KronRAG/actions/runs/52650969545), commit de prueba `9ed27fa99275fdd60d3c6dd67e5db3ca06d44109`. Las dos matrices de pruebas PostgreSQL confirman ranking, puntuación a nueve decimales, filtros, códigos, fallback de estado/budget y revocación concurrente. La carga ASGI sintética con embeddings simulados mantiene las 1000 bases y 900 peticiones por escala; en todas 900/900 HTTP 200 y sin documentos ajenos. No mide una red real ni calidad del proveedor.

| Fragmentos | Carga (s) | BD (bytes) | Recall@10 HNSW | BM25 principal p95 (1 / 10 / 50) | Híbrida principal p95 (1 / 10 / 50) | BM25 / híbrida distribuida p95 (10) |
|---:|---:|---:|---:|---:|---:|---:|
| 20 000 | 42,06 | 559167167 | 1,00 | 39,12 / 222,74 / 832,14 | 38,38 / 258,90 / 1331,44 | 142,05 / 171,09 |
| 100 000 | 162,62 | 1742911167 | 0,99 | 166,60 / 916,54 / 3030,55 | 189,78 / 917,47 / 3268,19 | 193,56 / 227,77 |
| 1 000 000 | 2090,91 | 15081592511 | 0,66 | 9495,64 / 38206,90 / 96281,17 | 9058,98 / 37892,53 / 97879,23 | 143,22 / 171,16 |

Artefactos detallados:
- [20 000](https://github.com/Blandskron/KronRAG/actions/runs/52650969545/artifacts/18199676389), SHA256 `c740eb1f8d1d96020cbf828fa22884d37cd48f4b5451b1a69cbecc2a10391d5e`, pico Python 322392064 B / PostgreSQL 4047998976 B.
- [100 000](https://github.com/Blandskron/KronRAG/actions/runs/52650969545/artifacts/18200380080), SHA256 `c0f68c8716a4f31dab7feb74640fd782d927ab35d15fa4d38b12aaf37b9f5cb3`, pico Python 605310976 B / PostgreSQL 5272924160 B.
- [1 000 000](https://github.com/Blandskron/KronRAG/actions/runs/52650969545/artifacts/18203245500), SHA256 `1f95d6eb691428a5fe4bf0d2a329708d5e58a3f2dea45a7468aed03a3be3a5c8`, pico Python 397758464 B / PostgreSQL 14520913920 B.

A cien mil y diez clientes el p95 léxico cae aproximadamente 74 % comparado con la ejecución #48, pero sigue por encima de 200 ms; el híbrido tampoco cumple los 500 ms de R10. A un millón no se observa mejora principal; una hipótesis es el fallback por volumen de ocurrencias, aún no medido. El recall HNSW sintético a un millón varía entre ejecuciones y no se presenta como mejora de calidad. La etapa siguiente perfila únicamente en base efímera, con ambos corpus de T5-10 y la misma carga: tiempos de consulta de bloques, resolución UUID, ruta exacta, residual Python/conexión, ocurrencias, candidatos y frecuencia de fallback. Compara la consulta actual, CTE sin materializar y join directo de documentos autorizados, antes y después de reordenar físicamente `lexical_posting` por su PK. Se registran planes ANALYZE BUFFERS, tamaño y coste de CLUSTER; CLUSTER bloquea la tabla, no se propone ejecutarlo en producción ni se garantiza que su localidad dure con ingesta. No cambia el motor del producto, no se recorta el corpus ni se ajustan los umbrales.

#### Perfil transaccional (PR #50, 30-12-2026 UTC)

[Ejecutado en CI](https://github.com/Blandskron/KronRAG/actions/runs/52659539415),
commit de prueba `3f807cfe236b7cdea34cfe4c85da112bf67c4001`, PostgreSQL real, 4 CPU por runner. En ambos corpus (100 000 fragmentos principales y 999 bases de 20) las 1800 consultas de cada perfil fueron equivalentes a la consulta exacta; 3600/3600 correctas, sin fallback en esta carga. Se probaron además ámbitos público, usuario Ana y ajeno. Son tiempos de la función léxica en transacción, **no de la API**.

| Localidad | SQL | Consulta | p95 repetido (ms, 1/10/50) | p95 distinto (ms, 1/10/50) |
|---|---|---|---|---|
| ingesta | actual | comun | 108,87 / 616,63 / 2318,10 | 104,42 / 601,00 / 2270,89 |
| ingesta | actual | rara | 65,83 / 264,66 / 1064,11 | 59,16 / 271,81 / 1039,01 |
| ingesta | sin-materializar | comun | 156,21 / 822,57 / 3537,66 | 148,63 / 823,46 / 3024,40 |
| ingesta | sin-materializar | rara | 92,94 / 480,11 / 1756,91 | 85,66 / 417,96 / 1721,04 |
| ingesta | join-directo | comun | 568,01 / 1903,85 / 8856,65 | 496,04 / 1804,51 / 7603,30 |
| ingesta | join-directo | rara | 538,11 / 1636,56 / 7598,22 | 476,40 / 1474,92 / 6595,83 |
| agrupado | actual | comun | 103,56 / 586,54 / 2256,58 | 91,98 / 572,62 / 1987,46 |
| agrupado | actual | rara | 46,81 / 269,82 / 1020,21 | 42,04 / 236,91 / 862,17 |
| agrupado | sin-materializar | comun | 143,60 / 808,13 / 3431,92 | 130,63 / 785,18 / 2756,33 |
| agrupado | sin-materializar | rara | 78,22 / 390,96 / 1686,51 | 66,18 / 402,95 / 1424,46 |
| agrupado | join-directo | comun | 8422,82 / 19699,31 / 34783,83 | 7172,10 / 14512,08 / 54788,45 |
| agrupado | join-directo | rara | 8366,21 / 18927,86 / 33884,94 | 6912,35 / 13066,59 / 24671,35 |

A diez clientes con términos comunes, la consulta actual en orden de ingesta
tarda p95 616,63/601,00 ms (repetido/distinto); la consulta de bloques domina
el perfil (461,04/446,07 ms), frente a resolución UUID 24,95/39,18 ms y residual
184,84/237,40 ms (incluye NumPy, conexión y transacción; los percentiles no se
suman). En términos raros la consulta de bloques sigue dominando
(255,33/253,56 ms). Los máximos de ocurrencias son 189 000/189 703 en comunes
y 16 800/15 830 en raras; el máximo de candidatos al desempate es 100/51 y
200/348 respectivamente. No se atribuye el coste a la resolución UUID.

| Corpus | Ingesta (s) | CLUSTER (s) | Almacenamiento antes/después (B) | Pico PostgreSQL/Python (B) |
|---|---:|---:|---:|---:|
| Repetido | 130,47 | 13,38 | 961544192 / 881303552 | 4400123904 / 913240064 |
| Distinto | 129,08 | 16,28 | 963264512 / 881786880 | 4393402368 / 1197916160 |

Artefactos con las mediciones y planes completos ANALYZE BUFFERS:

- [Repetido](https://github.com/Blandskron/KronRAG/actions/runs/52659539415/artifacts/18204157227), SHA256 `1f72e60247c3832e19ca8bb4998d7130df5f3a356f56a31148dbd9b959d54b8c`.
- [Distinto](https://github.com/Blandskron/KronRAG/actions/runs/52659539415/artifacts/18204971010), SHA256 `da21daf3deb2e31d4b680bb80fdc02b90fb0c008c47191a7d632b64f314be2e7`.

**Decisión:** mantener la consulta actual. CLUSTER reduce modestamente el
p95 común a diez clientes (586,54/572,62 ms) pero no justifica bloquear una
tabla de producción ni alcanza 200 ms. Ni desmaterializar ni el join directo
mejoran; este último puede ser mucho peor tras reordenar. T5-10 y R10 continúan
pendientes. La próxima intervención de rendimiento evaluará reducir la
amplificación de lectura/ensamblaje SQL con bloques por término y segmento,
sin mezclar organizaciones ni índices. Antes de calcular se debe aplicar el
ámbito autorizado en la misma instantánea, incluidos IDF y media; conservar
invalidación transaccional, fallback exacto, límites de memoria y revalidación
fresca. No se adopta esa estructura sin medir equivalencia, carga, actualización,
borrado, aislamiento y luego la API real en tres escalas. Se puede avanzar
T6-24 o T3-14 de forma independiente; no se admite una candidata 1.0 antes de
cumplir los límites.


#### Ensayo de segmentos BM25 (T5-10, protocolo previo)

La consulta de bloques sigue dominando el perfil anterior. Se ensaya, en
una base desechable, una variante adicional que empaqueta por término y
segmentos de hasta 128 documentos agrupados inicialmente por ACL para
localidad física. Esta agrupación **no autoriza**: cada consulta vuelve
a resolver los documentos visibles mediante la condición SQL del producto.
Solo se lee un bloque de segmento cuando todos sus miembros están visibles
en la misma instantánea; para segmentos parciales o ausentes se usa la
ruta por documento, sin duplicar aportaciones. El IDF, media, presupuesto,
cálculo, desempate por UUID y fallback exacto son los del motor original.
Nunca se entregan bloques de segmentos parcial o totalmente prohibidos
a Python. Una modificación de los derivados invalida todos los segmentos
del ensayo en su transacción; rollback restaura el estado. No se instala
un trigger ni una tabla de este prototipo en el producto; una futura
implementación deberá resolver recomposición por segmento y concurrencia
de escritura sin bloqueo global.

[Guion de ensayo](../deploy/segment_bm25.py), mismos dos corpus de
100 000 fragmentos principales y 999 bases secundarias de 20, consultas
comunes y raras, 1/10/50 clientes. Se mide tiempo transaccional de ranking,
etapas SQL, planes, construcción, almacenamiento extra y errores; se
comprueba igualdad de ranking/score contra SQL exacto para ámbitos públicos,
Ana y organización ajena, y se prueban filtros, revocación y estado sucio
en el caso pequeño de PostgreSQL. T5-10 y R10 permanecen abiertos: sería
necesaria evidencia de API completa y nueva prueba de escalas antes de
habilitar un candidato. No se modifica el límite de p95 ni la imagen.

#### Resultados de segmentos (PR #58, 30-12-2026 UTC)

[CI de comparación](https://github.com/Blandskron/KronRAG/actions/runs/52721883705),
commit probado `9c107901e880dbc0dd4b8573177762a9883b3bcf`, PostgreSQL real
y 4 CPU por runner. Ambos corpus tuvieron 119 980 fragmentos en 1000 bases,
100 000 en la principal, y 40 segmentos. El corpus repetido tenía 1000
plantillas y el distinto 100 000. Las 1200/1200 consultas bajo carga y las
120 comparaciones previas de ranking y puntuación fueron equivalentes
al BM25 exacto. No hubo errores ni fallback en la carga; la matriz PostgreSQL
habitual verifica también filtro por atributos, documento, identificador
externo, revocación posterior a la agrupación, rollback e invalidación.

| Consulta | Variante | p95 repetido (ms, 1/10/50) | p95 distinto (ms, 1/10/50) |
|---|---|---|---|
| comun | actual | 110,34 / 585,18 / 2151,82 | 122,00 / 646,81 / 2646,13 |
| comun | segmentos | 63,59 / 402,70 / 1569,86 | 77,56 / 508,74 / 1732,35 |
| rara | actual | 60,60 / 240,64 / 940,00 | 70,67 / 310,22 / 1185,65 |
| rara | segmentos | 26,35 / 141,40 / 572,55 | 32,82 / 197,42 / 708,80 |

A diez clientes, el p95 común transaccional baja de 585,18 a 402,70 ms
(repetido, 31,18 %) y de 646,81 a 508,74 ms (distinto, 21,35 %).
La etapa SQL de bloques p95 pasa de 401,36/455,88 a 216,66/293,15 ms;
el residual p95 es 209,04/229,08 ms con segmentos y la resolución UUID
23,71/23,50 ms; los percentiles de etapas no se suman.

| Corpus | Carga (s) | Construcción (s) | Postings por documento (B) | Postings de segmentos (B) | Miembros (B) | Catálogo + estado (B) | Pico PostgreSQL (B) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Repetido | 100,05 | 9,44 | 960765952 | 107528192 | 1032192 | 49152 | 3581562880 |
| Distinto | 130,39 | 12,67 | 963420160 | 155893760 | 1040384 | 49152 | 3690803200 |

Artefactos con planes y latencias:

- [Repetido](https://github.com/Blandskron/KronRAG/actions/runs/52721883705/artifacts/18228782947), SHA256 `ec6e0b9b6fe5d9d000df61dc432e39669f4c3eac5cfcec7b94b5aebc0c9febe6`.
- [Distinto](https://github.com/Blandskron/KronRAG/actions/runs/52721883705/artifacts/18228883159), SHA256 `0611323ca216205ba9e85dfe2c74b042fc8f040cf7bec28e8e08eb44010af499`.

**Decisión:** no activar los segmentos en el producto. Ambos corpus comunes
superan 200 ms con diez clientes incluso sin API; la prueba no demuestra
R10 (híbrida completa ≤ 500 ms) ni la medición al millón. El coste de
mantener y recomponer segmentos con escrituras no se ha medido: los triggers
globales que invalidan el ensayo no son un diseño productivo. Es una mejora
parcial útil como evidencia para investigar el coste combinado de la
transferencia de bloques y el cálculo concurrente. No se incorpora una
migración ni se relajan los gates de T5-10/R10. Se puede avanzar OCR y otros
trabajos independientes mientras se evalúa otra estrategia de recuperación.

#### Resultados de manifiestos (PR #64, 30-12-2026 UTC)

[CI de comparación](https://github.com/Blandskron/KronRAG/actions/runs/52761020617),
commit probado `d26692b94aaf69867461bf0f9e88dad17c5947cc`, PostgreSQL real,
4 CPU por runner. Mismos dos corpus de 119 980 fragmentos (100 000 principales,
999 bases de 20) y 40 segmentos; plantillas 1000/100 000. Las 2400/2400
consultas bajo carga y las 240 comparaciones previas (12 combinaciones de
variante/ámbito por corpus, diez consultas por combinación) fueron equivalentes
a la referencia exacta en ranking y puntuación; sin fallback ni errores bajo carga.
Las [dos matrices PostgreSQL de CI](https://github.com/Blandskron/KronRAG/actions/runs/52761020578)
verificaron estado sucio y rollback, revocación, aislamiento, filtros y límites.

| Consulta | Variante | p95 repetido (ms, 1/10/50) | p95 distinto (ms, 1/10/50) |
|---|---|---|---|
| comun | actual | 102,99 / 568,63 / 2115,18 | 145,13 / 713,50 / 3234,31 |
| comun | segmentos | 61,38 / 392,74 / 1467,40 | 81,47 / 502,37 / 2139,50 |
| comun | cache-fria | 58,40 / 367,87 / 1236,16 | 90,78 / 603,41 / 2198,29 |
| comun | cache-caliente | 45,96 / 293,88 / 1112,43 | 71,04 / 538,63 / 1599,71 |
| rara | actual | 52,97 / 244,00 / 976,30 | 82,04 / 439,01 / 1578,18 |
| rara | segmentos | 24,45 / 126,14 / 586,70 | 45,42 / 241,73 / 956,51 |
| rara | cache-fria | 25,58 / 145,68 / 626,19 | 47,22 / 282,47 / 1031,70 |
| rara | cache-caliente | 23,12 / 159,90 / 562,83 | 44,73 / 229,84 / 932,60 |

A diez clientes, la variante caliente reduce el p95 de consultas comunes frente
al actual 48,32 % en el corpus repetido y 24,51 % en el distinto;
frente a segmentos sin caché mejora 25,17 % en el repetido pero empeora
7,22 % en el distinto. El p95 de la etapa bloques caliente es
124,82/251,32 ms y residual 174,29/278,37 ms (repetido/distinto), frente a
203,31/267,53 y 206,99/298,15 ms sin caché. Los percentiles no se suman.
Por cada cohorte de 50 consultas comunes la caché fría lee 148576000/148637440 B;
la caliente registra 5400 hits y cero misses o bytes leídos en ambas. Con raras
son 3600 hits y cero misses en caliente, 7888000/7702560 B en frío. El
precalentamiento usa las consultas de equivalencia; no representa un tráfico
realista de claves cambiantes. No se almacenan resultados ni ACL.

| Corpus | Carga (s) | Construcción (s) | Postings por documento (B) | Postings de segmentos + huellas (B) | Miembros (B) | Catálogo + estado (B) | Pico PostgreSQL (B) | Pico RSS Python (B) | Pico caché útil (B), entradas |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Repetido | 115,05 | 10,70 | 962936832 | 116441088 | 1040384 | 49152 | 3660865536 | 956686336 | 4571200, 680 |
| Distinto | 142,69 | 15,47 | 964395008 | 173555712 | 1032192 | 49152 | 3651301376 | 1133023232 | 4572688, 680 |

El pico RSS es de todo el proceso (no mide el coste aislado de la caché).
[Artefacto repetido](https://github.com/Blandskron/KronRAG/actions/runs/52761020617/artifacts/18246105861),
SHA256 `be61595ed58dd8178cbf016ce6a923c9c44f08b14509fa90fc523566d115b0be`;
[distinto](https://github.com/Blandskron/KronRAG/actions/runs/52761020617/artifacts/18246035395),
SHA256 `e404e2a687df2dee0b1ecafa2abb42fd8a7f10d56273635ba38912f78ef896cc`.

**Decisión:** se confirma que evitar la transferencia de bloques puede ayudar,
pero no basta para el límite de 200 ms. No se activa ninguna caché o manifiesto
en producto; faltan una variante que alcance el objetivo, diseño de invalidación
por segmento, evaluación de tráfico real y prueba de API híbrida en tres escalas.
T5-10/R10 continúan pendientes. El cuello de botella combina SQL y cómputo
concurrente aun con todos los hits; no basta con aumentar memoria ni con
repetir el mismo experimento. Exigir una hipótesis nueva y comprobable antes de
otra iteración.
