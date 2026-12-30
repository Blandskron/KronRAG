"""Candidato experimental: detectar celdas por líneas o alineación, leer por región."""

import argparse
import csv
import io
import itertools
import json
import statistics
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

from deploy.ocr_geometry import Grid, detect


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self) -> float:
        return (self.top + self.bottom) / 2

    @property
    def height(self) -> int:
        return self.bottom - self.top


def words(tsv: str) -> list[Box]:
    result = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        if row["level"] != "5" or not row["text"].strip():
            continue
        x, y, w, h = (int(row[name]) for name in ("left", "top", "width", "height"))
        if w > 0 and h > 0:
            result.append(Box(x, y, x + w, y + h))
    return result


def aligned_grid(boxes: list[Box], width: int, height: int) -> Grid | None:
    """Agrupa renglones visuales y busca separadores comunes sin conocer el texto.

    Conservador: solo tablas rectangulares de al menos 3 columnas y 3 renglones,
    con espacios entre celdas mayores que el espaciado de palabras. No decide
    sobre tablas con celdas multilínea, fusionadas o vacías.
    """
    if not boxes:
        return None
    scale = statistics.median(box.height for box in boxes)
    rows: list[list[Box]] = []
    for box in sorted(boxes, key=lambda box: box.center):
        if rows and abs(box.center - statistics.median(b.center for b in rows[-1])) <= scale * 0.65:
            rows[-1].append(box)
        else:
            rows.append([box])
    segments = []
    for row in rows:
        groups: list[Box] = []
        for box in sorted(row, key=lambda b: b.left):
            if groups and box.left - groups[-1].right < scale * 1.65:
                old = groups.pop()
                groups.append(
                    Box(
                        old.left,
                        min(old.top, box.top),
                        max(old.right, box.right),
                        max(old.bottom, box.bottom),
                    )
                )
            else:
                groups.append(box)
        segments.append(groups)
    candidates: list[Grid] = []
    for start, first in enumerate(segments):
        n = len(first)
        if n < 3:
            continue
        lefts = [cell.right for cell in first[:-1]]
        rights = [cell.left for cell in first[1:]]
        end = start + 1
        for nxt in segments[end:]:
            if len(nxt) != n:
                break
            last = segments[end - 1]
            if min(b.top for b in nxt) - max(b.bottom for b in last) > scale * 5:
                break
            lower = [max(a, b.right) for a, b in zip(lefts, nxt[:-1], strict=True)]
            upper = [min(a, b.left) for a, b in zip(rights, nxt[1:], strict=True)]
            if any(b - a < scale * 0.5 for a, b in zip(lower, upper, strict=True)):
                break
            lefts, rights = lower, upper
            end += 1
        if end - start < 3:
            continue
        block = segments[start:end]
        pad = max(4, round(scale * 0.6))
        xs = (
            max(0, min(r[0].left for r in block) - pad),
            *((a + b) // 2 for a, b in zip(lefts, rights, strict=True)),
            min(width, max(r[-1].right for r in block) + pad),
        )
        ys = (
            max(0, min(b.top for b in block[0]) - pad),
            *(
                (max(b.bottom for b in a) + min(b.top for b in b_row)) // 2
                for a, b_row in itertools.pairwise(block)
            ),
            min(height, max(b.bottom for b in block[-1]) + pad),
        )
        if all(a < b for a, b in itertools.pairwise(xs)) and all(
            a < b for a, b in itertools.pairwise(ys)
        ):
            candidates.append(Grid(xs, ys))
    return max(candidates, key=lambda grid: (len(grid.ys), len(grid.xs)), default=None)


def ocr(image: Image.Image, psm: int, tsv: bool = False) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    command = ["tesseract", "stdin", "stdout", "-l", "spa", "--psm", str(psm)]
    if tsv:
        command.append("tsv")
    result = subprocess.run(
        command, input=buffer.getvalue(), capture_output=True, check=True, timeout=120
    )
    return result.stdout.decode("utf-8")


def extract(
    image: Image.Image, recognize: Callable[[Image.Image, int, bool], str] = ocr
) -> tuple[str, list[list[list[str]]]]:
    # Solo una tabla por página, sin regiones laterales: las otras se quedan sin
    # estructura explícita; nunca inferir una celda de una etiqueta de prueba.
    image = ImageOps.autocontrast(image.convert("L"))
    grids = detect(image)
    ruled = len(grids) == 1
    if not grids:
        inferred = aligned_grid(words(recognize(image, 11, True)), *image.size)
        grids = [inferred] if inferred else []
    if len(grids) != 1:
        return recognize(image, 3, False).strip(), []
    grid = grids[0]
    # No perder texto al lado de la tabla: se abandona la estructura si hay
    # palabras laterales dentro de la banda de la tabla.
    observed = words(recognize(image, 11, True))
    if any(
        grid.ys[0] <= b.center <= grid.ys[-1] and (b.right < grid.xs[0] or b.left > grid.xs[-1])
        for b in observed
    ):
        return recognize(image, 3, False).strip(), []
    pad = 5 if ruled else 0
    table = []
    for top, bottom in zip(grid.ys, grid.ys[1:], strict=False):
        row = []
        for left, right in zip(grid.xs, grid.xs[1:], strict=False):
            if right - left <= 2 * pad or bottom - top <= 2 * pad:
                return recognize(image, 3, False).strip(), []
            cell = image.crop((left + pad, top + pad, right - pad, bottom - pad))
            row.append(
                " ".join(recognize(ImageOps.expand(cell, border=12, fill=255), 6, False).split())
            )
        table.append(row)
    parts = []
    if grid.ys[0] > 0:
        parts.append(recognize(image.crop((0, 0, image.width, grid.ys[0])), 3, False).strip())
    parts.append(" ".join(cell for row in table for cell in row))
    if grid.ys[-1] < image.height:
        parts.append(
            recognize(image.crop((0, grid.ys[-1], image.width, image.height)), 3, False).strip()
        )
    return " ".join(part for part in parts if part), [table]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    args = parser.parse_args()
    with Image.open(args.page) as page:
        text, tables = extract(page)
    print(json.dumps({"text": text, "grids": tables}, ensure_ascii=False))
