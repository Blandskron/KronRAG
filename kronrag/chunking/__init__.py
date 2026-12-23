"""Fragmentación. Pura: del texto y sus bloques salen trozos literales con posición (ADR-08)."""

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kronrag.extraction.model import Block

Strategy = Literal["structure", "recursive", "fixed"]


class ChunkingConfig(BaseModel):
    """Tamaños en caracteres (ADR-09)."""

    model_config = ConfigDict(extra="forbid")

    strategy: Strategy = "structure"
    size: int = Field(default=1200, ge=200, le=8000)
    overlap: int = Field(default=150, ge=0, le=2000)

    @model_validator(mode="after")
    def _smaller_overlap(self) -> ChunkingConfig:
        if self.overlap > self.size // 2:
            raise ValueError("El solape no puede superar la mitad del tamaño.")
        return self


@dataclass(slots=True)
class Piece:
    start: int
    end: int
    headings: list[str] = field(default_factory=list)
    # Lo que ayuda a entender el trozo y no está en él: secciones y cabecera de la tabla.
    context: str = ""
    page_start: int | None = None
    page_end: int | None = None


# De mejor a peor sitio para cortar. Los cierres incluyen los del español.
_PARAGRAPH = re.compile(r"\n\n")
_LINE = re.compile(r"\n")
_SENTENCE = re.compile(r"(?<=[.!?…。！？])[\"'»”)\]]*\s+|(?<=[。！？])")
_SPACE = re.compile(r"\s+")
_RECURSIVE = (_PARAGRAPH, _LINE, _SENTENCE, _SPACE)
_ROWS = (_LINE, _SPACE)
_FIXED = (_SPACE,)


def _cut(text: str, start: int, limit: int, separators: tuple[re.Pattern[str], ...]) -> int:
    """Último corte bueno antes de ``limit``, sin dejar un trozo de menos de la mitad."""
    floor = start + (limit - start) // 2
    for separator in separators:
        last = None
        for match in separator.finditer(text, floor, limit):
            last = match.end()
        if last is not None:
            return last
    return limit


def _split(
    text: str,
    start: int,
    end: int,
    size: int,
    overlap: int,
    separators: tuple[re.Pattern[str], ...],
) -> Iterator[tuple[int, int]]:
    position = start
    while position < end:
        while position < end and text[position].isspace():
            position += 1
        if position >= end:
            return
        stop = end if end - position <= size else _cut(text, position, position + size, separators)
        last = stop
        while last > position and text[last - 1].isspace():
            last -= 1
        yield position, last
        if stop >= end:
            return
        following = stop
        if overlap:
            # El solape empieza en una palabra entera.
            back = _SPACE.search(text, max(stop - overlap, position + 1), stop)
            if back and back.end() < stop:
                following = back.end()
        position = following


def _pages(blocks: list[Block], starts: list[int], piece: Piece) -> None:
    pages = []
    for block in blocks[max(bisect_right(starts, piece.start) - 1, 0) :]:
        if block.start >= piece.end:
            break
        if block.page is not None and block.end > piece.start:
            pages.append(block.page)
    if pages:
        piece.page_start, piece.page_end = min(pages), max(pages)


def _structure(text: str, blocks: list[Block], config: ChunkingConfig) -> Iterator[Piece]:
    path: list[tuple[int, str]] = []
    # Tramo abierto, y títulos que esperan contenido para no quedar solos.
    start: int | None = None
    end = 0
    waiting: list[Block] = []

    def close() -> Iterator[Piece]:
        nonlocal start
        if start is not None:
            yield Piece(start, end, [title for _, title in path])
        start = None

    for block in blocks:
        if block.kind == "heading":
            yield from close()
            while path and path[-1][0] >= block.level:
                path.pop()
            path.append((block.level, block.text))
            waiting.append(block)
            continue
        first = waiting[0].start if waiting else block.start
        # Títulos muy largos: se quedan en el contexto.
        if block.start - first > config.size // 2:
            first = block.start
        waiting = []
        table = block.kind == "table"
        if table or block.end - first > config.size:
            yield from close()
            separators = _ROWS if table or block.kind == "code" else _RECURSIVE
            overlap = 0 if table or block.kind == "code" else config.overlap
            header = block.text.partition("\n")[0]
            for low, high in _split(text, first, block.end, config.size, overlap, separators):
                piece = Piece(low, high, [title for _, title in path])
                if table and low >= block.start + len(header):
                    piece.context = header[:500]
                yield piece
            continue
        if start is not None and block.end - start > config.size:
            yield from close()
        if start is None:
            start = first
        end = block.end
    yield from close()
    if waiting:
        yield Piece(waiting[0].start, waiting[-1].end, [title for _, title in path])


def _plain(text: str, blocks: list[Block], config: ChunkingConfig) -> Iterator[Piece]:
    headings = [block for block in blocks if block.kind == "heading"]
    separators = _RECURSIVE if config.strategy == "recursive" else _FIXED
    path: list[tuple[int, str]] = []
    upcoming = 0
    for low, high in _split(text, 0, len(text), config.size, config.overlap, separators):
        while upcoming < len(headings) and headings[upcoming].start <= low:
            block = headings[upcoming]
            while path and path[-1][0] >= block.level:
                path.pop()
            path.append((block.level, block.text))
            upcoming += 1
        yield Piece(low, high, [title for _, title in path])


def chunk(text: str, blocks: list[Block], config: ChunkingConfig) -> list[Piece]:
    make = _structure if config.strategy == "structure" else _plain
    starts = [block.start for block in blocks]
    pieces = []
    for piece in make(text, blocks, config):
        body = text[piece.start : piece.end]
        if not body:
            continue
        section = " › ".join(title for title in piece.headings if title not in body)
        piece.context = "\n".join(part for part in (section, piece.context) if part)
        _pages(blocks, starts, piece)
        pieces.append(piece)
    return pieces
