"""Modelos: embeddings y respuestas. Un adaptador no conoce organizaciones ni la base de datos."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Protocol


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
