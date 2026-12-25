"""Trazas con OpenTelemetry. Sin ``OTEL_EXPORTER_OTLP_ENDPOINT`` no se crea ninguna.

Un tramo lleva identificadores, recuentos y tiempos. Nunca la pregunta, el texto, un título, una
credencial ni el mensaje de un error, que puede citar cualquiera de ellos. Los nombres son los
de la convención de IA generativa 0.1.0, que aún puede cambiar (ADR-28).
"""

import logging
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link, Span, SpanKind, Status, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from sqlalchemy import Engine, event

from kronrag import __version__
from kronrag.core.config import settings
from kronrag.core.errors import KronRAGError

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
    from opentelemetry.sdk.trace.export import SpanExporter

log = logging.getLogger("kronrag.tracing")

_OFF: Tracer = trace.NoOpTracer()
_tracer: Tracer = _OFF
_provider: TracerProvider | None = None
_PARENT = TraceContextTextMapPropagator()
# Entre dos avisos de que el recolector no responde.
_QUIET_SECONDS = 300


def _exporter() -> SpanExporter:
    from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

    from kronrag.core import net

    config = settings()
    url = f"{config.otlp_endpoint.rstrip('/')}/v1/traces"
    headers = {"Content-Type": "application/x-protobuf"}
    for pair in config.otlp_headers.get_secret_value().split(","):
        name, found, value = pair.partition("=")
        if found:
            headers[name.strip()] = value.strip()

    class Exporter(SpanExporter):
        """Por ``net``, como todo lo que sale. El de OpenTelemetry trae su propio cliente."""

        _warned = float("-inf")

        def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
            body = encode_spans(spans).SerializeToString()
            reason = ""
            try:
                with net.client("telemetry", timeout=10) as http:
                    response = http.post(url, content=body, headers=headers)
                if not response.is_success:
                    reason = f"HTTP {response.status_code}"
            except Exception as error:
                reason = type(error).__name__
            if not reason:
                return SpanExportResult.SUCCESS
            if time.monotonic() - self._warned > _QUIET_SECONDS:
                self._warned = time.monotonic()
                log.warning("El recolector no aceptó las trazas", extra={"reason": reason})
            return SpanExportResult.FAILURE

    return Exporter()


def start(exporter: SpanExporter | None = None) -> None:
    """Empieza a trazar si hay adónde enviarlo. Si el recolector falla, nadie más lo nota."""
    global _tracer, _provider
    if exporter is None and not settings().otlp_endpoint:
        return
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    stop()
    # Lo que diga OTEL_SERVICE_NAME u OTEL_RESOURCE_ATTRIBUTES manda sobre estos valores.
    resource = Resource.create()
    if str(resource.attributes["service.name"]).startswith("unknown_service"):
        resource = resource.merge(Resource({"service.name": "kronrag"}))
    resource = Resource({"service.version": __version__}).merge(resource)
    provider = TracerProvider(resource=resource, shutdown_on_exit=False)
    provider.add_span_processor(BatchSpanProcessor(exporter or _exporter()))
    _provider, _tracer = provider, provider.get_tracer("kronrag", __version__)


def stop() -> None:
    """Envía lo pendiente y deja de trazar."""
    global _tracer, _provider
    provider, _provider, _tracer = _provider, None, _OFF
    if provider is not None:
        provider.shutdown()


def failed(span: Span, error: BaseException) -> None:
    code = error.code if isinstance(error, KronRAGError) else type(error).__qualname__
    span.set_attribute("error.type", code)
    span.set_status(Status(StatusCode.ERROR))


@contextmanager
def span(
    name: str,
    attributes: Mapping[str, Any] | None = None,
    *,
    kind: SpanKind = SpanKind.INTERNAL,
    parent: Context | None = None,
    links: Sequence[Link] = (),
    current: bool = True,
) -> Iterator[Span]:
    """Un tramo hijo del que haya en curso.

    Con ``current=False`` no pasa a ser el padre de otros. Lo necesita un generador: entre dos
    valores puede cambiar de contexto.
    """
    started = _tracer.start_span(name, parent, kind, dict(attributes or {}), links)
    try:
        if current:
            with trace.use_span(started, record_exception=False, set_status_on_exception=False):
                yield started
        else:
            yield started
    except Exception as error:
        failed(started, error)
        raise
    finally:
        started.end()


def parent(headers: Mapping[str, str]) -> Context:
    """El tramo de quien llama, si envía ``traceparent``."""
    return _PARENT.extract({k: headers[k] for k in ("traceparent", "tracestate") if k in headers})


def carrier() -> str | None:
    """El tramo en curso, para seguirlo desde un trabajo en segundo plano."""
    fields: dict[str, str] = {}
    _PARENT.inject(fields)
    return fields.get("traceparent")


def links(traceparent: str | None) -> list[Link]:
    if not traceparent:
        return []
    origin = trace.get_current_span(parent({"traceparent": traceparent})).get_span_context()
    return [Link(origin)] if origin.is_valid else []


def trace_id() -> str:
    found = trace.get_current_span().get_span_context()
    return format(found.trace_id, "032x") if found.is_valid else ""


# --- PostgreSQL ---------------------------------------------------------------------------

_TABLE = re.compile(r"\b(?:FROM|INTO|UPDATE)\s+\"?([a-z_]+)", re.IGNORECASE)


def _summary(statement: str) -> tuple[str, str]:
    """Verbo y primera tabla. La sentencia entera no se envía, aunque no lleve valores."""
    verb = statement.split(None, 1)[0].upper() if statement.strip() else "SQL"
    table = _TABLE.search(statement)
    return verb, f"{verb} {table[1].lower()}" if table else verb


def watch(engine: Engine) -> None:
    """Un tramo por sentencia, solo dentro de otro: la cola pregunta cada segundo."""

    @event.listens_for(engine, "before_cursor_execute")
    def before(_c: Any, _u: Any, statement: str, _p: Any, context: Any, _m: Any) -> None:
        if not trace.get_current_span().is_recording():
            return
        verb, summary = _summary(statement)
        context.kronrag_span = _tracer.start_span(
            summary,
            kind=SpanKind.CLIENT,
            attributes={
                "db.system.name": "postgresql",
                "db.operation.name": verb,
                "db.query.summary": summary,
            },
        )

    @event.listens_for(engine, "after_cursor_execute")
    def after(_c: Any, _u: Any, _s: str, _p: Any, context: Any, _m: Any) -> None:
        if started := getattr(context, "kronrag_span", None):
            started.end()

    @event.listens_for(engine, "handle_error")
    def error(failure: Any) -> None:
        if started := getattr(failure.execution_context, "kronrag_span", None):
            state = getattr(failure.original_exception, "sqlstate", None)
            started.set_attribute("error.type", state or type(failure.original_exception).__name__)
            started.set_status(Status(StatusCode.ERROR))
            started.end()
