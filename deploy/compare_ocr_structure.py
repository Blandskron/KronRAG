"""Segunda medición T3-14: corpus independiente, OCR y estructura combinados.

Tres alternativas y control: Tesseract texto, Tesseract con geometría de cuadrículas,
Docling con preset EasyOCR y Docling con preset Tesseract verificado. No es producto.
"""

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import time
import urllib.request
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

from deploy.compare_ocr import (
    BASE,
    DOCLING,
    FONT,
    ROOT,
    TESSERACT,
    distance,
    docker,
    image_size,
    memory_peak,
    normalize,
    running,
    table_grids,
    tesseract,
)

SERIF = FONT.with_name("DejaVuSerif.ttf")
CATEGORIES = (
    "Informe de inspección",
    "Acta de recepción",
    "Factura de insumos",
    "Resumen contable",
    "Registro de matrícula",
    "Guía de mantenimiento",
    "Inventario del taller",
    "Hoja de asistencia",
    "Certificado de revisión",
    "Orden de compra",
    "Evaluación de desempeño",
    "Informe de pagos",
)
NAMES = ("Cañería", "Válvula", "Conexión", "Tubería", "Tornillo", "Batería", "Módulo", "Lámina")
HEADERS = ("Descripción", "Unidades", "Precio", "Referencia", "Mes")
MONTHS = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto")


def wrap(
    draw: ImageDraw.ImageDraw,
    rows: list[str],
    font: ImageFont.FreeTypeFont,
    left: int,
    top: int,
    width: int,
    color: str,
) -> int:
    y = top
    for paragraph in rows:
        line = ""
        for word in paragraph.split():
            next_line = f"{line} {word}".strip()
            if line and font.getlength(next_line) > width:
                draw.text((left, y), line, font=font, fill=color)
                y += int(font.size) + 13
                line = word
            else:
                line = next_line
        draw.text((left, y), line, font=font, fill=color)
        y += int(font.size) + 24
    return y


def render_holdout(folder: Path) -> list[dict[str, Any]]:
    """40 facsímiles nuevos; 16 tablas de distintos tamaños, 8 sin cuadrícula completa."""
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for index in range(40):
        kind = "simple" if index < 12 else "columns" if index < 24 else "table"
        style = "none"
        width, height = (1500, 2120) if index % 2 else (1650, 2240)
        font_path = FONT if index % 2 else SERIF
        font = ImageFont.truetype(str(font_path), (28 if kind == "table" else 32) + index % 4 * 2)
        title_font = ImageFont.truetype(str(font_path), font.size + 9)
        image = Image.new("RGB", (width, height), (250, 249, 246))
        draw = ImageDraw.Draw(image)
        color = "#24262a"
        left = 95 + index % 5 * 12
        title = f"{CATEGORIES[index % len(CATEGORIES)]} N.º {701 + index}"
        draw.text((left, 110), title, font=title_font, fill=color)
        body = [
            f"Fecha de emisión: {1 + index % 25:02d} de {MONTHS[index % 8].lower()} de 2026.",
            f"Identificación técnica: LX-{731 + index:04d}.",
            "La supervisión revisó la documentación y las observaciones de la jornada.",
            f"Cantidad estimada: {14 + index * 3} unidades; próxima revisión en {8 + index} días.",
            "La coordinación verificará la información antes de autorizar el envío.",
            f"Importe registrado: {149500 + index * 1230:,}".replace(",", ".") + " pesos.",
            "El área de gestión conserva la copia y confirma la recepción.",
            "Se recomienda consultar la versión vigente antes de continuar.",
        ]
        table = None
        if kind == "simple":
            wrap(draw, body, font, left, 230 + index % 3 * 28, width - left - 150, color)
            expected = [title, *body]
        elif kind == "columns":
            split = width // 2 + (index % 3 - 1) * 60
            left_body = ["Antecedentes", *body[:4]]
            right_body = ["Resolución", *body[4:]]
            wrap(draw, left_body, font, left, 260, split - left - 70, color)
            wrap(draw, right_body, font, split + 60, 260, width - split - 150, color)
            expected = [title, *left_body, *right_body]
        else:
            n = index - 24
            style = "ruled" if n < 8 else "horizontal" if n < 12 else "borderless"
            cols, rows = 3 + n % 3, 3 + n % 5
            table = [list(HEADERS[:cols])]
            for row in range(rows):
                cells = [
                    NAMES[(row + n) % len(NAMES)],
                    str(11 + n * 3 + row),
                    f"{3300 + n * 240 + row * 70},50",
                    f"TX-{751 + n:03d}-{row + 1:02d}",
                    MONTHS[(n + row) % len(MONTHS)],
                ]
                table.append(cells[:cols])
            x = left + 25 + n % 3 * 35
            y = 300 + n % 4 * 70
            available = width - x - 125
            # Anchuras y alturas no regulares; ninguna regla del extractor las conoce.
            weights = [1.35, 0.83, 1.1, 1.05, 0.85][:cols]
            xs = [x]
            for weight in weights:
                xs.append(xs[-1] + int(available * weight / sum(weights)))
            ys = [y]
            for row in range(len(table)):
                ys.append(ys[-1] + 84 + (row + n) % 3 * 14)
            if style != "borderless":
                for yy in ys:
                    draw.line((xs[0], yy, xs[-1], yy), fill="#45474b", width=3 + n % 3)
            if style == "ruled":
                for xx in xs:
                    draw.line((xx, ys[0], xx, ys[-1]), fill="#45474b", width=3 + n % 3)
            for row, cells in enumerate(table):
                for col, cell in enumerate(cells):
                    if font.getlength(cell) >= xs[col + 1] - xs[col] - 28:
                        raise ValueError(f"Celda recortada: {index}, {row}, {col}")
                    draw.text((xs[col] + 15, ys[row] + 20), cell, font=font, fill=color)
            footer = "Documento revisado por la oficina técnica."
            draw.text((left, ys[-1] + 85), footer, font=font, fill=color)
            expected = [title, *[cell for row in table for cell in row], footer]
        path = folder / f"reserva-{index + 1:02d}.pdf"
        image.save(
            path,
            "PDF",
            resolution=200.0,
            quality=88 + index % 5,
            title=f"reserva-{index + 1:02d}",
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


def geometry(
    name: str, path: Path, *, regions: bool = False
) -> tuple[str, list[list[list[str]]], str]:
    temporary = docker("exec", name, "mktemp", "-d")
    try:
        output = f"{temporary}/page"
        docker(
            "exec",
            name,
            "pdftoppm",
            "-r",
            "200",
            "-singlefile",
            "-png",
            f"/corpus/{path.name}",
            output,
        )
        script = "/experiment/deploy/ocr_regions.py" if regions else "/geometry.py"
        found = json.loads(docker("exec", name, "python", script, f"{output}.png"))
    finally:
        docker("exec", name, "rm", "-r", "--", temporary)
    return found["text"], found["grids"], "success"


def docling_preset(
    url: str,
    path: Path,
    preset: str,
    lang: str,
    trace: Path | None,
    layout: str | None = None,
) -> tuple[str, list[list[list[str]]], str]:
    before = len(trace.read_text().splitlines()) if trace else 0
    with path.open("rb") as file:
        response = httpx.post(
            f"{url}/v1/convert/file",
            files={"files": (path.name, file, "application/pdf")},
            data={
                "from_formats": "pdf",
                "to_formats": ["json"] if layout else ["text", "html"],
                "image_export_mode": "placeholder",
                "do_ocr": "true",
                "force_ocr": "true",
                "ocr_preset": preset,
                "ocr_lang": lang,
                "table_mode": "accurate",
                "do_table_structure": "true",
            },
            timeout=240,
        )
    if response.status_code != 200:
        print(f"Docling {preset} HTTP {response.status_code}", flush=True)
    response.raise_for_status()
    body = response.json()
    if trace and len(trace.read_text().splitlines()) <= before:
        raise ValueError("No se ejecutó Tesseract CLI con el idioma spa.")
    document = body.get("document") or {}
    if layout:
        geometry_data = document.get("json_content")
        if isinstance(geometry_data, str):
            geometry_data = json.loads(geometry_data)
        if not isinstance(geometry_data, dict):
            raise ValueError("Docling no entregó el JSON de layout.")
        return layout_regions(layout, path, geometry_data, body["status"])
    html = document.get("html_content") or ""
    grids = table_grids(html)
    soup = BeautifulSoup(html, "html.parser")
    text = (
        (soup.body or soup).get_text(" ", strip=True)
        if grids
        else document.get("text_content") or ""
    )
    return text, grids, body["status"]


def layout_regions(
    name: str, path: Path, document: dict[str, Any], status: str
) -> tuple[str, list[list[list[str]]], str]:
    temporary = docker("exec", name, "mktemp", "-d")
    try:
        output = f"{temporary}/page"
        docker(
            "exec",
            name,
            "pdftoppm",
            "-r",
            "200",
            "-singlefile",
            "-png",
            f"/corpus/{path.name}",
            output,
        )
        result = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                name,
                "python",
                "/experiment/deploy/ocr_layout.py",
                f"{output}.png",
            ],
            input=json.dumps(document),
            text=True,
            capture_output=True,
            check=True,
            timeout=600,
        )
        found = json.loads(result.stdout)
        if "error" in found:
            print(f"Layout rechazado: {found['error']}", flush=True)
            raise ValueError("Geometría de layout inválida.")
    finally:
        docker("exec", name, "rm", "-r", "--", temporary)
    return found["text"], found["grids"], status


def ready(name: str) -> str:
    url = "http://" + docker("port", name, "5001")
    for _ in range(180):
        try:
            with urllib.request.urlopen(url + "/health", timeout=5):
                return url
        except OSError:
            time.sleep(2)
    raise RuntimeError("Docling no arrancó.")


def measure(
    cases: list[dict[str, Any]],
    folder: Path,
    extract: Callable[[Path], tuple[str, list[list[list[str]]], str]],
) -> dict[str, Any]:
    rows = []
    for case in cases:
        started = time.monotonic()
        try:
            actual, grids, status = extract(folder / case["file"])
        except (httpx.HTTPError, subprocess.SubprocessError, ValueError, KeyError) as error:
            print(f"{case['file']}: {type(error).__name__}", flush=True)
            actual, grids, status = "", [], "failure"
        table = case["table"]
        shape = (
            table is not None
            and len(grids) == 1
            and len(grids[0]) == len(table)
            and all(len(a) == len(b) for a, b in zip(grids[0], table, strict=True))
        )
        rows.append(
            {
                "file": case["file"],
                "kind": case["kind"],
                "style": case["style"],
                "status": status,
                "edits": distance(case["text"], actual),
                "characters": len(normalize(case["text"])),
                "table_exact": None if table is None else grids == [table],
                "table_shape": None if table is None else shape,
                "unexpected_tables": len(grids) if table is None else max(0, len(grids) - 1),
                "cells_total": sum(len(row) for row in table) if table else 0,
                "cells_exact": sum(
                    a == b
                    for row_a, row_b in zip(grids[0], table, strict=True)
                    for a, b in zip(row_a, row_b, strict=True)
                )
                if shape
                else 0,
                "milliseconds": round((time.monotonic() - started) * 1000, 2),
            }
        )
        print(json.dumps(rows[-1]), flush=True)
    stats = {}
    for label in ("simple", "columns", "table", "ruled", "horizontal", "borderless", "all"):
        subset = [row for row in rows if label in (row["kind"], row["style"], "all")]
        if not subset:
            continue
        stats[label] = {
            "pages": len(subset),
            "success": sum(row["status"] == "success" for row in subset),
            "cer": round(
                sum(row["edits"] for row in subset) / sum(row["characters"] for row in subset), 6
            ),
            "tables_exact": sum(row["table_exact"] is True for row in subset),
            "tables_shape": sum(row["table_shape"] is True for row in subset),
            "tables": sum(row["table_exact"] is not None for row in subset),
            "unexpected_tables": sum(row["unexpected_tables"] for row in subset),
            "cells_exact": sum(row["cells_exact"] for row in subset),
            "cells_total": sum(row["cells_total"] for row in subset),
            "p50_ms": round(statistics.median(row["milliseconds"] for row in subset), 2),
            "total_seconds": round(sum(row["milliseconds"] for row in subset) / 1000, 2),
        }
    return {"pages": rows, "summary": stats}


def main(folder: Path, corpus_only: bool, third: bool = False, fourth: bool = False) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    corpus = folder / "corpus"
    if fourth:
        from deploy.ocr_fourth_corpus import render_fourth

        cases = render_fourth(corpus)
    elif third:
        from deploy.ocr_third_corpus import render_third

        cases = render_third(corpus)
    else:
        cases = render_holdout(corpus)
    (folder / "corpus.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    if corpus_only:
        return
    docker("build", "--tag", BASE, str(ROOT))
    docker("build", "--tag", TESSERACT, "--file", str(ROOT / "deploy/ocr/Dockerfile"), str(ROOT))
    sizes = {"base_bytes": image_size(BASE), "tesseract_image_bytes": image_size(TESSERACT)}
    results = {}
    tessdata = folder / "tessdata"
    tessdata.mkdir(exist_ok=True)
    geometry_script = ROOT / "deploy/ocr_geometry.py"
    engines: list[tuple[str, Callable[..., tuple[str, list[list[list[str]]], str]]]] = [
        ("tesseract_raw", tesseract),
        ("tesseract_geometry", geometry),
    ]
    if third or fourth:
        engines.append(("tesseract_regions", partial(geometry, regions=True)))
    for label, engine in engines:
        with running(
            TESSERACT,
            "--network=none",
            "--env",
            "OMP_THREAD_LIMIT=4",
            "--volume",
            f"{corpus.resolve()}:/corpus:ro",
            "--volume",
            f"{geometry_script}:/geometry.py:ro",
            "--volume",
            f"{geometry_script}:/experiment/deploy/ocr_geometry.py:ro",
            "--volume",
            f"{ROOT / 'deploy/ocr_regions.py'}:/experiment/deploy/ocr_regions.py:ro",
            "--env",
            "PYTHONPATH=/experiment",
            "--entrypoint",
            "sleep",
            command=("infinity",),
        ) as name:
            results[label] = measure(cases, corpus, partial(engine, name))
            results[label].update(
                version=docker("exec", name, "tesseract", "--version").splitlines()[0],
                packages=docker(
                    "exec",
                    name,
                    "dpkg-query",
                    "-W",
                    "tesseract-ocr",
                    "tesseract-ocr-spa",
                    "poppler-utils",
                ),
                peak_memory_bytes=memory_peak(name),
            )
            if label == "tesseract_raw":
                for package in ("tesseract-ocr", "tesseract-ocr-spa", "poppler-utils"):
                    (folder / f"{package}-copyright.txt").write_text(
                        docker("exec", name, "cat", f"/usr/share/doc/{package}/copyright") + "\n",
                        "utf-8",
                    )
                spa = next(
                    line
                    for line in docker("exec", name, "dpkg", "-L", "tesseract-ocr-spa").splitlines()
                    if line.endswith("/spa.traineddata")
                )
                docker("cp", f"{name}:{Path(spa).parent}/.", str(tessdata.resolve()))
    docker("pull", DOCLING)
    sizes["docling_image_bytes"] = image_size(DOCLING)
    sizes["tessdata_bytes"] = sum(p.stat().st_size for p in tessdata.rglob("*") if p.is_file())
    tools = folder / "tools"
    tools.mkdir(exist_ok=True)
    wrapper = tools / "tesseract"
    wrapper.write_text(
        """#!/bin/sh
for arg in "$@"; do
  case "$arg" in spa|spa+*|*+spa|*+spa+*) printf 'spa\\n' >> /ocr-trace/calls ;; esac
done
exec /usr/bin/tesseract "$@"
""",
        "utf-8",
    )
    wrapper.chmod(0o755)
    trace = folder / "calls.log"
    trace.write_text("", "utf-8")
    # Solo un marcador del motor y el idioma; no se escriben nombres ni palabras OCR.
    trace.chmod(0o666)
    env = json.loads(docker("image", "inspect", "--format", "{{json .Config.Env}}", DOCLING))
    original_path = next(
        (value[5:] for value in env if value.startswith("PATH=")),
        "/opt/app-root/bin:/usr/local/bin:/usr/bin:/bin",
    )
    common = (
        "--publish",
        "127.0.0.1::5001",
        "--env",
        "DOCLING_DEVICE=cpu",
        "--env",
        "DOCLING_NUM_THREADS=4",
        "--env",
        "DOCLING_SERVE_ENG_LOC_NUM_WORKERS=1",
    )
    for preset, lang in (("easyocr", "es"), ("tesseract", "spa")):
        additional = (
            (
                "--volume",
                f"{tessdata.resolve()}:/ocr-models:ro",
                "--volume",
                f"{tools.resolve()}:/ocr-tools:ro",
                "--volume",
                f"{trace.resolve()}:/ocr-trace/calls",
                "--env",
                "TESSDATA_PREFIX=/ocr-models",
                "--env",
                f"PATH=/ocr-tools:{original_path}",
            )
            if preset == "tesseract"
            else ()
        )
        with running(DOCLING, *common, *additional) as name:
            url = ready(name)
            label = f"docling_{preset}"
            marker = trace if preset == "tesseract" else None
            if marker:
                languages = docker("exec", name, "tesseract", "--list-langs")
                if "spa" not in languages.splitlines():
                    raise RuntimeError("Docling no tiene spa.traineddata.")
            results[label] = measure(
                cases, corpus, partial(docling_preset, url, preset=preset, lang=lang, trace=marker)
            )
            results[label].update(
                version=DOCLING,
                preset=preset,
                language=lang,
                peak_memory_bytes=memory_peak(name),
                engine_marker_calls=len(trace.read_text().splitlines()) if marker else None,
                packages=docker(
                    "exec",
                    name,
                    "python",
                    "-c",
                    "from importlib.metadata import distributions; "
                    "print([(d.metadata['Name'], d.version) for d in distributions() "
                    "if d.metadata['Name'].lower().startswith('docling')])",
                ),
            )
            if fourth and preset == "easyocr":
                with running(
                    TESSERACT,
                    "--network=none",
                    "--env",
                    "OMP_THREAD_LIMIT=4",
                    "--volume",
                    f"{corpus.resolve()}:/corpus:ro",
                    "--volume",
                    f"{ROOT / 'deploy'}:/experiment/deploy:ro",
                    "--env",
                    "PYTHONPATH=/experiment",
                    "--entrypoint",
                    "sleep",
                    command=("infinity",),
                ) as reader:
                    results["docling_layout_tesseract"] = measure(
                        cases,
                        corpus,
                        partial(
                            docling_preset, url, preset=preset, lang=lang, trace=None, layout=reader
                        ),
                    )
                    results["docling_layout_tesseract"].update(
                        version=DOCLING,
                        preset=preset,
                        language="spa",
                        reader_version=docker(
                            "exec", reader, "tesseract", "--version"
                        ).splitlines()[0],
                        peak_memory_bytes=memory_peak(name),
                        reader_peak_memory_bytes=memory_peak(reader),
                        packages=results[label]["packages"],
                    )
    fonts: tuple[Path, ...] = (FONT, SERIF)
    if fourth:
        from deploy.ocr_fourth_corpus import FONTS

        fonts = FONTS
    elif third:
        from deploy.ocr_third_corpus import FONTS

        fonts = FONTS
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "architecture": platform.machine(),
        "cpu_limit": 4,
        "corpus_protocol": "fourth-layout" if fourth else "third-regions" if third else "second",
        "license_document_sha256": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.glob("*-copyright.txt"))
        },
        "memory_limit": "8g",
        "sizes": sizes,
        "fonts": {str(font.name): hashlib.sha256(font.read_bytes()).hexdigest() for font in fonts},
        "spa_sha256": hashlib.sha256((tessdata / "spa.traineddata").read_bytes()).hexdigest(),
        "results": results,
    }
    (folder / "ocr-structure-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    print(
        "OCR_ESTRUCTURA_RESULTADO",
        json.dumps(
            {
                "sizes": sizes,
                "results": {
                    name: {k: v for k, v in result.items() if k != "pages"}
                    for name, result in results.items()
                },
            }
        ),
        flush=True,
    )
    if any(result["summary"]["all"]["success"] == 0 for result in results.values()):
        raise RuntimeError("Un candidato no procesó ninguna página; revisar el motor.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--corpus-only", action="store_true")
    protocol = parser.add_mutually_exclusive_group()
    protocol.add_argument("--third", action="store_true")
    protocol.add_argument("--fourth", action="store_true")
    args = parser.parse_args()
    main(args.folder, args.corpus_only, args.third, args.fourth)
