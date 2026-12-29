"""Experimento de geometría de tablas: cuadrículas trazadas y cajas OCR, no plantillas."""

import argparse
import csv
import io
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image


@dataclass(frozen=True, slots=True)
class Line:
    axis: int
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Grid:
    xs: tuple[int, ...]
    ys: tuple[int, ...]

    def cell(self, x: int, y: int) -> tuple[int, int] | None:
        for row, (top, bottom) in enumerate(zip(self.ys, self.ys[1:], strict=False)):
            if top < y < bottom:
                for col, (left, right) in enumerate(zip(self.xs, self.xs[1:], strict=False)):
                    if left < x < right:
                        return row, col
        return None


def _near(a: int, b: int, tolerance: int = 8) -> bool:
    return abs(a - b) <= tolerance


def lines(mask: np.ndarray, minimum: int) -> list[Line]:
    """Segmentos continuos. Junta el grosor de una misma línea, no líneas separadas."""
    found: list[Line] = []
    for axis, row in enumerate(mask):
        ends = np.flatnonzero(np.diff(np.pad(row.astype(np.int8), (1, 1))))
        for start, end in zip(ends[::2], ends[1::2], strict=True):
            left, right = int(start), int(end) - 1
            if right - left < minimum:
                continue
            # Una línea gruesa aparece como varios segmentos contiguos.
            for index in range(len(found) - 1, -1, -1):
                line = found[index]
                if axis - line.axis > 8:
                    break
                if _near(left, line.start) and _near(right, line.end):
                    found[index] = Line(axis, min(left, line.start), max(right, line.end))
                    break
            else:
                found.append(Line(axis, left, right))
                continue
            if axis - found[index].axis > 8:
                found.append(Line(axis, left, right))
    return found


def detect(image: Image.Image) -> list[Grid]:
    """Busca líneas verticales con extensión común y cruces horizontales reales."""
    mask = np.asarray(image.convert("L")) < 150
    height, width = mask.shape
    horizontal = lines(mask, max(80, width // 12))
    vertical = lines(mask.T, max(80, height // 20))
    groups: list[list[Line]] = []
    for line in vertical:
        for group in groups:
            if _near(line.start, group[0].start) and _near(line.end, group[0].end):
                group.append(line)
                break
        else:
            groups.append([line])
    grids = []
    for group in groups:
        xs = tuple(sorted({line.axis for line in group}))
        if len(xs) < 3:
            continue
        top, bottom = group[0].start, group[0].end
        ys = tuple(
            sorted(
                {
                    line.axis
                    for line in horizontal
                    if top - 8 <= line.axis <= bottom + 8
                    and _near(line.start, xs[0])
                    and _near(line.end, xs[-1])
                }
            )
        )
        if len(ys) < 3 or not _near(ys[0], top) or not _near(ys[-1], bottom):
            continue
        grids.append(Grid(xs, ys))
    return sorted(set(grids), key=lambda grid: (grid.ys[0], grid.xs[0]))


def reconstruct(image: Image.Image, tsv: str) -> tuple[str, list[list[list[str]]]]:
    """La posición de las palabras determina las celdas; no se inventan valores."""
    grids = detect(image)
    values: list[list[list[list[str]]]] = [
        [[[] for _ in grid.xs[1:]] for _ in grid.ys[1:]] for grid in grids
    ]
    order: list[str | int] = []
    inserted: set[int] = set()
    for word in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        text = (word["text"] or "").strip()
        if not text or word["level"] != "5":
            continue
        x = int(word["left"]) + int(word["width"]) // 2
        y = int(word["top"]) + int(word["height"]) // 2
        for index, grid in enumerate(grids):
            cell = grid.cell(x, y)
            if cell is not None:
                if index not in inserted:
                    order.append(index)
                    inserted.add(index)
                row, col = cell
                values[index][row][col].append(text)
                break
        else:
            order.append(text)
    rendered = [[[" ".join(cell) for cell in row] for row in table] for table in values]
    # Representa el texto fuera de tabla en el orden original de OCR; cada tabla
    # se inserta una sola vez en el primer encuentro de una de sus palabras.
    result = []
    for item in order:
        result.append(
            item
            if isinstance(item, str)
            else " ".join(cell for row in rendered[item] for cell in row)
        )
    return " ".join(result), rendered


def main(path: Path) -> None:
    process = subprocess.run(
        ["tesseract", str(path), "stdout", "-l", "spa", "--psm", "3", "tsv"],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    with Image.open(path) as image:
        text, grids = reconstruct(image, process.stdout)
    print(json.dumps({"text": text, "grids": grids}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("page", type=Path)
    main(parser.parse_args().page)
