"""T3-14 quinto ensayo independiente: PP-StructureV3 contra Docling EasyOCR."""

import argparse
import json
import os
import platform
import selectors
import subprocess
import time
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from deploy.compare_ocr import DOCLING, ROOT, docker, image_size, memory_peak, normalize, running
from deploy.compare_ocr_structure import docling_preset, measure, ready
from deploy.ocr_fifth_corpus import render_fifth

IMAGE = "kronrag:ocr-paddle-bench"
PADDLE = ROOT / "deploy/ocr/paddle"


def decode(result: dict[str, Any]) -> tuple[str, list[list[list[str]]], str]:
    """Respeta el orden del modelo; no inventa estructura ni usa etiquetas."""
    page = result.get("res", result)
    if not isinstance(page, dict):
        raise ValueError("Página inválida.")
    blocks, tables = page.get("parsing_res_list"), page.get("table_res_list", [])
    if not isinstance(blocks, list) or not isinstance(tables, list):
        raise ValueError("Formato de página inválido.")
    fragments: list[str] = []
    grids: list[list[list[str]]] = []
    for block in blocks:
        label, content = block["block_label"], block["block_content"]
        if not isinstance(label, str) or not isinstance(content, str):
            raise ValueError("Bloque inválido.")
        if label != "table":
            fragments.append(content)
            continue
        soup = BeautifulSoup(content, "html.parser")
        table_tags = soup.find_all("table")
        if len(table_tags) != 1:
            raise ValueError("HTML tabular inválido.")
        grid: list[list[str]] = []
        for row in table_tags[0].find_all("tr"):
            cells = row.find_all(["td", "th"], recursive=False)
            if not cells or any(
                c.get("rowspan", "1") != "1" or c.get("colspan", "1") != "1" for c in cells
            ):
                raise ValueError("Tabla sin cuadrícula literal.")
            grid.append([normalize(c.get_text(" ", strip=True)) for c in cells])
        if not grid or any(len(r) != len(grid[0]) for r in grid):
            raise ValueError("Filas irregulares.")
        grids.append(grid)
        fragments.extend(cell for row in grid for cell in row)
    if len(grids) != len(tables):
        raise ValueError("Tablas de layout y reconocimiento no coinciden.")
    return " ".join(fragments), grids, "success"


class Worker:
    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self.process = process
        self.buffer = bytearray()

    def receive(self, timeout: int) -> dict[str, Any]:
        stream = self.process.stdout
        if stream is None:
            raise RuntimeError("Worker sin salida.")
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ)
            while True:
                newline = self.buffer.find(b"\n")
                if newline >= 0:
                    line = bytes(self.buffer[:newline])
                    del self.buffer[: newline + 1]
                    prefix = b"KRON_PADDLE_JSON "
                    if not line.startswith(prefix):
                        # La biblioteca nativa puede escribir mensajes fuera del protocolo.
                        continue
                    result = json.loads(line[len(prefix) :])
                    if not isinstance(result, dict):
                        raise ValueError("Mensaje del worker inválido.")
                    return result
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise RuntimeError("Tiempo de respuesta del worker agotado.")
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    raise RuntimeError("El worker se detuvo.")
                self.buffer.extend(chunk)
                if len(self.buffer) > 16 * 1024**2:
                    raise RuntimeError("Respuesta excesiva del worker.")

    def extract(self, path: Path) -> tuple[str, list[list[list[str]]], str]:
        stream = self.process.stdin
        if stream is None:
            raise RuntimeError("Worker sin entrada.")
        stream.write((json.dumps({"file": path.name}) + "\n").encode())
        stream.flush()
        result = self.receive(300)
        if "error" in result:
            print(f"PP-StructureV3 rechazó una página: {result['error']}", flush=True)
            raise ValueError("No se extrajo la página.")
        return decode(result["result"])


def run(folder: Path, corpus_only: bool) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    corpus = folder / "corpus"
    cases = render_fifth(corpus)
    (folder / "corpus.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n")
    if corpus_only:
        return
    report: dict[str, Any] = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "platform": platform.platform(),
        "cpu": os.cpu_count(),
        "models": json.loads((PADDLE / "models.json").read_text()),
        "results": {},
    }
    report_path = folder / "ocr-fifth-report.json"

    def save() -> None:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    # Primero el control conocido; se ejecuta solo con el corpus nuevo.
    docker("pull", DOCLING)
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
        url = ready(name)
        report["results"]["docling_easyocr"] = measure(
            cases, corpus, lambda path: docling_preset(url, path, "easyocr", "es", None)
        )
        report["results"]["docling_easyocr"].update(
            version=DOCLING, peak_memory_bytes=memory_peak(name), image_bytes=image_size(DOCLING)
        )
        save()
    started = time.monotonic()
    docker("build", "--tag", IMAGE, str(PADDLE), timeout=2400)
    report["build_seconds"] = round(time.monotonic() - started, 2)
    save()
    with running(
        IMAGE,
        "--network=none",
        "--volume",
        f"{corpus.resolve()}:/corpus:ro",
        "--volume",
        f"{PADDLE / 'worker.py'}:/experiment/worker.py:ro",
        "--entrypoint",
        "sleep",
        command=("infinity",),
    ) as name:
        started = time.monotonic()
        with subprocess.Popen(
            ["docker", "exec", "-i", name, "python", "/experiment/worker.py"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as process:
            try:
                worker = Worker(process)
                init = worker.receive(600)
                if not init.get("ready"):
                    raise RuntimeError("No se inició PP-StructureV3.")
                setup = round(time.monotonic() - started, 2)
                result = measure(cases, corpus, worker.extract)
                result.update(
                    versions=init["versions"],
                    setup_seconds=setup,
                    peak_memory_bytes=memory_peak(name),
                    image_bytes=image_size(IMAGE),
                )
                report["results"]["paddle_structure"] = result
                save()
            finally:
                if process.stdin is not None:
                    process.stdin.close()
                if process.poll() is None:
                    try:
                        process.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=15)
    print(
        "OCR_PADDLE_RESULTADO",
        json.dumps(
            {
                "commit": report["commit"],
                "build_seconds": report["build_seconds"],
                "results": {
                    k: {x: y for x, y in v.items() if x != "pages"}
                    for k, v in report["results"].items()
                },
            }
        ),
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--corpus-only", action="store_true")
    args = parser.parse_args()
    run(args.folder, args.corpus_only)


if __name__ == "__main__":
    main()
