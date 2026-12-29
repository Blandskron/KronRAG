"""Puerto de almacenamiento vectorial (ADR-04). PostgreSQL es siempre la fuente de verdad."""

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class Visibility:
    """Lo que una consulta puede ver. Se aplica dentro del motor, nunca después (ADR-14)."""

    organization_id: uuid.UUID
    principals: tuple[str, ...] = ()
    # Ya validados por ``retrieval.filters``.
    filters: dict[str, Any] = field(default_factory=dict)
    document_ids: tuple[uuid.UUID, ...] = ()
    external_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Hit:
    chunk_id: uuid.UUID
    # Cuanto mayor, mejor. Solo se compara con otros de su misma señal e índice.
    score: float


@dataclass(frozen=True, slots=True)
class IndexRef:
    id: uuid.UUID
    dimensions: int
    approximate: bool


class VectorStore(Protocol):
    """Contrato de un motor. ``score`` es la similitud coseno, de -1 a 1."""

    def add(
        self, session: Session, index: IndexRef, rows: list[tuple[uuid.UUID, list[float]]]
    ) -> None: ...

    def search(
        self,
        session: Session,
        index: IndexRef,
        vector: list[float],
        *,
        limit: int,
        visibility: Visibility,
    ) -> list[Hit]: ...

    def optimize(self, index: IndexRef) -> bool:
        """Prepara un índice grande. Devuelve si desde ahora la búsqueda es aproximada."""
        ...

    def drop(self, index_id: uuid.UUID) -> None:
        """Retira lo que el motor guarde aparte de las filas."""
        ...
