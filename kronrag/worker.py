"""Hilos que ejecutan trabajos y renuevan su arrendamiento. Compone: solo la usa quien arranca."""

import logging
import threading
import time
from collections.abc import Callable

from opentelemetry.trace import SpanKind
from sqlalchemy.orm import Session

from kronrag.core import metrics, tracing
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import KronRAGError, ProviderError, StorageError
from kronrag.evaluation import runs
from kronrag.extraction.model import ExtractionError
from kronrag.ingestion import jobs, pipeline, retention
from kronrag.ingestion.jobs import Claimed, LeaseLost

log = logging.getLogger("kronrag.worker")

_RUN: dict[str, Callable[[Claimed], None]] = {
    "ingest": pipeline.ingest,
    "reindex": pipeline.reindex,
    "purge": pipeline.purge,
    "evaluate": runs.execute,
    "retain": retention.execute,
}
_FAILED: dict[str, Callable[[Session, Claimed, str, str], None]] = {
    "ingest": pipeline.ingest_failed,
    "reindex": pipeline.reindex_failed,
    "evaluate": runs.failed,
}
_CHANGES = 20
# Lo que identifica en la traza aquello en lo que se trabaja.
_NAMED = {
    "document_version.id": "version_id",
    "index.id": "index_id",
    "evaluation_run.id": "run_id",
}
# Cada cuánto se mira si a alguien le toca la revisión diaria de plazos.
_SCHEDULE_SECONDS = 600


def _describe(error: Exception) -> tuple[str, str, bool]:
    """Código, mensaje para quien administra y si repetir puede servir."""
    if isinstance(error, ExtractionError):
        return error.code, error.detail, False
    if isinstance(error, ProviderError):
        return error.code, error.detail, error.retryable
    if isinstance(error, StorageError):
        return error.code, error.detail, True
    if isinstance(error, KronRAGError):
        # Falta algo que alguien quitó, como el modelo: repetir no lo devuelve.
        return error.code, error.detail, False
    return "internal", f"Error interno ({type(error).__name__}). Está en los registros.", True


def _heartbeat(claimed: Claimed, done: threading.Event) -> None:
    while not done.wait(settings().job_lease / 3):
        try:
            if not jobs.renew(claimed):
                return
        except Exception:
            log.warning("No se pudo renovar un trabajo", extra={"job": claimed.id})


def _run(claimed: Claimed) -> None:
    attributes = {
        "kronrag.job.id": str(claimed.id),
        "kronrag.job.attempt": claimed.attempts,
        "kronrag.organization.id": str(claimed.organization_id),
        **{
            f"kronrag.{name}": claimed.payload[key]
            for name, key in _NAMED.items()
            if key in claimed.payload
        },
    }
    # Un enlace y no un hijo: puede empezar horas después de que acabe la petición.
    origin = tracing.links(claimed.payload.get("traceparent"))
    with tracing.span(claimed.kind, attributes, kind=SpanKind.CONSUMER, links=origin):
        for _ in range(_CHANGES):
            try:
                _RUN[claimed.kind](claimed)
                return
            except pipeline.Changed:
                continue
        raise RuntimeError("La configuración no dejó de cambiar.")


def run_one() -> bool:
    """Ejecuta un trabajo, si hay. Devuelve si lo había."""
    claimed = jobs.claim()
    if claimed is None:
        return False
    done = threading.Event()
    beat = threading.Thread(target=_heartbeat, args=(claimed, done), daemon=True)
    beat.start()
    started = time.perf_counter()
    result = "ok"
    try:
        _run(claimed)
    except LeaseLost:
        result = "lost"
    except Exception as error:
        code, detail, retry = _describe(error)
        if code == "internal":
            log.exception("Falló un trabajo", extra={"job": claimed.id, "kind": claimed.kind})
        try:
            with transaction() as session:
                final = jobs.fail(session, claimed, code, detail, retry=retry)
                if final and claimed.kind in _FAILED:
                    _FAILED[claimed.kind](session, claimed, code, detail)
            result = "failed" if final else "retry"
        except LeaseLost:
            result = "lost"
    finally:
        done.set()
    seconds = time.perf_counter() - started
    metrics.JOBS.labels(claimed.kind, result).inc()
    metrics.JOB_SECONDS.labels(claimed.kind).observe(seconds)
    log.info(
        "Trabajo terminado",
        extra={
            "job": claimed.id,
            "kind": claimed.kind,
            "result": result,
            "seconds": round(seconds, 3),
        },
    )
    return True


class Worker:
    """Varios hilos. Al parar, terminan el trabajo en curso."""

    def __init__(self, count: int) -> None:
        self._stop = threading.Event()
        self._threads = [
            threading.Thread(target=self._loop, name=f"worker-{n}", daemon=True)
            for n in range(count)
        ]
        self._threads.append(
            threading.Thread(target=self._schedule, name="worker-schedule", daemon=True)
        )

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self, timeout: float = 25) -> None:
        """Lo que no termine a tiempo lo recogerá otro cuando caduque su arrendamiento."""
        self._stop.set()
        limit = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(limit - time.monotonic(), 0))

    def alive(self) -> bool:
        return all(thread.is_alive() for thread in self._threads)

    def _schedule(self) -> None:
        while True:
            try:
                retention.schedule()
            except Exception:
                log.exception("No se pudo programar la revisión de plazos")
            if self._stop.wait(_SCHEDULE_SECONDS):
                return

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = run_one()
            except Exception:
                # Sin base de datos no hay cola: se espera y se vuelve a probar.
                log.exception("El worker no pudo consultar la cola")
                worked = False
            if not worked:
                self._stop.wait(1)
