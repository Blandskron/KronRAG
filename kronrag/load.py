"""Deja una base con lo que hay en una carpeta, por la API, como lo haría una aplicación.

Cada archivo es un documento, y su ``external_id`` es su ruta dentro de la carpeta, con el prefijo
delante. Repetirlo solo sube lo nuevo y lo cambiado.
"""

import hashlib
import json
import os
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from kronrag.extraction.detect import TYPES

_PARALLEL = 4
_ATTEMPTS = 5
_RETRYABLE = frozenset({429, 502, 503, 504})
_PAGE = 200


class Rejected(Exception):
    """La API dijo que no. El texto es el suyo, para quien ejecuta la orden."""

    def __init__(self, detail: str, status: int = 0) -> None:
        super().__init__(detail)
        self.status = status


@dataclass(slots=True)
class Report:
    counts: Counter[str] = field(default_factory=Counter)
    failures: list[str] = field(default_factory=list)

    def did(self, what: str, name: str) -> None:
        self.counts[what] += 1
        print(f"{what}: {name}", flush=True)

    def failed(self, name: str, why: str) -> None:
        self.failures.append(name)
        print(f"error: {name}: {why}", file=sys.stderr, flush=True)


def connect(url: str, key: str) -> httpx.Client:
    headers = {"Authorization": f"Bearer {key}", "User-Agent": "KronRAG"}
    return httpx.Client(base_url=url, headers=headers, timeout=120)


def _call(http: httpx.Client, method: str, path: str, **options: Any) -> Any:
    """Repite lo que puede ser pasajero: con ``external_id``, subir dos veces no duplica."""
    file: Path | None = options.pop("file", None)
    for attempt in range(1, _ATTEMPTS + 1):
        pause = float(2 ** (attempt - 1))
        try:
            if file is None:
                response = http.request(method, f"/api/v1{path}", **options)
            else:
                with file.open("rb") as data:
                    sent = {"file": (file.name, data)}
                    response = http.request(method, f"/api/v1{path}", files=sent, **options)
        except httpx.TransportError as error:
            if attempt == _ATTEMPTS:
                raise Rejected(f"KronRAG no responde ({type(error).__name__}).") from error
        else:
            if response.is_success:
                return response.json() if response.content else None
            if response.status_code not in _RETRYABLE or attempt == _ATTEMPTS:
                raise Rejected(_reason(response), response.status_code)
            asked = response.headers.get("Retry-After", "")
            pause = min(float(asked), 60) if asked.isdecimal() else pause
        time.sleep(pause)
    raise AssertionError


def _reason(response: httpx.Response) -> str:
    try:
        return str(response.json()["detail"])
    except ValueError, KeyError, TypeError:
        return f"HTTP {response.status_code}"


def _files(folder: Path) -> Iterator[tuple[str, Path]]:
    """Ruta relativa y archivo. Ni ocultos ni enlaces, que podrían llevar fuera de la carpeta."""

    def stop(error: OSError) -> None:
        # Seguir sin una carpeta haría creer que sus documentos ya no existen.
        raise SystemExit(f"No se puede leer {error.filename}.")

    for root, folders, names in os.walk(folder, onerror=stop):
        folders[:] = sorted(
            name
            for name in folders
            if not name.startswith(".") and not Path(root, name).is_symlink()
        )
        for name in sorted(names):
            path = Path(root, name)
            if name.startswith(".") or path.is_symlink() or not path.is_file():
                continue
            # macOS separa las tildes al nombrar: sin esto, la misma ruta sería otro documento.
            yield unicodedata.normalize("NFC", path.relative_to(folder).as_posix()), path


def _one(http: httpx.Client, base: str, name: str, path: Path, *, dry: bool) -> tuple[str, str]:
    """Qué se hizo con el archivo y qué documento hay que esperar, si hay alguno."""
    listing = f"/knowledge-bases/{base}/documents"
    found = _call(http, "GET", listing, params={"external_id": name})["items"]
    if not found:
        fields: dict[str, str] = {"external_id": name}
        what = "nuevo"
    else:
        document = _call(http, "GET", f"/documents/{found[0]['id']}")
        latest = document["versions"][0]
        with path.open("rb") as data:
            same = hashlib.file_digest(data, "sha256").hexdigest() == latest["sha256"]
        if same and latest["status"] != "failed":
            waiting = document["status"] == "processing"
            return "igual", document["id"] if waiting else ""
        if same:
            if not dry:
                _call(http, "POST", f"/documents/{document['id']}/retry")
            return "reintentado", document["id"]
        # Hasta la 0.3.0, la API quitaba lo que no se repetía, y --url puede ser una de esas:
        # sin esto, un documento restringido dejaría de estarlo al cambiar su archivo.
        fields = {"external_id": name, "attributes": json.dumps(document["attributes"])}
        if document["allowed_principals"] is not None:
            fields["allowed_principals"] = json.dumps(document["allowed_principals"])
        what = "cambiado"
    if dry:
        return what, ""
    accepted = _call(http, "POST", listing, file=path, data=fields)
    return what, accepted["document"]["id"]


def _gone(http: httpx.Client, base: str, prefix: str, present: set[str]) -> list[tuple[str, str]]:
    """Los documentos de este prefijo, cargados como archivo, que ya no están en la carpeta."""
    gone: list[tuple[str, str]] = []
    offset = 0
    while True:
        params = {"limit": _PAGE, "offset": offset}
        page = _call(http, "GET", f"/knowledge-bases/{base}/documents", params=params)["items"]
        for document in page:
            name = document["external_id"] or ""
            if document["source"] == "file" and name.startswith(prefix) and name not in present:
                gone.append((name, document["id"]))
        if len(page) < _PAGE:
            return sorted(gone)
        offset += _PAGE


def _wait(http: httpx.Client, pending: dict[str, str], report: Report, timeout: float) -> None:
    limit = time.monotonic() + timeout
    while pending:
        for document_id, name in list(pending.items()):
            try:
                document = _call(http, "GET", f"/documents/{document_id}")
            except Rejected as error:
                report.failed(name, str(error))
                del pending[document_id]
                continue
            latest = document["versions"][0]
            if latest["status"] == "failed":
                # Con una versión anterior, el documento sigue listo: hay que mirar la última.
                report.failed(name, latest["error"] or "No se pudo procesar.")
            elif document["status"] == "processing":
                # Se procesan más o menos en orden: preguntar por los siguientes no aporta.
                break
            del pending[document_id]
        if pending:
            if time.monotonic() > limit:
                for name in pending.values():
                    report.failed(name, f"sigue en proceso tras {timeout:.0f} s.")
                return
            time.sleep(1)


def run(
    folder: Path,
    *,
    url: str,
    base: str,
    prefix: str = "",
    delete: bool = False,
    dry: bool = False,
    wait: bool = True,
    timeout: float = 1800,
    connect: Callable[[str, str], httpx.Client] = connect,
) -> Report:
    key = os.environ.get("KRONRAG_API_KEY")
    if not key:
        raise SystemExit("Pon en KRONRAG_API_KEY una clave que lea y escriba documentos.")
    if not base:
        raise SystemExit("Indica la base con --knowledge-base o en KRONRAG_BASE.")
    if not folder.is_dir():
        raise SystemExit(f"No existe la carpeta {folder}.")
    prefix = f"{prefix.strip('/')}/" if prefix.strip("/") else ""
    if delete and not prefix:
        # Sin él se borraría también lo que cargó otra carpeta o la aplicación.
        raise SystemExit("--delete necesita --prefix: solo borra lo que empieza por él.")
    everything = {prefix + name: path for name, path in _files(folder)}
    wanted = {name: path for name, path in everything.items() if path.suffix.lower() in TYPES}
    if not wanted:
        # También es lo que se ve si la carpeta no se montó bien en el contenedor.
        raise SystemExit(f"No hay archivos que cargar en {folder}.")

    report = Report()
    for name in everything.keys() - wanted.keys():
        report.counts["no admitido"] += 1
        print(f"no admitido: {name}", file=sys.stderr)
    pending: dict[str, str] = {}
    with connect(url, key) as http, ThreadPoolExecutor(_PARALLEL) as pool:
        try:
            _call(http, "GET", f"/knowledge-bases/{base}")
        except Rejected as error:
            raise SystemExit(str(error)) from error
        tasks = {
            name: pool.submit(_one, http, base, name, path, dry=dry)
            for name, path in wanted.items()
        }
        for name, task in tasks.items():
            try:
                what, document_id = task.result()
            except (Rejected, OSError) as error:
                report.failed(name, str(error))
                continue
            if what == "igual":
                report.counts[what] += 1
            else:
                report.did(what, name)
            if document_id:
                pending[document_id] = name
        if delete:
            for name, document_id in _gone(http, base, prefix, set(everything)):
                try:
                    if not dry:
                        _call(http, "DELETE", f"/documents/{document_id}")
                    report.did("borrado", name)
                except Rejected as error:
                    # Ya no está: lo borró otro, o este mismo en un intento que no vio terminar.
                    if error.status != 404:
                        report.failed(name, str(error))
        if wait and not dry:
            _wait(http, pending, report, timeout)
    return report
