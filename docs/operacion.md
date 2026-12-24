# Instalar y operar

## Instalar

Necesitas [Docker](https://docs.docker.com/get-started/get-docker/) con Compose, 2 núcleos y 4 GB de memoria.

```bash
git clone https://github.com/Blandskron/KronRAG.git
cd KronRAG
cp .env.example .env
```

Pon en `.env` una contraseña para la base de datos, en `KRONRAG_DB_PASSWORD`. Por ejemplo, la que da `openssl rand -hex 24`: solo letras y números, porque va dentro de una dirección.

```bash
docker compose up -d --wait
docker compose logs kronrag
```

Abre el enlace que aparece y crea tu cuenta. ¿Caducó el código? `docker compose exec kronrag kronrag setup-code`.

Compose descarga [blandskron/kronrag](https://hub.docker.com/r/blandskron/kronrag) en la versión que fija `compose.yaml`; si no está publicada, la construye. Para usar tu código, añade `--build`.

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
| `KRONRAG_METRICS_TOKEN` | — | Sin él, `/metrics` no existe |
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

### Cuánto guardar las copias

**Una copia conserva lo que borres después de hacerla**, y KronRAG no puede limpiarla. Su plazo es el tuyo: si prometes borrar un dato en 90 días y guardas copias 30, tarda 120 en desaparecer del todo. Escríbelo donde declares tus plazos.

- **Recomendado: 30 días.** Bórralas con la regla de caducidad de donde las guardes.
- Al restaurar, vuelve lo que había. Lo vencido se borra solo el primer día; lo que borraste a mano, **no**: repítelo.

## Actualizar

Haz una copia y lee el [registro de cambios](../CHANGELOG.md): alguna versión pide reindexar. Después, `git pull` y `docker compose up -d --wait`: las migraciones se aplican al arrancar. Volver atrás es restaurar la copia.

## Vigilar

- `/health/live`: el proceso responde. `/health/ready`: la base de datos y los workers también. Un modelo caído no cuenta: reiniciar no lo arregla.
- `/metrics`, con `Authorization: Bearer <KRONRAG_METRICS_TOKEN>`, en formato Prometheus.
- Los registros son JSON, con `request_id`. No llevan contenido, consultas ni credenciales.
- Los trabajos fallidos están en **Trabajos**, con su motivo, y se reintentan desde el documento.

## Escalar

Separa los papeles: un contenedor con `KRONRAG_ROLE=api` y los que quieras con `worker`. **Comparten base de datos y volumen**, así que hoy tienen que estar en la misma máquina o usar un volumen de red. S3 y Kubernetes son las tareas T5-03 y T5-06 del [roadmap](../ROADMAP.md#3-observabilidad-y-operación).

## Si algo falla

| Pasa esto | Mira esto |
|---|---|
| Olvidaste la contraseña | `docker compose exec kronrag kronrag set-password tu@correo.com` |
| «Dirección no permitida» al conectar un modelo | Añade su nombre y puerto a `KRONRAG_PRIVATE_PROVIDERS` |
| Un PDF queda sin texto | Está escaneado. El OCR es la tarea T3-07 |
| «La clave maestra no es la de esta base de datos» | Recupera `master.key` de tu copia |
| `kronrag verify` dice que hay algo vencido sin borrar | ¿Hay un `worker` en marcha? Mira en **Trabajos** si falló «Borrar lo vencido» |
| Sospechas que algo no cuadra | `docker compose exec kronrag kronrag verify` |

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
