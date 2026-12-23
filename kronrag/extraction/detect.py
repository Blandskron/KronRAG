"""Tipo de un archivo: la extensión propone y el contenido confirma."""

import io
import zipfile
from pathlib import PurePath

from kronrag.core.errors import Unsupported

_OOXML = "application/vnd.openxmlformats-officedocument."
TYPES = {
    ".pdf": "application/pdf",
    ".docx": f"{_OOXML}wordprocessingml.document",
    ".xlsx": f"{_OOXML}spreadsheetml.sheet",
    ".pptx": f"{_OOXML}presentationml.presentation",
    ".txt": "text/plain",
    ".log": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".xml": "application/xml",
}
_MARKERS = {
    TYPES[".docx"]: "word/document.xml",
    TYPES[".xlsx"]: "xl/workbook.xml",
    TYPES[".pptx"]: "ppt/presentation.xml",
}
_ALIASES = {
    "text/xml": "application/xml",
    "application/xhtml+xml": "text/html",
    "text/x-markdown": "text/markdown",
}
SUPPORTED = frozenset(TYPES.values())

_MAX_ENTRIES = 10_000
_MAX_EXPANDED = 1024 * 1024 * 1024
_MAX_RATIO = 200


def _check_zip(data: bytes, media_type: str) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError) as error:
        raise Unsupported("El archivo está dañado o no es del tipo que dice.") from error
    expanded = sum(entry.file_size for entry in entries)
    # Las cabeceras pueden mentir: el límite de memoria de la extracción es la segunda barrera.
    if (
        len(entries) > _MAX_ENTRIES
        or expanded > _MAX_EXPANDED
        or (expanded > 20_000_000 and expanded > _MAX_RATIO * len(data))
    ):
        raise Unsupported("El archivo se expande demasiado.", code="archive_bomb")
    if _MARKERS[media_type] not in {entry.filename for entry in entries}:
        raise Unsupported("El contenido no coincide con la extensión.", code="type_mismatch")


def media_type(filename: str, data: bytes, declared: str | None = None) -> str:
    """Tipo comprobado, o ``Unsupported``. ``declared`` solo se usa sin extensión conocida."""
    found = TYPES.get(PurePath(filename).suffix.lower())
    if found is None and declared:
        plain = declared.split(";")[0].strip().lower()
        plain = _ALIASES.get(plain, plain)
        found = plain if plain in SUPPORTED else None
    if found is None:
        accepted = ", ".join(sorted(suffix[1:] for suffix in TYPES))
        raise Unsupported(f"Tipo de archivo no admitido. Se admiten: {accepted}.")
    if found == TYPES[".pdf"]:
        if b"%PDF-" not in data[:1024]:
            raise Unsupported("El contenido no es un PDF.", code="type_mismatch")
    elif found in _MARKERS:
        _check_zip(data, found)
    elif data[:4] in (b"PK\x03\x04", b"%PDF", b"\x7fELF", b"\xd0\xcf\x11\xe0") or (
        b"\x00" in data[:4096] and data[:2] not in (b"\xff\xfe", b"\xfe\xff")
    ):
        raise Unsupported("El contenido no es texto.", code="type_mismatch")
    return found
