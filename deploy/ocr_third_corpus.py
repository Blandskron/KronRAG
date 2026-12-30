"""Tercer patrón reservado, renderizado sin acceso del extractor a sus etiquetas."""

import hashlib
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from deploy.compare_ocr import FONT
from deploy.compare_ocr_structure import SERIF, wrap

FONTS = (
    FONT.with_name("DejaVuSansCondensed.ttf"),
    SERIF.with_name("DejaVuSerif.ttf"),
    FONT.with_name("DejaVuSansMono.ttf"),
)
TITLES = (
    "Solicitud de revisión",
    "Balance de existencias",
    "Informe de archivo",
    "Ficha de proveedor",
    "Acta de evaluación",
    "Registro de auditoría",
    "Resumen de atención",
    "Orden de despacho",
)
ITEMS = (
    "Papel oficio",
    "Carpeta azul",
    "Lápiz grafito",
    "Cinta térmica",
    "Cable óptico",
    "Tarjeta SD",
    "Bandeja chica",
    "Papel satinado",
)


def render_third(folder: Path) -> list[dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for index in range(40):
        kind = "simple" if index % 10 < 3 else "columns" if index % 10 < 6 else "table"
        table_index = index // 10 * 4 + index % 10 - 6
        style = (
            ("ruled", "horizontal", "borderless", "ruled")[table_index % 4]
            if kind == "table"
            else "none"
        )
        width, height = ((1700, 2350), (1820, 2480), (1550, 2100))[index % 3]
        font_path = FONTS[index % len(FONTS)]
        font = ImageFont.truetype(str(font_path), (27 if kind == "table" else 34) + index % 3 * 2)
        title_font = ImageFont.truetype(str(font_path), int(font.size) + 10)
        background = (246 + index % 6, 247 + index % 5, 243 + index % 8)
        image = Image.new("RGB", (width, height), background)
        draw = ImageDraw.Draw(image)
        color = "#30353c" if index % 2 else "#222722"
        left = 90 + index % 5 * 24
        title = f"{TITLES[index % len(TITLES)]} · folio {1942 + index * 7}"
        draw.text((left, 122), title, font=title_font, fill=color)
        body = [
            f"La comisión examinó el expediente {4301 + index} y registró su conformidad.",
            "Según la circular vigente, el área responsable debe conservar cada comprobante.",
            f"El plazo asignado es de {12 + index} días hábiles, desde la recepción.",
            "El trámite no sustituye la autorización definitiva del departamento.",
            f"Se reservan {672 + index * 17} unidades para la próxima entrega mensual.",
            "Las observaciones críticas deben constar en un anexo firmado.",
            "El responsable de adquisiciones comunicará cualquier modificación.",
            f"Contacto interno: oficina {41 + index} y archivo de gestión documental.",
        ]
        table = None
        if kind == "simple":
            wrap(draw, body, font, left, 240 + index % 3 * 35, width - left - 145, color)
            expected = [title, *body]
        elif kind == "columns":
            center = width // 2 + (index % 3 - 1) * 65
            a, b = ["Apertura", *body[:4]], ["Seguimiento", *body[4:]]
            wrap(draw, a, font, left, 280, center - left - 70, color)
            wrap(draw, b, font, center + 80, 280 + index % 2 * 20, width - center - 180, color)
            expected = [title, *a, *b]
        else:
            n = table_index
            cols, rows = 3 + n % 3, 4 + n % 4
            table = [list(("Material", "Stock", "Importe", "Código", "Sede")[:cols])]
            for j in range(rows):
                table.append(
                    list(
                        (
                            ITEMS[(n + j) % len(ITEMS)],
                            str(23 + n * 9 + j * 3),
                            f"{9210 + n * 160 + j * 21},75",
                            f"RT-{903 + n}-{j + 2}",
                            ("Norte", "Centro", "Sur")[(n + j) % 3],
                        )[:cols]
                    )
                )
            x = left + 18 + n % 3 * 45
            y = 360 + n % 4 * 50
            weights = (1.45, 0.67, 1.02, 1.05, 0.81)[:cols]
            xs = [x]
            for weight in weights:
                xs.append(xs[-1] + int((width - x - 125) * weight / sum(weights)))
            ys = [y]
            for j in range(len(table)):
                ys.append(ys[-1] + 82 + (j * 2 + n) % 4 * 11)
            if style != "borderless":
                for yy in ys:
                    draw.line((xs[0], yy, xs[-1], yy), fill="#54545a", width=2 + n % 3)
            if style == "ruled":
                for xx in xs:
                    draw.line((xx, ys[0], xx, ys[-1]), fill="#54545a", width=2 + n % 3)
            for j, cells in enumerate(table):
                if j % 2 and style == "borderless" and n % 2:
                    draw.rectangle((xs[0], ys[j], xs[-1], ys[j + 1]), fill="#eeeeeb")
                for k, value in enumerate(cells):
                    length = font.getlength(value)
                    if length > xs[k + 1] - xs[k] - 30:
                        raise ValueError(f"Celda recortada: {index}/{j}/{k}")
                    # Texto, números y referencia se alinean de maneras distintas.
                    text_x = (
                        xs[k] + 15
                        if k in (0, 3) or j == 0
                        else xs[k + 1] - 15 - length
                        if k in (1, 2)
                        else (xs[k] + xs[k + 1] - length) / 2
                    )
                    draw.text(
                        (text_x, ys[j] + (ys[j + 1] - ys[j] - font.size) // 2),
                        value,
                        font=font,
                        fill=color,
                    )
            footer = "Existencias sujetas a comprobación en el próximo inventario."
            draw.text((left, ys[-1] + 100), footer, font=font, fill=color)
            expected = [title, *[cell for row in table for cell in row], footer]
        if index % 3 == 1:
            image = image.filter(ImageFilter.GaussianBlur(radius=0.35))
        path = folder / f"tercero-{index + 1:02d}.pdf"
        image.save(
            path,
            "PDF",
            resolution=200.0,
            quality=84 + index % 5,
            title=path.stem,
            creationDate=time.gmtime(0),
            modDate=time.gmtime(0),
        )
        cases.append(
            {
                "file": path.name,
                "kind": kind,
                "style": style,
                "text": " ".join(expected),
                "table": table,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return cases
