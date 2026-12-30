"""Cuarto corpus reservado: páginas rasterizadas, sin dar geometría al lector."""

import hashlib
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from deploy.compare_ocr import FONT
from deploy.compare_ocr_structure import SERIF, wrap

FONTS = (
    FONT.with_name("DejaVuSans.ttf"),
    SERIF.with_name("DejaVuSerifCondensed.ttf"),
    FONT.with_name("DejaVuSansMono.ttf"),
)
TOPICS = (
    "Liquidación de transporte",
    "Registro de mantenimiento",
    "Control de recepción",
    "Informe de archivo",
    "Orden de compra",
    "Acta de distribución",
    "Resumen de seguimiento",
    "Ficha de inventario",
)
ARTICLES = ("Sensor", "Válvula", "Cable", "Motor", "Medidor", "Filtro", "Tubo", "Relé")


def render_fourth(folder: Path) -> list[dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for i in range(40):
        kind = "simple" if i < 12 else "columns" if i < 24 else "table"
        n = i - 24
        style = (
            "none"
            if kind != "table"
            else "ruled"
            if n < 8
            else "horizontal"
            if n < 12
            else "borderless"
        )
        w, h = ((1680, 2380), (1850, 2500), (1600, 2240))[i % 3]
        font = ImageFont.truetype(str(FONTS[i % 3]), (26 if kind == "table" else 31) + 2 * (i % 3))
        heading = ImageFont.truetype(str(FONTS[i % 3]), font.size + 12)
        image = Image.new("RGB", (w, h), ((249, 248, 244), (245, 247, 248), (252, 251, 249))[i % 3])
        draw = ImageDraw.Draw(image)
        color = "#282b32"
        x = 84 + 21 * (i % 4)
        y = 92 + 24 * (i % 3)
        title = f"{TOPICS[i % len(TOPICS)]} / N.º {6501 + i * 13}"
        draw.text((x, y), title, font=heading, fill=color)
        body = [
            f"El área técnica recibió el expediente CS-{8420 + i * 5}.",
            "Se requiere una inspección de las piezas antes de cerrar el registro.",
            f"El encargado dispone de {17 + i} días para emitir la resolución.",
            "Los antecedentes se conservan en un archivo de acceso restringido.",
            f"La suma provisional asciende a {37050 + i * 520} pesos.",
            "El acta debe incluir la fecha, el alcance y una firma de revisión.",
            "Las diferencias se comunicarán a la unidad de almacenamiento.",
            f"El próximo control corresponde a la semana {8 + i % 30}.",
        ]
        table = None
        if kind == "simple":
            wrap(draw, body, font, x, y + 130, w - x - 105, color)
            expected = [title, *body]
        elif kind == "columns":
            split = w // 2 + (i % 3 - 1) * 65
            a = ["Registro operativo", *body[:4]]
            b = ["Resolución técnica", *body[4:]]
            wrap(draw, a, font, x, y + 140, split - x - 68, color)
            wrap(draw, b, font, split + 53, y + 140 + i % 2 * 24, w - split - 130, color)
            expected = [title, *a, *b]
        else:
            cols, rows = 3 + n % 3, 4 + n % 4
            table = [list(("Equipo", "Unidades", "Costo", "Código", "Estado")[:cols])]
            for j in range(rows):
                values = [
                    ARTICLES[(n + j) % len(ARTICLES)],
                    str(61 + n * 11 + j * 7),
                    f"{1420 + n * 95 + j * 17},25",
                    f"VX-{501 + n}-{j + 1:02d}",
                    ("Pendiente", "Revisado", "Recibido")[(n + j) % 3],
                ][:cols]
                if j == 1 and n % 4 == 1:
                    values[1] = ""
                if j == 2 and n % 4 == 2:
                    values[0] += " auxiliar"
                table.append(values)
            left, top = x + 27 + n % 3 * 19, y + 225 + n % 4 * 43
            weights = (1.5, 0.83, 1.1, 1.15, 0.92)[:cols]
            xs = [left]
            for weight in weights:
                xs.append(xs[-1] + int((w - left - 110) * weight / sum(weights)))
            ys = [top]
            for j in range(len(table)):
                ys.append(ys[-1] + 88 + 17 * ((n + j) % 3))
            for j, row in enumerate(table):
                if j % 2 and n % 3 == 0:
                    draw.rectangle((xs[0], ys[j], xs[-1], ys[j + 1]), fill="#eeeeeb")
                for k, cell in enumerate(row):
                    lines = cell.split(" ") if j == 3 and k == 0 and n % 4 == 2 else [cell]
                    for line_number, line in enumerate(lines):
                        length = font.getlength(line)
                        if length > xs[k + 1] - xs[k] - 27:
                            raise ValueError("Celda recortada.")
                        px = xs[k + 1] - length - 14 if k in (1, 2) and j else xs[k] + 14
                        py = (
                            ys[j]
                            + (ys[j + 1] - ys[j] - len(lines) * (font.size + 4)) // 2
                            + line_number * (font.size + 4)
                        )
                        draw.text((px, py), line, font=font, fill=color)
            if style != "borderless":
                for yy in ys:
                    draw.line((xs[0], yy, xs[-1], yy), fill="#52545a", width=2 + n % 3)
            if style == "ruled":
                for xx in xs:
                    draw.line((xx, ys[0], xx, ys[-1]), fill="#52545a", width=2 + n % 3)
            footer = "Los importes están sujetos a conciliación y verificación."
            draw.text((x, ys[-1] + 95), footer, font=font, fill=color)
            expected = [title, *[cell for row in table for cell in row], footer]
        if i % 4 == 3:
            image = image.filter(ImageFilter.GaussianBlur(0.3))
        file = folder / f"cuarto-{i + 1:02d}.pdf"
        image.save(
            file,
            "PDF",
            resolution=200.0,
            quality=85 + i % 5,
            title=file.stem,
            creationDate=time.gmtime(0),
            modDate=time.gmtime(0),
        )
        cases.append(
            {
                "file": file.name,
                "kind": kind,
                "style": style,
                "table": table,
                "text": " ".join(expected),
                "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
            }
        )
    return cases
