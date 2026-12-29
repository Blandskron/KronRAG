"""Comprueba protocolos con modelos reales, CPU, Docker y PostgreSQL.

uv run python deploy/check_providers.py carpeta
Solo usa textos inventados y crea una base efímera. No es una medida de calidad.
Las imágenes y pesos se fijan; los tiempos son del equipo que ejecuta el guion.
"""

import argparse
import json
import subprocess
import time
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from benchmark import IMAGE, Platform, platform_on, serving

OLLAMA = (
    "ollama/ollama:0.13.5@sha256:2c9595c555fd70a28363489ac03bd5bf9e7c5bdf2890373c3a830ffd7252ce6d"
)
TEI = (
    "ghcr.io/huggingface/text-embeddings-inference:cpu-1.10"
    "@sha256:65757d88b73e0a897d63716e4069116e90789b3dd7524dab420133f175e3718f"
)
OLLAMA_MODELS = {
    "all-minilm:22m": "1b226e2802dbb772b5fc32a58f103ca1804ef7501331012de126ab22f67475ef",
    "qwen2.5:0.5b": "a8b0c51577010a279d933d14c2a8ab4b268079d44c5c8830c0a93900f1827c67",
}
TEI_MODEL = "intfloat/multilingual-e5-small"
TEI_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
DOCUMENTS = [
    {"external_id": "return", "text": "The return period is 30 days from delivery."},
    {"external_id": "delivery", "text": "The delivery period is 48 hours from payment."},
]
QUERY = "What is the return period?"


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, timeout=900
    ).stdout.strip()


def get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.load(response)


@contextmanager
def container(image: str, port: int, health: str, *options: str) -> Iterator[tuple[str, str]]:
    name = f"kronrag-provider-{uuid.uuid4().hex[:8]}"
    # No se expone el servidor fuera de este equipo y nunca se le dan secretos.
    docker("run", "--detach", "--name", name, "--publish", f"127.0.0.1::{port}", image, *options)
    try:
        address = "http://" + docker("port", name, str(port))
        for _ in range(300):
            try:
                with urllib.request.urlopen(address + health, timeout=5):
                    break
            except OSError:
                if docker("inspect", "--format", "{{.State.Running}}", name) != "true":
                    raise RuntimeError("El contenedor terminó antes de estar listo.") from None
                time.sleep(2)
        else:
            raise RuntimeError("El servidor no arrancó.")
        yield name, address
    except BaseException:
        subprocess.run(["docker", "logs", "--tail", "30", name], check=False, timeout=30)
        raise
    finally:
        docker("rm", "--force", name)


def connect(
    api: Platform, name: str, kind: str, url: str, model: str, **options: Any
) -> tuple[str, dict[str, Any]]:
    body = {
        "name": name,
        "kind": kind,
        "base_url": url,
        "model": model,
        "boundary": "local",
        "options": options,
    }
    identifier = api("POST", "/connections", body)["id"]
    result = api("POST", f"/connections/{identifier}/test")
    if not result["ok"]:
        raise RuntimeError(f"No se pudo probar {name}.")
    return identifier, result


def search(api: Platform, embedding: str, *, name: str, reranker: str | None = None) -> str:
    body: dict[str, Any] = {"name": name, "embedding_id": embedding}
    if reranker:
        body["rerank_id"] = reranker
        body["retrieval"] = {"mode": "hybrid", "rerank": 10}
    base = api("POST", "/knowledge-bases", body)["id"]
    api.load(base, DOCUMENTS)
    query = {"query": QUERY, "knowledge_base_ids": [base]}
    found = api("POST", "/search", query)
    signals = found["results"]
    if (
        {row["external_id"] for row in signals} != {"return", "delivery"}
        or found["warnings"]
        or not all("semantic" in row["signals"] for row in signals)
        or (reranker and not all("rerank" in row["signals"] for row in signals))
    ):
        raise RuntimeError(f"No se recuperaron los dos textos con las señales de {name}.")
    context = api("POST", "/context", query)
    if not context["sources"] or context["warnings"]:
        raise RuntimeError(f"No se obtuvo contexto con {name}.")
    print(f"{name}: search y context OK, {found['milliseconds']} ms", flush=True)
    return base


def main(folder: Path) -> None:
    folder.mkdir(exist_ok=True, parents=True)
    report: list[dict[str, Any]] = []
    with platform_on(f"kronrag_providers_{uuid.uuid4().hex[:8]}", folder) as api:
        with container(OLLAMA, 11434, "/api/version") as (name, url):
            for model in OLLAMA_MODELS:
                print(f"Descargando {model}…", flush=True)
                docker("exec", name, "ollama", "pull", model)
            tags = {row["name"]: row["digest"] for row in get(url + "/api/tags")["models"]}
            for model, digest in OLLAMA_MODELS.items():
                if tags.get(model, "").removeprefix("sha256:") != digest:
                    raise RuntimeError(f"El manifiesto de {model} no es el fijado.")
            embedding, checked = connect(
                api, "Ollama embeddings", "embedding", url + "/v1", "all-minilm:22m"
            )
            if checked["dimensions"] != 384:
                raise RuntimeError("Dimensión inesperada en Ollama.")
            base = search(api, embedding, name="Ollama")
            chat, chat_check = connect(api, "Ollama chat", "chat", url + "/v1", "qwen2.5:0.5b")
            if not chat_check["reply"]:
                raise RuntimeError("Ollama no devolvió texto al probar la conexión.")
            api("PATCH", f"/knowledge-bases/{base}", {"chat_id": chat})
            start = time.monotonic()
            answer = api(
                "POST",
                "/answers",
                {"query": QUERY, "knowledge_base_ids": [base], "max_output_tokens": 128},
            )
            if not answer["sources"] or not answer["answer"]:
                raise RuntimeError("Ollama no completó una respuesta con contexto.")
            report.append(
                {
                    "server": "Ollama",
                    "version": get(url + "/api/version")["version"],
                    "image": OLLAMA,
                    "models": tags,
                    "dimensions": checked["dimensions"],
                    "embedding": "ok",
                    "answer": answer["status"],
                    "answer_ms": round(1000 * (time.monotonic() - start)),
                }
            )
            print(json.dumps(report[-1]), flush=True)
        with container(TEI, 80, "/health", "--model-id", TEI_MODEL, "--revision", TEI_REVISION) as (
            _,
            url,
        ):
            embedding, checked = connect(
                api,
                "TEI embeddings",
                "embedding",
                url + "/v1",
                TEI_MODEL,
                query_prefix="query: ",
                document_prefix="passage: ",
            )
            if checked["dimensions"] != 384:
                raise RuntimeError("Dimensión inesperada en TEI.")
            search(api, embedding, name="TEI")
            report.append(
                {
                    "server": "Text Embeddings Inference",
                    "image": TEI,
                    "model": TEI_MODEL,
                    "revision": TEI_REVISION,
                    "dimensions": checked["dimensions"],
                    "embedding": "ok",
                }
            )
            print(json.dumps(report[-1]), flush=True)
            with serving(folder, "bge-reranker-v2-m3") as rerank_url:
                reranker, _ = connect(
                    api, "llama.cpp rerank", "rerank", rerank_url, "bge-reranker-v2-m3"
                )
                search(api, embedding, name="llama.cpp rerank", reranker=reranker)
                report.append(
                    {
                        "server": "llama.cpp",
                        "image": IMAGE,
                        "model": "bge-reranker-v2-m3",
                        "rerank": "ok",
                    }
                )
                print(json.dumps(report[-1]), flush=True)
    (folder / "provider-report.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    print("KRONRAG_PROVIDERS_OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
