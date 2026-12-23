"""Modelo intermedio: bloques con tipo, página y nivel. Puro."""

from dataclasses import dataclass, field
from typing import Any, Literal

BlockKind = Literal["heading", "paragraph", "list", "table", "code"]


class ExtractionError(Exception):
    """El documento no se puede leer. Reintentar no lo arregla."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(slots=True)
class Block:
    kind: BlockKind
    text: str
    # Solo títulos: 1 es el más alto.
    level: int = 0
    page: int | None = None
    # Posición en el texto del documento. La pone ``assemble``.
    start: int = 0
    end: int = 0


@dataclass(slots=True)
class Extracted:
    blocks: list[Block]
    title: str | None = None
    pages: int | None = None
    warnings: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)


SEPARATOR = "\n\n"


def assemble(blocks: list[Block]) -> tuple[str, list[Block]]:
    """Une los bloques en un texto y anota dónde quedó cada uno."""
    kept, parts, position = [], [], 0
    for block in blocks:
        if not block.text:
            continue
        block.start, block.end = position, position + len(block.text)
        position = block.end + len(SEPARATOR)
        kept.append(block)
        parts.append(block.text)
    return SEPARATOR.join(parts), kept
