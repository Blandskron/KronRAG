"""Compara Tesseract dentro de la imagen y Docling por HTTP (T3-14).

uv run --locked python deploy/compare_ocr.py carpeta
Necesita Docker y DejaVu Sans. Las 40 páginas son facsímiles sintéticos en español:
PDF compuesto solo por imágenes, una página por archivo; sin datos de clientes.
No cambia el extractor de producción. Se miden los errores, incluso los fallos.
"""

import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import time
import unicodedata
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
DOCLING = (
    "quay.io/docling-project/docling-serve:v1.21.0"
    "@sha256:32b3de41f325f93c1dd35907cd9147fa35df9f7c5abc86eb2788b6bda7ce6d10"
)
BASE = "kronrag:ocr-base"
TESSERACT = "kronrag:ocr-tesseract"
TOPICS = (
    "Inventario de repuestos",
    "Inscripción de matrícula",
    "Garantía de reparación",
    "Crédito de formación",
    "Recepción de mercadería",
    "Revisión de seguridad",
    "Evaluación del módulo",
    "Prórroga del contrato",
    "Autorización de traslado",
    "Registro de atención",
    "Certificación de calidad",
    "Liquidación mensual",
    "Política de devolución",
    "Pérdida de documentación",
)
CELL_HEADERS = ["Artículo", "Cantidad", "Precio CLP", "Código"]


def draw_column(
    draw: ImageDraw.ImageDraw, column: list[str], x: int, font: ImageFont.FreeTypeFont
) -> None:
    y = 270
    for text in column:
        line = ""
        for word in text.split():
            candidate = f"{line} {word}".strip()
            if line and font.getlength(candidate) > 650:
                draw.text((x, y), line, font=font, fill="#202020")
                y += 45
                line = word
            else:
                line = candidate
        draw.text((x, y), line, font=font, fill="#202020")
        y += 75


def render_corpus(folder: Path) -> list[dict[str, Any]]:
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for index in range(40):
        kind = "simple" if index < 14 else "columns" if index < 28 else "table"
        title = f"{TOPICS[index % len(TOPICS)]} — expediente {index + 101}"
        image = Image.new("RGB", (1654, 2338), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(FONT), 36 + index % 3 * 4)
        size = 28 + index % 3 * 2
        small = ImageFont.truetype(str(FONT), size)
        draw.text((110, 120), title, font=font, fill="#101010")
        body = [
            f"La gestión número {index + 101} comenzó el {index % 27 + 1} de marzo.",
            f"El plazo de revisión es de {index + 3} días hábiles.",
            f"La oficina asignó el código CH-{index + 421:04d}.",
            "La autorización requiere una firma electrónica.",
            "Conserve la documentación y el comprobante.",
            "Las solicitudes incompletas serán devueltas.",
            f"La cuota aprobada es de {120000 + index * 1750} pesos.",
            "El área técnica comunicará la resolución.",
        ]
        table: list[list[str]] | None = None
        if kind == "simple":
            for row, text in enumerate(body):
                draw.text((120, 270 + row * 90), text, font=font, fill="#202020")
            expected = [title, *body]
        elif kind == "columns":
            left = ["Primera sección", *body[:4], "Término del trámite."]
            right = ["Segunda sección", *body[4:], "Información adicional."]
            for x, column in ((120, left), (880, right)):
                draw_column(draw, column, x, small)
            expected = [title, *left, *right]
        else:
            table = [CELL_HEADERS] + [
                [
                    name,
                    str(index + row + 1),
                    str(3000 + 135 * index + 213 * row),
                    f"R-{index + 70:03d}{row}",
                ]
                for row, name in enumerate(("Válvula", "Tornillo", "Conexión", "Filtro", "Batería"))
            ]
            x, y = 120, 300
            col_w = 345
            row_h = 88
            for row in range(len(table) + 1):
                draw.line(
                    (x, y + row * row_h, x + col_w * 4, y + row * row_h), fill="#333333", width=3
                )
            for col in range(5):
                draw.line(
                    (x + col * col_w, y, x + col * col_w, y + row_h * len(table)),
                    fill="#333333",
                    width=3,
                )
            for row, values in enumerate(table):
                for col, value in enumerate(values):
                    draw.text(
                        (x + col * col_w + 16, y + row * row_h + 18),
                        value,
                        font=font,
                        fill="#202020",
                    )
            expected = [title, *[cell for row in table for cell in row]]
        # Un PDF rasterizado, sin la capa de texto. Fecha y DPI no dependen del equipo.
        path = folder / f"pagina-{index + 1:02d}.pdf"
        image.save(
            path,
            "PDF",
            resolution=200.0,
            quality=90,
            title=f"pagina-{index + 1:02d}",
            creationDate=time.gmtime(0),
            modDate=time.gmtime(0),
        )
        cases.append(
            {
                "file": path.name,
                "kind": kind,
                "text": " ".join(expected),
                "table": table,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    return cases


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split())


def distance(expected: str, actual: str) -> int:
    """Levenshtein exacta: conserva tildes, dígitos y orden de lectura."""
    left, right = normalize(expected), normalize(actual)
    previous = list(range(len(right) + 1))
    for i, one in enumerate(left, start=1):
        current = [i]
        for j, two in enumerate(right, start=1):
            current.append(min(current[-1] + 1, previous[j] + 1, previous[j - 1] + (one != two)))
        previous = current
    return previous[-1]


def table_grids(html: str) -> list[list[list[str]]]:
    soup = BeautifulSoup(html, "html.parser")
    tables = []
    for table in soup.find_all("table"):
        rows = []
        for row in table.find_all("tr"):
            cells = row.find_all(["th", "td"], recursive=False)
            # Una celda combinada no equivale a las cuatro columnas del patrón.
            if any(
                cell.get("rowspan", "1") != "1" or cell.get("colspan", "1") != "1" for cell in cells
            ):
                rows = []
                break
            rows.append([normalize(cell.get_text(" ", strip=True)) for cell in cells])
        if rows:
            tables.append(rows)
    return tables


def docker(*args: str, timeout: int = 900) -> str:
    result = subprocess.run(
        ["docker", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return result.stdout.strip()


@contextmanager
def running(image: str, *options: str, command: tuple[str, ...] = ()) -> Iterator[str]:
    name = f"kronrag-ocr-{uuid.uuid4().hex[:8]}"
    docker("run", "--detach", "--name", name, "--cpus=4", "--memory=8g", *options, image, *command)
    try:
        yield name
    except BaseException:
        subprocess.run(["docker", "logs", "--tail", "30", name], check=False, timeout=30)
        raise
    finally:
        docker("rm", "--force", "--volumes", name)


def image_size(image: str) -> int:
    return int(docker("image", "inspect", "--format", "{{.Size}}", image))


def memory_peak(name: str) -> int:
    # cgroup-v2: pico de memoria total del contenedor, no RSS ni memoria GPU.
    return int(docker("exec", name, "cat", "/sys/fs/cgroup/memory.peak"))


def tesseract(name: str, path: Path) -> tuple[str, list[list[list[str]]], str]:
    # Misma entrada PDF empaquetada. Poppler la rasteriza a 200 ppp.
    temporary = docker("exec", name, "mktemp", "-d")
    try:
        output_file = f"{temporary}/page"
        docker(
            "exec",
            name,
            "pdftoppm",
            "-r",
            "200",
            "-singlefile",
            "-png",
            f"/corpus/{path.name}",
            output_file,
        )
        output = docker(
            "exec", name, "tesseract", f"{output_file}.png", "stdout", "-l", "spa", "--psm", "3"
        )
    finally:
        docker("exec", name, "rm", "-r", "--", temporary)
    # Tesseract da texto sin contrato de tabla. TSV tiene cajas de palabras, no celdas.
    return output, [], "success"


def docling(url: str, path: Path) -> tuple[str, list[list[list[str]]], str]:
    with path.open("rb") as file:
        response = httpx.post(
            f"{url}/v1/convert/file",
            files={"files": (path.name, file, "application/pdf")},
            data={
                "from_formats": "pdf",
                "to_formats": ["text", "html"],
                "image_export_mode": "placeholder",
                "do_ocr": "true",
                "force_ocr": "true",
                "ocr_engine": "easyocr",
                "ocr_lang": "es",
                "table_mode": "accurate",
                "do_table_structure": "true",
            },
            timeout=240,
        )
    if response.status_code != 200:
        print(f"Docling HTTP {response.status_code}", flush=True)
    response.raise_for_status()
    body = response.json()
    document = body.get("document") or {}
    html = document.get("html_content") or ""
    grids = table_grids(html)
    soup = BeautifulSoup(html, "html.parser")
    text = (
        (soup.body or soup).get_text(" ", strip=True)
        if grids
        else document.get("text_content") or ""
    )
    return text, grids, body["status"]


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
        expected = case["text"]
        table = case["table"]
        rows.append(
            {
                "file": case["file"],
                "kind": case["kind"],
                "status": status,
                "edits": distance(expected, actual),
                "characters": len(normalize(expected)),
                "table_exact": None if table is None else grids == [table],
                "table_shape": None
                if table is None
                else (
                    len(grids) == 1
                    and len(grids[0]) == len(table)
                    and all(
                        len(row) == len(wanted) for row, wanted in zip(grids[0], table, strict=True)
                    )
                ),
                "milliseconds": round((time.monotonic() - started) * 1000, 2),
            }
        )
        print(json.dumps(rows[-1]), flush=True)
    stats = {}
    for kind in ("simple", "columns", "table", "all"):
        subset = [row for row in rows if kind == "all" or row["kind"] == kind]
        tables = [row["table_exact"] for row in subset if row["table_exact"] is not None]
        times = sorted(row["milliseconds"] for row in subset)
        stats[kind] = {
            "pages": len(subset),
            "success": sum(row["status"] == "success" for row in subset),
            "cer": round(
                sum(row["edits"] for row in subset) / sum(row["characters"] for row in subset), 6
            ),
            "tables_exact": sum(tables),
            "tables_shape": sum(row["table_shape"] is True for row in subset),
            "tables": len(tables),
            "p50_ms": round(statistics.median(times), 2),
            "total_seconds": round(sum(times) / 1000, 2),
        }
    return {"pages": rows, "summary": stats}


def main(folder: Path, corpus_only: bool) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    corpus = folder / "corpus"
    cases = render_corpus(corpus)
    (folder / "corpus.json").write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    if corpus_only:
        return
    results = {}
    docker("build", "--tag", BASE, str(ROOT))
    docker("build", "--tag", TESSERACT, "--file", str(ROOT / "deploy/ocr/Dockerfile"), str(ROOT))
    sizes = {"base_bytes": image_size(BASE), "tesseract_image_bytes": image_size(TESSERACT)}
    with running(
        TESSERACT,
        "--network=none",
        "--env",
        "OMP_THREAD_LIMIT=4",
        "--volume",
        f"{corpus.resolve()}:/corpus:ro",
        "--entrypoint",
        "sleep",
        command=("infinity",),
    ) as name:
        version = docker("exec", name, "tesseract", "--version").splitlines()[0]
        packages = docker(
            "exec", name, "dpkg-query", "-W", "tesseract-ocr", "tesseract-ocr-spa", "poppler-utils"
        )
        results["tesseract"] = measure(cases, corpus, lambda path: tesseract(name, path))
        results["tesseract"].update(
            version=version, packages=packages, peak_memory_bytes=memory_peak(name)
        )
    with running(
        DOCLING,
        "--publish",
        "127.0.0.1::5001",
        "--env",
        "DOCLING_DEVICE=cpu",
        "--env",
        "DOCLING_NUM_THREADS=4",
        "--env",
        "DOCLING_SERVE_ENG_LOC_NUM_WORKERS=1",
    ) as name:
        url = "http://" + docker("port", name, "5001")
        for _ in range(180):
            try:
                with urllib.request.urlopen(url + "/health", timeout=5):
                    break
            except OSError:
                time.sleep(2)
        else:
            raise RuntimeError("Docling no arrancó.")
        results["docling"] = measure(cases, corpus, lambda path: docling(url, path))
        results["docling"].update(version=DOCLING, peak_memory_bytes=memory_peak(name))
        sizes["docling_image_bytes"] = image_size(DOCLING)
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "architecture": platform.machine(),
        "cpu_limit": 4,
        "memory_limit": "8g",
        "sizes": sizes,
        "font_sha256": hashlib.sha256(FONT.read_bytes()).hexdigest(),
        "results": results,
    }
    (folder / "ocr-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    print(
        "OCR_RESULTADO",
        json.dumps(
            {
                "sizes": sizes,
                "results": {
                    name: {key: value for key, value in row.items() if key != "pages"}
                    for name, row in results.items()
                },
            }
        ),
        flush=True,
    )
    if any(result["summary"]["all"]["success"] == 0 for result in results.values()):
        raise RuntimeError("Un extractor no procesó ninguna página; revisar el servicio.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--corpus-only", action="store_true")
    args = parser.parse_args()
    main(args.folder, args.corpus_only)
