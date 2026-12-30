"""Quinto corpus sintético reservado: documentos nuevos, sin etiquetas al extractor."""

import hashlib
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from deploy.compare_ocr import FONT
from deploy.compare_ocr_structure import wrap

FONTS = tuple(
    FONT.with_name(name)
    for name in ("DejaVuSansCondensed.ttf", "DejaVuSerif.ttf", "DejaVuSans-ExtraLight.ttf")
)
TITLES = (
    "Informe de recepción",
    "Programación de visitas",
    "Control de suministros",
    "Cuaderno de laboratorio",
    "Constancia de evaluación",
    "Transferencia de materiales",
    "Registro de existencias",
    "Comprobante de despacho",
)
ITEMS = ("Micrómetro", "Antena", "Cápsula", "Manguera", "Llave", "Termostato", "Bomba", "Cámara")


def render_fifth(folder: Path) -> list[dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for i in range(40):
        kind = "simple" if i < 12 else "columns" if i < 24 else "table"
        n = i - 24
        style = "none" if n < 0 else "ruled" if n < 8 else "horizontal" if n < 12 else "borderless"
        w, h = ((1750, 2470), (1530, 2150), (1900, 2600))[i % 3]
        font = ImageFont.truetype(str(FONTS[i % 3]), 27 + i % 3 * 2)
        heading = ImageFont.truetype(str(FONTS[(i + 1) % 3]), font.size + 14)
        image = Image.new("RGB", (w, h), ((246, 248, 247), (250, 249, 247), (255, 255, 252))[i % 3])
        draw = ImageDraw.Draw(image)
        x, y, color = 92 + (i % 4) * 23, 82 + (i % 3) * 31, "#252830"
        title = f"{TITLES[i % len(TITLES)]} — ficha {8307 + i * 17}"
        draw.text((x, y), title, font=heading, fill=color)
        body = [
            f"La unidad asignó la referencia KA-{9102 + i * 19} a la solicitud.",
            "El responsable cotejó el número de serie con los antecedentes recibidos.",
            f"Se deben conservar {32 + i * 2} unidades para la revisión posterior.",
            "La aprobación no reemplaza la inspección de las condiciones de entrega.",
            f"El saldo informado corresponde a {51230 + i * 1370} pesos.",
            "Los registros de calibración permanecen bajo custodia de la coordinación.",
            f"El turno de seguimiento comenzará a las {8 + i % 7}:30 horas.",
            "Toda observación deberá constar en el expediente de la próxima sesión.",
        ]
        table = None
        if kind == "simple":
            wrap(draw, body, font, x, y + 145, w - x - 180, color)
            expected = [title, *body]
        elif kind == "columns":
            split = int(w * (0.47 + (i % 3) * 0.025))
            first, second = ["Control inicial", *body[:4]], ["Seguimiento", *body[4:]]
            wrap(draw, first, font, x, y + 145, split - x - 62, color)
            wrap(draw, second, font, split + 58, y + 145 + i % 2 * 28, w - split - 132, color)
            expected = [title, *first, *second]
        else:
            cols, rows = 3 + n % 3, 4 + n % 4
            table = [list(("Material", "Cantidad", "Importe", "Lote", "Destino")[:cols])]
            for j in range(rows):
                values = [
                    ITEMS[(2 * n + j) % len(ITEMS)],
                    str(7 + n * 4 + j * 3),
                    f"{2375 + n * 142 + j * 67},75",
                    f"BD-{741 + n}-{j + 2:02d}",
                    ("Norte", "Patio", "Bodega")[(n + j) % 3],
                ][:cols]
                if j == 0 and n % 4 == 0:
                    values[1] = ""
                if j == 2 and n % 4 == 1:
                    values[0] += " portátil"
                table.append(values)
            left, top = x + 18 + n % 3 * 27, y + 190 + n % 4 * 53
            weights = (1.55, 0.75, 1.08, 1.12, 0.91)[:cols]
            xs, ys = [left], [top]
            for weight in weights:
                xs.append(xs[-1] + int((w - left - 105) * weight / sum(weights)))
            for j in range(len(table)):
                ys.append(ys[-1] + 85 + 19 * ((n + j) % 3))
            for j, row in enumerate(table):
                if j == 0 and n % 2:
                    draw.rectangle((xs[0], ys[j], xs[-1], ys[j + 1]), fill="#e5e9e8")
                for k, cell in enumerate(row):
                    lines = cell.split(" ") if j == 3 and k == 0 and n % 4 == 1 else [cell]
                    for index, line in enumerate(lines):
                        length = font.getlength(line)
                        if length > xs[k + 1] - xs[k] - 30:
                            raise ValueError("Celda recortada.")
                        px = xs[k + 1] - length - 15 if k in (1, 2) and j else xs[k] + 15
                        py = (
                            ys[j]
                            + (ys[j + 1] - ys[j] - len(lines) * (font.size + 6)) // 2
                            + index * (font.size + 6)
                        )
                        draw.text((px, py), line, font=font, fill=color)
            if style != "borderless":
                for yy in ys:
                    draw.line((xs[0], yy, xs[-1], yy), fill="#61656b", width=2 + n % 3)
            if style == "ruled":
                for xx in xs:
                    draw.line((xx, ys[0], xx, ys[-1]), fill="#61656b", width=2 + n % 3)
            footer = "La recepción definitiva queda sujeta al control de inventario."
            draw.text((x, ys[-1] + 100), footer, font=font, fill=color)
            expected = [title, *[cell for row in table for cell in row], footer]
        if i % 5 == 2:
            image = image.filter(ImageFilter.GaussianBlur(0.35))
        path = folder / f"quinta-{i + 1:02d}.pdf"
        image.save(
            path,
            "PDF",
            resolution=200.0,
            quality=84 + i % 6,
            title=path.stem,
            creationDate=time.gmtime(0),
            modDate=time.gmtime(0),
        )
        cases.append(
            {
                "file": path.name,
                "kind": kind,
                "style": style,
                "table": table,
                "text": " ".join(expected),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return cases
