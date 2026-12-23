"""Reciprocal Rank Fusion. Pura."""

import uuid
from collections import defaultdict
from collections.abc import Iterable

from kronrag.stores import Hit


def fuse(rankings: Iterable[tuple[float, list[Hit]]], *, k: int) -> list[tuple[uuid.UUID, float]]:
    """``rankings``: peso y resultados ordenados. Solo cuenta la posición (ADR-07)."""
    scores: dict[uuid.UUID, float] = defaultdict(float)
    for weight, hits in rankings:
        for rank, hit in enumerate(hits, 1):
            scores[hit.chunk_id] += weight / (k + rank)
    # A igual puntuación, por identificador: la misma consulta da siempre el mismo orden.
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))
