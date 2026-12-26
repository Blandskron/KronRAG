"""Modelos: embeddings y respuestas. Un adaptador no conoce organizaciones ni la base de datos."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from opentelemetry.trace import SpanKind

from kronrag.core import tracing


@dataclass(frozen=True, slots=True)
class Target:
    """Adónde se llama y con qué. ``api_key`` nunca se escribe en un registro."""

    base_url: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    query_prefix: str = ""
    document_prefix: str = ""
    batch: int = 32
    # Se envía al proveedor solo si se fijó: muchos lo rechazan.
    request_dimensions: int | None = None


@dataclass(slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@contextmanager
def call(operation: str, target: Target, usage: Usage, *, current: bool = True) -> Iterator[None]:
    """Un tramo por llamada: qué modelo, dónde y cuántos tokens. Ni lo enviado ni lo recibido."""
    host = httpx.URL(target.base_url).host
    attributes = {
        "gen_ai.operation.name": operation,
        # La convención no nombra los servicios que hablan el protocolo de otro.
        "gen_ai.provider.name": "openai_compatible" if host else "kronrag",
        "gen_ai.request.model": target.model,
    }
    if host:
        attributes["server.address"] = host
    kind = SpanKind.CLIENT if host else SpanKind.INTERNAL
    name = f"{operation} {target.model}"
    with tracing.span(name, attributes, kind=kind, current=current) as span:
        yield
        if usage.input_tokens is not None:
            span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
        if usage.output_tokens is not None:
            span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)


class EmbeddingModel(Protocol):
    usage: Usage

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    def rerank(self, query: str, texts: list[str], *, timeout: float) -> list[float]:
        """Una nota por texto, en el mismo orden. Solo se comparan entre sí."""
        ...


class ChatModel(Protocol):
    usage: Usage

    def stream(self, messages: list[dict[str, str]], *, max_tokens: int) -> Iterator[str]: ...
