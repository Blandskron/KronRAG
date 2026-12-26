"""Mide KronRAG con modelos reales, en español.

Uso: ``uv run python deploy/benchmark.py carpeta [--set sqac] [--embedding builtin]
[--questions 150] [--rerank 20] [--answers 30]``

Los conjuntos son el de referencia, de ``tests/reference``, y SQAC, público. Necesita Docker y
PostgreSQL, como las pruebas. En ``carpeta`` guarda lo que descarga la primera vez (hasta 6,3 GB,
según lo que se mida) y siempre comprueba su huella. Todo corre en este equipo. Crea su propia
base de datos y la borra.
"""

import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SERVER = os.environ.get("KRONRAG_TEST_DATABASE", "postgresql://postgres@127.0.0.1:55432")
# llama.cpp b13642: habla el protocolo de OpenAI y no necesita tarjeta gráfica.
IMAGE = (
    "ghcr.io/ggml-org/llama.cpp"
    "@sha256:f023d5250214d4f28efa3edba6d095d8fe60cd8717d18f195135bf51827c4170"
)
HUB = "https://huggingface.co"
FILES = {
    # Nombre: dirección con su revisión, y huella.
    "bge-m3": (
        "ggml-org/bge-m3-Q8_0-GGUF/resolve/9eba04c5d75b/bge-m3-q8_0.gguf",
        "aa473d51f451a22f0fcf39ba3330c14bed38a385712b1113440f69df4047a173",
    ),
    "bge-reranker-v2-m3": (
        "gpustack/bge-reranker-v2-m3-GGUF/resolve/3093af03b1a6/bge-reranker-v2-m3-Q8_0.gguf",
        "a43c7c9b11a4c1517e5bf95151960e1621d1b72f7a493364b01e386cf1aaa1d3",
    ),
    "granite-4.0-micro": (
        "ibm-granite/granite-4.0-micro-GGUF/resolve/55cded3dcb8a/granite-4.0-micro-Q4_K_M.gguf",
        "97c417dcc0534b0737c74016fb2af083cb17c3b51eaac621192d23961b7024eb",
    ),
    "Qwen3-4B": (
        "Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e/Qwen3-4B-Q4_K_M.gguf",
        "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5",
    ),
    "model.onnx": (
        "intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3"
        "/onnx/model_qint8_avx512_vnni.onnx",
        "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
    ),
    "tokenizer.json": (
        "intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3"
        "/onnx/tokenizer.json",
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
    "dev": (
        "datasets/PlanTL-GOB-ES/SQAC/resolve/f9928e8819596a601b8887cc5f8598b15d589a82/dev.json",
        "ec748f222626e5081a34193ca469bcf8112092837678a6948a2d6ae7d6629d1a",
    ),
    "test": (
        "datasets/PlanTL-GOB-ES/SQAC/resolve/f9928e8819596a601b8887cc5f8598b15d589a82/test.json",
        "af84d20d4afeba9a6936c3c7d8b5f577a15af5461c8f0e29f94286bb2205b18d",
    ),
}
# Opciones de cada servidor. El juez no «piensa»: solo se le pide un veredicto con forma fija.
OPTIONS = {
    "bge-m3": ["--embedding", "--ctx-size", "8192", "--ubatch-size", "4096"],
    "bge-reranker-v2-m3": ["--reranking", "--ctx-size", "8192", "--ubatch-size", "4096"],
    "granite-4.0-micro": ["--ctx-size", "8192", "--parallel", "1"],
    "Qwen3-4B": ["--ctx-size", "12288", "--parallel", "1", "--reasoning", "off"],
}


# Sin espera activa y con un núcleo libre: si el equipo hace algo más, los hilos no se estorban.
THREADS = str(max(1, (os.cpu_count() or 2) // 2 - 1))
COMMON = ["--threads", THREADS, "--poll", "0", "--load-mode", "none"]


def obtain(folder: Path, name: str) -> Path:
    address, expected = FILES[name]
    path = folder / address.rpartition("/")[2]
    if not path.exists():
        print(f"Descargando {path.name}…", flush=True)
        partial = path.with_suffix(".part")
        with urllib.request.urlopen(f"{HUB}/{address}") as source, partial.open("wb") as target:
            while block := source.read(1 << 20):
                target.write(block)
        partial.replace(path)
    with path.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != expected:
        raise SystemExit(f"{path} no es el archivo esperado. Bórralo y repite.")
    return path


@contextmanager
def serving(folder: Path, name: str) -> Iterator[str]:
    """Un modelo, solo mientras se usa. Devuelve su dirección."""
    model = obtain(folder, name)
    container = f"kronrag-benchmark-{name.lower()}-{uuid.uuid4().hex[:6]}"
    command = ["docker", "run", "--rm", "--detach", "--name", container]
    command += ["--publish", "127.0.0.1::8080", "--volume", f"{folder.resolve()}:/models:ro"]
    command += [IMAGE, "--model", f"/models/{model.name}", *COMMON, *OPTIONS[name]]
    subprocess.run(command, check=True, capture_output=True)
    try:
        port = subprocess.run(
            ["docker", "port", container, "8080"], check=True, capture_output=True, text=True
        ).stdout.strip()
        for _ in range(900):
            try:
                with urllib.request.urlopen(f"http://{port}/health", timeout=5):
                    break
            except OSError:
                time.sleep(1)
        else:
            raise SystemExit(f"El modelo {model.name} no arrancó.")
        yield f"http://{port}/v1"
    finally:
        subprocess.run(["docker", "rm", "--force", container], capture_output=True)


def sqac(folder: Path) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Todos los párrafos de las dos partes, y las preguntas de la de prueba."""
    documents: dict[str, dict[str, str]] = {}
    cases = []
    for part in ("dev", "test"):
        for article in json.loads(obtain(folder, part).read_text("utf-8"))["data"]:
            for paragraph in article["paragraphs"]:
                text = paragraph["context"].strip()
                document = documents.setdefault(
                    text,
                    {"text": text, "title": article["title"], "external_id": f"p{len(documents)}"},
                )
                if part == "test":
                    cases += [
                        {
                            "query": item["question"],
                            "relevant": [document["external_id"]],
                            "facts": [item["answers"][0]["text"]],
                        }
                        for item in paragraph["qas"]
                    ]
    return list(documents.values()), cases


def reference() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """El mismo de ``tests/test_reference.py``."""
    folder = ROOT / "tests" / "reference"
    corpus = json.loads((folder / "documentos.json").read_text("utf-8"))
    codes = json.loads((ROOT / "tests" / "regression" / "codigos.json").read_text("utf-8"))
    corpus |= {name: {"text": text} for name, text in codes["documents"].items()}
    documents = [
        {
            "text": document["text"],
            "external_id": name,
            "format": "markdown",
            "allowed_principals": document.get("principals"),
        }
        for name, document in corpus.items()
    ]
    lines = (folder / "preguntas.jsonl").read_text("utf-8").splitlines()
    return documents, [json.loads(line) for line in lines] + codes["questions"]


def sample(cases: list[dict[str, Any]], size: int) -> list[dict[str, Any]]:
    """Siempre la misma."""
    return random.Random(7).sample(cases, min(size, len(cases)))  # noqa: S311


class Platform:
    """La API de KronRAG en este proceso, con sus trabajos en hilos."""

    def __init__(self, client: Any, key: str) -> None:
        self._client = client
        self._headers = {"Authorization": f"Bearer {key}"}

    def __call__(self, method: str, path: str, body: Any = None) -> Any:
        response = self._client.request(
            method, f"/api/v1{path}", json=body, headers=self._headers, timeout=600
        )
        if response.status_code >= 400:
            raise SystemExit(f"{method} {path}: {response.text}")
        return response.json() if response.content else None

    def connect(self, name: str, kind: str, url: str) -> str:
        body = {"name": name, "kind": kind, "base_url": url, "model": name, "boundary": "local"}
        found = self("POST", "/connections", body)["id"]
        self("POST", f"/connections/{found}/test")
        return str(found)

    def load(self, base_id: str, documents: list[dict[str, Any]]) -> None:
        path = f"/knowledge-bases/{base_id}/documents/text"
        with ThreadPoolExecutor(8) as pool:
            sent = [pool.submit(self, "POST", path, document) for document in documents]
            for one in sent:
                one.result()
        self.work()

    def work(self) -> None:
        """Hasta que no quede nada pendiente."""
        from kronrag import worker

        def drain() -> None:
            while worker.run_one():
                pass

        threads = [threading.Thread(target=drain) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def measure(
        self, set_id: str, label: str, judge: str | None = None, **retrieval: Any
    ) -> dict[str, Any]:
        body = {"k": 10, "label": label, "retrieval": retrieval, "judge_id": judge}
        run = self("POST", f"/evaluation-sets/{set_id}/runs", body)["id"]
        self.work()
        found = self("GET", f"/evaluation-runs/{run}")
        if found["status"] != "succeeded":
            raise SystemExit(f"{label}: {found['status']} {found['error']}")
        return dict(found)


@contextmanager
def platform_on(database: str, folder: Path) -> Iterator[Platform]:
    import psycopg

    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{database}"
    os.environ["KRONRAG_PRIVATE_PROVIDERS"] = "127.0.0.1"
    os.environ["KRONRAG_MODELS_DIR"] = str(folder)
    os.environ["KRONRAG_PROVIDER_TIMEOUT"] = "600"
    os.environ["KRONRAG_RERANK_TIMEOUT"] = "600"
    os.environ["KRONRAG_JOB_LEASE"] = "1800"
    with (
        tempfile.TemporaryDirectory(prefix="kronrag-", ignore_cleanup_errors=True) as data,
        psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin,
    ):
        os.environ["KRONRAG_DATA_DIR"] = data
        admin.execute(f'CREATE DATABASE "{database}"')
        try:
            from fastapi.testclient import TestClient

            from kronrag.access import services
            from kronrag.access.actor import SCOPES, Actor
            from kronrag.api.app import create_app
            from kronrag.cli import _migrate
            from kronrag.core.db import engine, transaction
            from kronrag.extraction.formats import extract
            from kronrag.ingestion import pipeline

            # Es texto nuestro: no hace falta un proceso aparte por párrafo.
            pipeline.extract_file = lambda path, kind: extract(kind, path.read_bytes())
            _migrate()
            with transaction() as session:
                user = services.create_organization(
                    session,
                    organization="Medida",
                    name="Medida",
                    email="medida@example.com",
                    password=uuid.uuid4().hex,
                )
                _, key = services.create_key(
                    session,
                    Actor(user.organization_id, "benchmark", SCOPES),
                    name="medida",
                    scopes=sorted(SCOPES),
                    knowledge_base_ids=None,
                    expires_at=None,
                )
            with TestClient(create_app(), base_url="http://localhost:8060") as client:
                yield Platform(client, key)
            engine().dispose()
        finally:
            admin.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


def table(runs: list[dict[str, Any]], compared: list[dict[str, Any] | None]) -> str:
    lines = ["| Búsqueda | Recall@10 | nDCG@10 | MRR | p50 | nDCG frente a la híbrida |"]
    lines.append("|---|---|---|---|---|---|")
    for run, against in zip(runs, compared, strict=True):
        found, change = run["metrics"], "—"
        if against:
            ndcg = against["metrics"]["ndcg"]
            change = f"{ndcg['change']:+.3f} [{ndcg['low']:+.3f}, {ndcg['high']:+.3f}]"
        lines.append(
            f"| {run['label']} | {found['recall']:.3f} | {found['ndcg']:.3f} | "
            f"{found['mrr']:.3f} | {found['p50_milliseconds']:.0f} ms | {change} |"
        )
    return "\n".join(lines)


ANSWERS = {
    "fidelity": "Fidelidad",
    "citations": "Citas exactas",
    "relevance": "Relevancia",
    "coverage": "Cobertura",
    "abstention": "Acierta al callar",
}


def answered(run: dict[str, Any]) -> str:
    found, answers = run["metrics"], run["answers"]
    lines = ["| Respuestas | Media |", "|---|---|"]
    for name, label in ANSWERS.items():
        if found.get(name) is not None:
            lines.append(f"| {label} | {found[name]:.3f} |")
    lines.append(f"\nJuez: {json.dumps(answers['controls'])}, sin veredicto {answers['unjudged']}")
    return "\n".join(lines)


def main(options: argparse.Namespace) -> None:
    folder: Path = options.folder
    folder.mkdir(parents=True, exist_ok=True)
    documents, cases = sqac(folder) if options.set == "sqac" else reference()
    asked = sample(cases, options.questions) if options.questions else cases
    started = time.monotonic()
    with (
        platform_on(f"kronrag_benchmark_{uuid.uuid4().hex[:8]}", folder) as api,
        ExitStack() as models,
    ):
        if options.embedding == "builtin":
            model = "multilingual-e5-small"
            for name in ("model.onnx", "tokenizer.json"):
                target = folder / model / name
                if not target.exists():
                    target.parent.mkdir(exist_ok=True)
                    shutil.copyfile(obtain(folder, name), target)
            embedding = api.connect(model, "embedding", "builtin")
        else:
            model = "bge-m3"
            embedding = api.connect(
                model, "embedding", models.enter_context(serving(folder, model))
            )
        base = {"name": options.set, "embedding_id": embedding}
        if options.rerank:
            address = models.enter_context(serving(folder, "bge-reranker-v2-m3"))
            base["rerank_id"] = api.connect("bge-reranker-v2-m3", "rerank", address)
        base_id = api("POST", "/knowledge-bases", base)["id"]
        api.load(base_id, documents)
        chunks = api("GET", f"/knowledge-bases/{base_id}")["chunks"]
        print(f"{options.set}, {model}")
        print(f"{len(documents)} documentos, {chunks} fragmentos, {len(asked)} preguntas")
        print(f"Indexado en {time.monotonic() - started:.0f} s\n", flush=True)
        path = f"/knowledge-bases/{base_id}/evaluation-sets"
        set_id = api("POST", path, {"name": "Búsqueda", "cases": asked})["id"]
        plans: list[tuple[str, dict[str, Any]]] = [
            ("Híbrida", {"mode": "hybrid"}),
            ("Por palabras", {"mode": "lexical"}),
            ("Semántica", {"mode": "semantic"}),
        ]
        if options.rerank:
            count = options.rerank
            plans.append((f"Híbrida, reordena {count}", {"mode": "hybrid", "rerank": count}))
        runs = [api.measure(set_id, label, **retrieval) for label, retrieval in plans]
        first = runs[0]["id"]
        compared = [None] + [
            api("GET", f"/evaluation-runs/{run['id']}/comparison?baseline={first}")
            for run in runs[1:]
        ]
        print(table(runs, compared) + "\n", flush=True)
        if options.answers:
            chat = models.enter_context(serving(folder, "granite-4.0-micro"))
            judge = models.enter_context(serving(folder, "Qwen3-4B"))
            chat_id = api.connect("granite-4.0-micro", "chat", chat)
            judge_id = api.connect("Qwen3-4B", "chat", judge)
            api("PATCH", f"/knowledge-bases/{base_id}", {"chat_id": chat_id})
            few = sample(cases, options.answers)
            set_id = api("POST", path, {"name": "Respuestas", "cases": few})["id"]
            run = api.measure(set_id, "Respuestas", judge_id, mode="hybrid")
            print(f"{len(few)} preguntas respondidas por granite-4.0-micro")
            print(answered(run) + "\n", flush=True)
    print(f"{platform.processor()}, {os.cpu_count()} hilos. {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="dónde están o se guardan los modelos")
    parser.add_argument("--set", choices=("reference", "sqac"), default="reference")
    parser.add_argument("--embedding", choices=("bge-m3", "builtin"), default="bge-m3")
    parser.add_argument("--questions", type=int, default=0, help="una muestra; 0, todas")
    parser.add_argument("--rerank", type=int, default=0, help="cuántos reordena, si se mide")
    parser.add_argument("--answers", type=int, default=0, help="preguntas que además se responden")
    main(parser.parse_args())
