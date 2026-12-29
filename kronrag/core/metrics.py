"""Métricas Prometheus. Etiquetas de pocos valores: nunca organización, clave ni documento."""

from prometheus_client import Counter, Gauge, Histogram

HTTP = Histogram("kronrag_http_seconds", "Duración por ruta", ["method", "route", "status"])
SEARCH = Histogram(
    "kronrag_retrieval_seconds",
    "Duración de cada etapa de la recuperación",
    ["stage"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
RESULTS = Histogram(
    "kronrag_retrieval_results",
    "Fragmentos que devuelve cada búsqueda",
    buckets=(0, 1, 3, 5, 10, 20, 50),
)
ANSWERS = Counter("kronrag_answers_total", "Respuestas por resultado", ["status"])
JOBS = Counter("kronrag_jobs_total", "Trabajos terminados", ["kind", "result"])
JOB_SECONDS = Histogram(
    "kronrag_job_seconds",
    "Duración de los trabajos",
    ["kind"],
    buckets=(0.1, 0.5, 1, 5, 15, 60, 300, 1800),
)
JOB_WAIT_SECONDS = Histogram(
    "kronrag_job_wait_seconds",
    "Tiempo elegible en cola antes de recibir un turno",
    ["kind"],
    buckets=(0.1, 0.5, 1, 5, 15, 60, 300, 1800, 7200),
)
QUEUE = Gauge("kronrag_jobs_waiting", "Trabajos por estado", ["status"])
CHUNKS = Counter("kronrag_chunks_indexed_total", "Fragmentos indexados")
PROVIDER = Counter("kronrag_provider_calls_total", "Llamadas a modelos", ["operation", "result"])
TOKENS = Counter("kronrag_provider_tokens_total", "Tokens que informa el proveedor", ["operation"])

# A cero desde el principio: Prometheus no ve crecer un contador que nace ya con su primer fallo.
for _kind in ("ingest", "reindex", "purge", "evaluate", "retain"):
    JOB_WAIT_SECONDS.labels(_kind)
    for _result in ("ok", "retry", "failed", "lost"):
        JOBS.labels(_kind, _result)
for _operation in ("embeddings", "rerank", "chat"):
    for _result in ("ok", "error"):
        PROVIDER.labels(_operation, _result)
