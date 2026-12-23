"""Un extractor por formato: bytes → bloques. Sin red, base de datos ni configuración.

Ninguno sigue enlaces, imágenes ni entidades externas del documento.
"""

import csv
import io
import json
import re
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from kronrag.core.text import clean
from kronrag.extraction.detect import TYPES
from kronrag.extraction.model import Block, Extracted, ExtractionError

_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st"})


def _decode(data: bytes) -> tuple[str, list[str]]:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace"), []
    try:
        return data.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), ["No es UTF-8: se leyó como Windows-1252."]


def _row(cells: Iterable[object]) -> str:
    texts = (clean("" if cell is None else str(cell)).replace("\n", " ") for cell in cells)
    return " | ".join(text.replace("|", "¦") for text in texts)


def _table(rows: Iterable[Iterable[object]], page: int | None = None) -> Block | None:
    """La primera línea es la cabecera. Las filas vacías no cuentan."""
    lines = [line for row in rows if (line := _row(row)).strip(" |")]
    return Block("table", "\n".join(lines), page=page) if lines else None


def _paragraphs(text: str, page: int | None = None) -> Iterator[Block]:
    for part in re.split(r"\n\s*\n", text):
        if cleaned := clean(part):
            yield Block("paragraph", cleaned, page=page)


def plain(data: bytes) -> Extracted:
    text, warnings = _decode(data)
    return Extracted(list(_paragraphs(text.replace("\r\n", "\n"))), warnings=warnings)


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
_ITEM = re.compile(r"^\s*([-*+]|\d+[.)])\s+")
_RULE = re.compile(r"^\s*\|?[\s:|-]*-{2,}[\s:|-]*\|?\s*$")


def markdown(data: bytes) -> Extracted:
    text, warnings = _decode(data)
    text = text.replace("\r\n", "\n")
    # La cabecera YAML son metadatos, no contenido.
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S)
    blocks: list[Block] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        if len(pending) > 1 and "|" in pending[0] and _RULE.match(pending[1]):
            rows = (line.strip().strip("|").split("|") for line in [pending[0], *pending[2:]])
            table = _table(rows)
            if table:
                blocks.append(table)
        elif cleaned := clean("\n".join(pending)):
            blocks.append(Block("list" if _ITEM.match(pending[0]) else "paragraph", cleaned))
        pending.clear()

    fence: str | None = None
    for line in text.split("\n"):
        if fence is not None:
            if line.strip().startswith(fence) and not line.strip().strip(fence[0]):
                if code := clean("\n".join(pending), keep_layout=True):
                    blocks.append(Block("code", code))
                pending.clear()
                fence = None
            else:
                pending.append(line)
        elif opening := _FENCE.match(line):
            flush()
            fence = opening[1]
        elif heading := _HEADING.match(line):
            flush()
            if title := clean(heading[2]):
                blocks.append(Block("heading", title, level=len(heading[1])))
        elif not line.strip():
            flush()
        else:
            pending.append(line)
    flush()
    first = next((b.text for b in blocks if b.kind == "heading"), None)
    return Extracted(blocks, title=first, warnings=warnings)


_SKIPPED = ["script", "style", "noscript", "template", "svg", "iframe", "nav", "form", "button"]
_HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])", re.I)
_CONTAINERS = {"p", "div", "section", "article", "blockquote", "dd", "dt", "figcaption", "main"}


def html(data: bytes) -> Extracted:
    from bs4 import BeautifulSoup
    from bs4.element import Comment, NavigableString, Tag

    soup = BeautifulSoup(data, "html.parser")
    title = clean(soup.title.get_text()) if soup.title else None
    for tag in soup(_SKIPPED):
        tag.decompose()
    # Lo que una persona no ve no debe llegar a un modelo.
    for tag in soup.find_all(
        lambda t: (
            t.has_attr("hidden")
            or t.get("aria-hidden") == "true"
            or bool(_HIDDEN.search(str(t.get("style", ""))))
        )
    ):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    blocks: list[Block] = []
    inline: list[str] = []

    def flush() -> None:
        if text := clean(re.sub(r"\s+", " ", "".join(inline))):
            blocks.append(Block("paragraph", text))
        inline.clear()

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                inline.append(str(child))
            elif not isinstance(child, Tag):
                continue
            elif re.fullmatch(r"h[1-6]", child.name):
                flush()
                if text := clean(child.get_text(" ")).replace("\n", " "):
                    blocks.append(Block("heading", text, level=int(child.name[1])))
            elif child.name == "table":
                flush()
                rows = [
                    [cell.get_text(" ") for cell in row.find_all(["th", "td"])]
                    for row in child.find_all("tr")
                ]
                if table := _table(rows):
                    blocks.append(table)
            elif child.name in ("ul", "ol"):
                flush()
                items = (
                    clean(item.get_text(" ")).replace("\n", " ")
                    for item in child.find_all("li", recursive=False)
                )
                if text := "\n".join(f"- {item}" for item in items if item):
                    blocks.append(Block("list", text))
            elif child.name == "pre":
                flush()
                if code := clean(child.get_text(), keep_layout=True):
                    blocks.append(Block("code", code))
            elif child.name == "br":
                inline.append(" ")
            elif child.name in _CONTAINERS or child.find(_blocks):
                flush()
                walk(child)
                flush()
            else:
                inline.append(child.get_text(" "))

    walk(root)
    flush()
    first = next((b.text for b in blocks if b.kind == "heading"), None)
    return Extracted(blocks, title=title or first)


_blocks = [*_CONTAINERS, "table", "ul", "ol", "pre", "h1", "h2", "h3", "h4", "h5", "h6"]


def delimited(data: bytes) -> Extracted:
    text, warnings = _decode(data)
    csv.field_size_limit(10_000_000)
    try:
        dialect: Any = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    table = _table(csv.reader(io.StringIO(text), dialect))
    return Extracted([table] if table else [], warnings=warnings)


def _flatten(value: object, path: str = "") -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _flatten(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        if all(not isinstance(item, dict | list) for item in value):
            yield f"{path}: {', '.join(str(item) for item in value)}"
        else:
            for number, item in enumerate(value, 1):
                yield from _flatten(item, f"{path}[{number}]")
    elif value is not None and value != "":
        yield f"{path}: {value}" if path else str(value)


def json_document(data: bytes) -> Extracted:
    text, warnings = _decode(data)
    try:
        value = json.loads(text)
        # Una lista es un registro por elemento; un objeto, un bloque por clave.
        parts: Iterable[object] = (
            value
            if isinstance(value, list)
            else [{key: item} for key, item in value.items()]
            if isinstance(value, dict)
            else [value]
        )
        blocks = [
            Block("paragraph", joined)
            for part in parts
            if (joined := clean("\n".join(_flatten(part))))
        ]
    except (ValueError, RecursionError) as error:
        raise ExtractionError("invalid_document", "El JSON no es válido.") from error
    return Extracted(blocks, warnings=warnings)


def xml(data: bytes) -> Extracted:
    from xml.etree.ElementTree import Element, ParseError

    from defusedxml import DefusedXmlException
    from defusedxml.ElementTree import fromstring

    def name(tag: str) -> str:
        return tag.rpartition("}")[2]

    def lines(node: Element, path: str) -> Iterator[str]:
        for key, value in node.attrib.items():
            yield f"{path}@{name(key)}: {value}"
        if node.text and node.text.strip():
            yield f"{path}: {node.text.strip()}"
        for child in node:
            yield from lines(child, f"{path}.{name(child.tag)}")
            if child.tail and child.tail.strip():
                yield f"{path}: {child.tail.strip()}"

    try:
        root = fromstring(data)
        parts = list(root) if len(root) else [root]
        blocks = [
            Block("paragraph", joined)
            for part in parts
            if (joined := clean("\n".join(lines(part, name(part.tag)))))
        ]
    except DefusedXmlException as error:
        detail = "El XML define entidades, que no se admiten."
        raise ExtractionError("unsafe_document", detail) from error
    except (ParseError, RecursionError, ValueError) as error:
        raise ExtractionError("invalid_document", "El XML no es válido.") from error
    return Extracted(blocks)


def pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ExtractionError("encrypted", "El PDF está protegido con contraseña.")
        titles = _outline(reader)
        blocks: list[Block] = []
        empty: list[int] = []
        for number, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").translate(_LIGATURES)
            # Palabra partida al final de la línea.
            text = re.sub(r"(?<=[a-záéíóúñü])-\n(?=[a-záéíóúñü])", "", text)
            found = list(_pdf_blocks(text, number, titles))
            blocks += found
            if not found:
                empty.append(number)
        meta = reader.metadata
        title = clean(str(meta.title)) if meta and meta.title else None
        pages = len(reader.pages)
    except (PyPdfError, ValueError, KeyError, TypeError, RecursionError) as error:
        raise ExtractionError("invalid_document", "El PDF está dañado.") from error
    if not blocks:
        raise ExtractionError(
            "no_text", "El PDF no tiene texto: parece escaneado y todavía no hay OCR."
        )
    warnings = []
    if empty:
        listed = ", ".join(map(str, empty[:20])) + ("…" if len(empty) > 20 else "")
        warnings.append(f"Páginas sin texto, quizá escaneadas: {listed}.")
    return Extracted(blocks, title=title or None, pages=pages, warnings=warnings)


def _key(text: str) -> str:
    return re.sub(r"\W+", "", text).casefold()


def _outline(reader: Any) -> dict[tuple[int, str], int]:
    """Títulos del índice del PDF, por página. Muchos no lo traen, y algunos lo traen roto."""
    found: dict[tuple[int, str], int] = {}

    def walk(items: list[Any], level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            number = reader.get_destination_page_number(item)
            if number is not None and (key := _key(str(item.title))):
                found[number + 1, key] = min(level, 6)

    try:
        walk(reader.outline, 1)
    except Exception:
        return {}
    return found


def _pdf_blocks(text: str, page: int, titles: dict[tuple[int, str], int]) -> Iterator[Block]:
    pending: list[str] = []
    for line in text.split("\n"):
        level = titles.get((page, _key(line))) if line.strip() else None
        if level is None:
            pending.append(line)
            continue
        yield from _paragraphs("\n".join(pending), page)
        pending.clear()
        yield Block("heading", clean(line), level=level, page=page)
    yield from _paragraphs("\n".join(pending), page)


def docx(data: bytes) -> Extracted:
    import docx as library
    from docx.table import Table

    document = library.Document(io.BytesIO(data))
    blocks: list[Block] = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            if table := _table([cell.text for cell in row.cells] for row in item.rows):
                blocks.append(table)
            continue
        text = clean(item.text)
        if not text:
            continue
        style = (item.style.name or "") if item.style is not None else ""
        if match := re.fullmatch(r"Heading (\d)", style):
            blocks.append(Block("heading", text.replace("\n", " "), level=min(int(match[1]), 6)))
        elif style == "Title":
            blocks.append(Block("heading", text.replace("\n", " "), level=1))
        elif style.startswith("List") and blocks and blocks[-1].kind == "list":
            blocks[-1].text += f"\n- {text}"
        elif style.startswith("List"):
            blocks.append(Block("list", f"- {text}"))
        else:
            blocks.append(Block("paragraph", text))
    return Extracted(blocks, title=clean(document.core_properties.title or "") or None)


def pptx(data: bytes) -> Extracted:
    import pptx as library

    deck = library.Presentation(io.BytesIO(data))
    blocks: list[Block] = []
    for number, slide in enumerate(deck.slides, 1):
        title = slide.shapes.title
        if title is not None and (text := clean(title.text_frame.text)):
            blocks.append(Block("heading", text.replace("\n", " "), level=1, page=number))
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                continue
            if shape.has_text_frame and (text := clean(shape.text_frame.text)):
                blocks.append(Block("paragraph", text, page=number))
            elif shape.has_table:
                rows = ([cell.text for cell in row.cells] for row in shape.table.rows)
                if table := _table(rows, number):
                    blocks.append(table)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            if notes is not None and (text := clean(notes.text)):
                blocks.append(Block("paragraph", text, page=number))
    title_text = clean(deck.core_properties.title or "") or None
    return Extracted(blocks, title=title_text, pages=len(deck.slides))


def xlsx(data: bytes) -> Extracted:
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    blocks: list[Block] = []
    for number, sheet in enumerate(book.worksheets, 1):
        # Oculta para una persona: no se indexa sin que lo sepa.
        if sheet.sheet_state != "visible":
            continue
        # Algunos programas declaran mal el tamaño de la hoja.
        sheet.reset_dimensions()
        if table := _table(sheet.iter_rows(values_only=True), number):
            blocks += [Block("heading", clean(sheet.title), level=1, page=number), table]
    hidden = sum(sheet.sheet_state != "visible" for sheet in book.worksheets)
    warnings = [f"Hojas ocultas sin indexar: {hidden}."] if hidden else []
    return Extracted(blocks, pages=len(book.worksheets), warnings=warnings)


EXTRACTORS: dict[str, Callable[[bytes], Extracted]] = {
    TYPES[".txt"]: plain,
    TYPES[".md"]: markdown,
    TYPES[".html"]: html,
    TYPES[".csv"]: delimited,
    TYPES[".tsv"]: delimited,
    TYPES[".json"]: json_document,
    TYPES[".xml"]: xml,
    TYPES[".pdf"]: pdf,
    TYPES[".docx"]: docx,
    TYPES[".pptx"]: pptx,
    TYPES[".xlsx"]: xlsx,
}


def extract(media_type: str, data: bytes) -> Extracted:
    try:
        return EXTRACTORS[media_type](data)
    except ExtractionError, MemoryError:
        raise
    except Exception as error:
        # Las bibliotecas fallan de muchas formas ante un archivo roto.
        detail = f"No se pudo leer el documento ({type(error).__name__})."
        raise ExtractionError("invalid_document", detail) from error
