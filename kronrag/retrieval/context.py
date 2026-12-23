"""Contexto para un modelo: pasajes numerados dentro de un presupuesto de tokens."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select

from kronrag.core.db import transaction
from kronrag.core.models import DocumentVersion
from kronrag.core.text import estimate_tokens
from kronrag.retrieval.service import Passage


@dataclass(slots=True)
class Source:
    """Un tramo literal de un documento, citable por su número."""

    number: int
    passage: Passage
    text: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    chunk_ids: list[uuid.UUID]
    tokens: int

    @property
    def location(self) -> str:
        """Título, sección y página, para quien lee la cita."""
        parts = [self.passage.title, *self.passage.headings[-2:]]
        if self.page_start is not None:
            last = f"-{self.page_end}" if self.page_end != self.page_start else ""
            parts.append(f"p. {self.page_start}{last}")
        return " › ".join(dict.fromkeys(parts))


def _merge(passages: list[Passage], texts: dict[uuid.UUID, str]) -> list[Source]:
    """Une los pasajes que se solapan o se tocan. El texto sigue siendo literal (ADR-08)."""
    groups: list[list[Passage]] = []
    by_position = sorted(passages, key=lambda p: (str(p.version_id), p.char_start))
    for passage in by_position:
        last = groups[-1] if groups else None
        if (
            last
            and last[0].version_id == passage.version_id
            and passage.char_start <= max(p.char_end for p in last) + 2
        ):
            last.append(passage)
        else:
            groups.append([passage])
    order = {passage.chunk_id: rank for rank, passage in enumerate(passages)}
    groups.sort(key=lambda group: min(order[p.chunk_id] for p in group))
    sources = []
    for group in groups:
        best = min(group, key=lambda p: order[p.chunk_id])
        start = min(p.char_start for p in group)
        end = max(p.char_end for p in group)
        pages = [n for p in group for n in (p.page_start, p.page_end) if n is not None]
        sources.append(
            Source(
                number=0,
                passage=best,
                text=texts[best.version_id][start:end] if len(group) > 1 else best.text,
                char_start=start,
                char_end=end,
                page_start=min(pages, default=None),
                page_end=max(pages, default=None),
                chunk_ids=[p.chunk_id for p in group],
                tokens=0,
            )
        )
    return sources


def build(passages: list[Passage], *, max_tokens: int) -> tuple[list[Source], bool]:
    """Los mejores que quepan, y si alguno quedó fuera. No se recorta ninguno a la mitad."""
    texts: dict[uuid.UUID, str] = {}
    versions = {passage.version_id for passage in passages}
    if len(versions) < len(passages):
        with transaction() as session:
            rows = session.execute(
                select(DocumentVersion.id, DocumentVersion.text).where(
                    DocumentVersion.id.in_(versions)
                )
            )
            texts = {row.id: row.text or "" for row in rows}
        # Borrado entre la búsqueda y ahora: ya no se entrega.
        passages = [passage for passage in passages if passage.version_id in texts]
    kept: list[Source] = []
    used = 0
    truncated = False
    for source in _merge(passages, texts):
        cost = estimate_tokens(source.text) + estimate_tokens(source.location) + 12
        if used + cost > max_tokens:
            truncated = True
            continue
        used += cost
        source.tokens = cost
        source.number = len(kept) + 1
        kept.append(source)
    return kept, truncated
