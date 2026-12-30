"""Ensayo T3-14: layout y celdas de Docling, caracteres de Tesseract spa."""

import argparse
import json
import math
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from deploy.ocr_regions import ocr

Rect = tuple[int, int, int, int]


class LayoutError(ValueError):
    """Diagnóstico fijo sin contenido del documento."""


def pixels(box: dict[str, Any], page: tuple[float, float], size: tuple[int, int]) -> Rect:
    """Convierte las coordenadas en puntos del origen declarado a píxeles."""
    w, h = page
    if not (w > 0 and h > 0):
        raise LayoutError("Tamaño de página inválido.")
    left, top, right, bottom = (float(box[k]) for k in ("l", "t", "r", "b"))
    if not all(math.isfinite(v) for v in (left, top, right, bottom)):
        raise LayoutError("Coordenadas no finitas.")
    origin = box.get("coord_origin")
    if origin == "BOTTOMLEFT":
        top, bottom = h - top, h - bottom
    elif origin != "TOPLEFT":
        raise LayoutError("Origen de coordenadas desconocido.")
    x0 = max(0, math.floor(left * size[0] / w))
    x1 = min(size[0], math.ceil(right * size[0] / w))
    y0 = max(0, math.floor(top * size[1] / h))
    y1 = min(size[1], math.ceil(bottom * size[1] / h))
    if not (x0 < x1 and y0 < y1):
        raise LayoutError("Región vacía.")
    return x0, y0, x1, y1


def items(document: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """Conserva el orden del árbol; no se vuelve a leer texto dentro de una tabla."""
    seen = set()
    stack = list(reversed(document["body"]["children"]))
    while stack:
        ref = stack.pop()["$ref"]
        if ref in seen:
            raise LayoutError("Referencia repetida en el árbol de lectura.")
        seen.add(ref)
        prefix, group, ordinal = ref.split("/")
        if prefix != "#" or group not in ("texts", "tables", "groups", "pictures"):
            raise LayoutError("Referencia no admitida.")
        node = document[group][int(ordinal)]
        if node["self_ref"] != ref:
            raise LayoutError("Referencia incongruente.")
        if group in ("texts", "tables"):
            yield group, node
        if group != "tables":
            stack.extend(reversed(node.get("children", [])))


def extract(
    image: Image.Image,
    document: dict[str, Any],
    recognize: Callable[[Image.Image, int, bool], str] = ocr,
) -> tuple[str, list[list[list[str]]]]:
    page = document["pages"]["1"]["size"]
    extent = (float(page["width"]), float(page["height"]))
    image = ImageOps.autocontrast(image.convert("L"))
    parts: list[str] = []
    grids: list[list[list[str]]] = []

    def read(box: dict[str, Any], pad: int = 2) -> str:
        x0, y0, x1, y1 = pixels(box, extent, image.size)
        region = image.crop(
            (
                max(0, x0 - pad),
                max(0, y0 - pad),
                min(image.width, x1 + pad),
                min(image.height, y1 + pad),
            )
        )
        return " ".join(recognize(ImageOps.expand(region, border=12, fill=255), 6, False).split())

    for group, node in items(document):
        provenance = node["prov"]
        if len(provenance) != 1 or provenance[0]["page_no"] != 1:
            raise LayoutError("El ensayo requiere una región en la primera página.")
        if group == "texts":
            parts.append(read(provenance[0]["bbox"]))
            continue
        data = node["data"]
        rows, cols = data["num_rows"], data["num_cols"]
        if not (1 <= rows <= 100 and 1 <= cols <= 100):
            raise LayoutError("Forma de tabla no admitida.")
        cells: dict[tuple[int, int], str] = {}
        # No adivinar la estructura cuando el modelo no entrega una celda por
        # posición. En este ensayo solo hay tablas rectangulares, sin fusiones.
        for cell in data["table_cells"]:
            r, c = cell["start_row_offset_idx"], cell["start_col_offset_idx"]
            if (
                not (0 <= r < rows and 0 <= c < cols)
                or cell["end_row_offset_idx"] != r + 1
                or cell["end_col_offset_idx"] != c + 1
                or (r, c) in cells
            ):
                raise LayoutError("Celda duplicada, fusionada o fuera de la tabla.")
            if not cell.get("bbox"):
                raise LayoutError("Falta geometría de celda.")
            cells[r, c] = read(cell["bbox"], pad=0)
        if len(cells) != rows * cols:
            raise LayoutError("Faltan celdas en el modelo.")
        table = [[cells[r, c] for c in range(cols)] for r in range(rows)]
        grids.append(table)
        parts.append(" ".join(cell for row in table for cell in row if cell))
    if not parts:
        raise LayoutError("No hay regiones de lectura.")
    return " ".join(part for part in parts if part), grids


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    args = parser.parse_args()
    try:
        with Image.open(args.page) as raster:
            text, tables = extract(raster, json.load(sys.stdin))
    except (ValueError, KeyError, TypeError, IndexError) as error:
        print(
            json.dumps(
                {"error": str(error) if isinstance(error, LayoutError) else type(error).__name__}
            )
        )
    else:
        print(json.dumps({"text": text, "grids": tables}, ensure_ascii=False))
