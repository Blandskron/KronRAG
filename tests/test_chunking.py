"""Propiedades que toda estrategia cumple, y las propias de cada una."""

import random

import pytest

from kronrag.chunking import ChunkingConfig, chunk
from kronrag.core.text import clean, estimate_tokens
from kronrag.extraction.formats import markdown
from kronrag.extraction.model import Block, assemble


def _document(seed):
    dice = random.Random(seed)
    words = [
        "casa",
        "río",
        "según",
        "«cita»",
        "123",
        "palabra-larguísima.",
        "¿Qué?",
        "sí,",
        "no;",
        "fin.\n",
    ]
    blocks = []
    for _ in range(dice.randint(1, 40)):
        kind = dice.choice(["heading", "paragraph", "paragraph", "list", "table", "code"])
        length = dice.randint(1, 8) if kind == "heading" else dice.randint(1, 400)
        body = clean(" ".join(dice.choices(words, k=length)))
        if dice.random() < 0.05:
            body = "x" * 3000
        level = dice.randint(1, 4) if kind == "heading" else 0
        text = body.replace("\n", " ") if kind == "heading" else body
        blocks.append(Block(kind, text, level, page=len(blocks) // 5 + 1))
    return assemble(blocks)


@pytest.mark.parametrize("strategy", ["structure", "recursive", "fixed"])
def test_nothing_is_lost_and_nothing_is_too_big(strategy):
    for seed in range(60):
        text, blocks = _document(seed)
        config = ChunkingConfig(strategy=strategy, size=300, overlap=50)
        pieces = chunk(text, blocks, config)
        covered = set()
        for piece in pieces:
            assert 0 < piece.end - piece.start <= config.size, (seed, strategy)
            assert piece.page_start is not None
            assert piece.page_start <= piece.page_end
            covered.update(range(piece.start, piece.end))
        missing = {n for n, c in enumerate(text) if not c.isspace()} - covered
        # ``structure`` deja en el contexto un título demasiado largo para ir con su texto.
        titles = {n for b in blocks if b.kind == "heading" for n in range(b.start, b.end)}
        assert missing <= (titles if strategy == "structure" else set()), (seed, strategy)
        starts = [piece.start for piece in pieces]
        assert starts == sorted(set(starts))


def _pieces(source, **config):
    text, blocks = assemble(markdown(source.encode()).blocks)
    pieces = chunk(text, blocks, ChunkingConfig(**config))
    return [(text[p.start : p.end], p.headings, p.context) for p in pieces]


def test_structure_keeps_sections_apart():
    source = "# Guía\n\n## Uno\n\nTexto uno.\n\nMás uno.\n\n## Dos\n\nTexto dos."
    assert _pieces(source) == [
        ("Guía\n\nUno\n\nTexto uno.\n\nMás uno.", ["Guía", "Uno"], ""),
        ("Dos\n\nTexto dos.", ["Guía", "Dos"], "Guía"),
    ]


def test_long_tables_repeat_their_header_as_context():
    rows = "\n".join(f"| Producto {n} | {n * 10} euros |" for n in range(40))
    pieces = _pieces(f"# Tarifas\n\n| Nombre | Precio |\n|---|---|\n{rows}", size=300)
    assert len(pieces) > 2
    for text, _, context in pieces[1:]:
        assert context == "Tarifas\nNombre | Precio"
        # Las filas no se parten.
        assert all(line.count("|") == 1 for line in text.split("\n"))


def test_cuts_at_sentences():
    source = " ".join(f"Esta es la frase número {n}." for n in range(40))
    assert all(text.endswith(".") for text, _, _ in _pieces(source, size=250, overlap=0))


def test_invalid_overlap():
    with pytest.raises(ValueError, match="mitad"):
        ChunkingConfig(size=200, overlap=150)


def test_token_estimate_is_not_low():
    assert estimate_tokens("") == 0
    assert estimate_tokens("hola mundo") >= 2
    assert estimate_tokens("日本語の文章") >= 6


def test_clean_removes_hidden_text():
    assert clean("a\u200bb\u202ec\U000e0041d\x00\ufeff") == "abcd"
    # Las que cambian el significado se quedan.
    assert clean("می\u200cخواهم") == "می\u200cخواهم"
