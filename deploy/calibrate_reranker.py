"""Mide R7 con un reordenador real, no con un proveedor simulado.

uv run --locked python deploy/calibrate_reranker.py carpeta
CPU, Docker, PostgreSQL y los tres conjuntos de aceptación. La primera descarga
incluye el modelo de embeddings y los pesos del reordenador, con sus huellas fijadas.
Elige un umbral por conjunto usando ajuste; publica también los fallos de prueba.
"""

import argparse
import json
import os
import platform
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from benchmark import FILES, IMAGE, ROOT, Platform, obtain, platform_on, serving

from kronrag.evaluation.calibration import calibration
from kronrag.evaluation.metrics import by_document, passage_score, score, summarize

SETS = ("empresa", "comercial", "cursos")
EMBEDDING = "multilingual-e5-small"
RERANKER = "bge-reranker-v2-m3"
RETRIEVAL = {"mode": "hybrid", "top_k": 10, "rerank": 20}


def measure(api: Platform, name: str, embedding: str, reranker: str) -> dict[str, Any]:
    corpus = ROOT / "tests" / "acceptance"
    documents = json.loads((corpus / f"{name}-documentos.json").read_text("utf-8"))
    cases = [
        json.loads(line)
        for line in (corpus / f"{name}-preguntas.jsonl").read_text("utf-8").splitlines()
    ]
    base = api(
        "POST",
        "/knowledge-bases",
        {"name": name, "embedding_id": embedding, "rerank_id": reranker, "retrieval": RETRIEVAL},
    )["id"]
    api.load(base, documents)
    if api("GET", f"/knowledge-bases/{base}")["chunks"] < len(documents):
        raise RuntimeError(f"No se indexó todo el conjunto {name}.")
    rows = []
    for case in cases:
        start = time.monotonic()
        response = api("POST", "/search", {"query": case["query"], "knowledge_base_ids": [base]})
        elapsed = round((time.monotonic() - start) * 1000, 3)
        results = response["results"]
        evidence = response["evidence"]
        if response["warnings"] or (
            results
            and (
                evidence["status"] != "unknown"
                or evidence["signal"] != "rerank"
                or evidence["score"] is None
                or not all("rerank" in hit["signals"] for hit in results)
            )
        ):
            raise RuntimeError(f"No llegó una señal completa de reordenado: {case['id']}.")
        relevant = set(case["relevant"])
        ranked = by_document(
            ((hit["document_id"], hit["external_id"]) for hit in results), relevant
        )
        rows.append(
            {
                "id": case["id"],
                "split": case["split"],
                "answerable": case["answerable"],
                "found": ranked,
                "evidence": evidence,
                "milliseconds": elapsed,
                **score(relevant, ranked, 10),
                **passage_score(case["passages"], results, 10),
            }
        )
    summary = {
        part: summarize([row for row in rows if row["split"] == part])
        for part in ("ajuste", "prueba")
    }
    return {"results": rows, "summaries": summary, "calibration": calibration(rows)}


def main(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    # Se comprueba siempre el original; se conserva una copia para el modelo integrado.
    for name in ("model.onnx", "tokenizer.json"):
        target = folder / EMBEDDING / name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(obtain(folder, name), target)
    started = time.monotonic()
    with (
        serving(folder, RERANKER) as address,
        platform_on(f"kronrag_calibrate_{uuid.uuid4().hex[:8]}", folder) as api,
    ):
        embedding = api.connect(EMBEDDING, "embedding", "builtin")
        reranker = api.connect(RERANKER, "rerank", address)
        results = {}
        for name in SETS:
            result = measure(api, name, embedding, reranker)
            results[name] = result
            print(
                "R7_REORDENADOR",
                name,
                json.dumps(
                    {
                        "summaries": result["summaries"],
                        "calibration": {
                            k: v for k, v in result["calibration"].items() if k != "curve"
                        },
                    }
                ),
                flush=True,
            )
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "architecture": platform.machine(),
        "cpu_threads": os.cpu_count(),
        "embedding": EMBEDDING,
        "embedding_sha256": FILES["model.onnx"][1],
        "reranker": RERANKER,
        "reranker_sha256": FILES[RERANKER][1],
        "server_image": IMAGE,
        "retrieval": RETRIEVAL,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "provider_cost_usd": 0,
        "sets": results,
    }
    (folder / "reranker-calibration.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    print(
        "R7_RESULTADO",
        json.dumps(
            {
                "elapsed_seconds": report["elapsed_seconds"],
                "meets_r7": all(r["calibration"].get("meets_r7") is True for r in results.values()),
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    main(parser.parse_args().folder)
