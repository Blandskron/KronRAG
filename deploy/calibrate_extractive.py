"""T6-24: segunda señal explícita extractiva, aislada de la aplicación y etiquetas."""

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from deploy.benchmark import FILES, ROOT, Platform, obtain, platform_on
from kronrag.evaluation.calibration import calibration
from kronrag.evaluation.metrics import by_document, passage_score, score, summarize

SETS = ("empresa", "comercial", "cursos")
EMBEDDING = "multilingual-e5-small"
RETRIEVAL = {"mode": "hybrid", "top_k": 10, "rerank": 0}
MODEL = "deepset/xlm-roberta-base-squad2"
REVISION = "a5fab9908c8d856e8c583fd41ba6d92444e46477"
MODEL_FILES = {
    "model.safetensors": "b3b3953828b8bc7794dc785ab29fb35d1efc988531633dd7bcf871728f883dd1",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "config.json": "ca7df357689e66661e1ca8011eeea04d9981114e8f4989e8b89f79b78f931bda",
    "special_tokens_map.json": "7638f5bbbe86ef6d604ef28ad3647dc690d6d117c81c0d63e885416be8da1150",
    "tokenizer_config.json": "7a33226d4265e3989cc6341666af179d0cc710136f4059aae0dd8c0797cba556",
    "README.md": "c8eca2ff38b3e009236cad2fe0d8ee36ab81da7e5756862ca5308a4174a3b9a3",
}


def prepare(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for file, expected in MODEL_FILES.items():
        target = folder / file
        if not target.exists():
            partial = target.with_suffix(target.suffix + ".part")
            with (
                urllib.request.urlopen(
                    f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{file}", timeout=180
                ) as source,
                partial.open("wb") as output,
            ):
                shutil.copyfileobj(source, output)
            partial.replace(target)
        with target.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError(f"Huella incorrecta: {file}")


def verified(raw: str, passages: list[str]) -> dict[str, Any]:
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError
        if value.get("score") is None:
            return {"score": None, "reason": "worker_unknown"}
        source, start, end = (value[k] for k in ("source", "start", "end"))
        if not all(type(v) is int for v in (source, start, end)) or not 1 <= source <= len(
            passages
        ):
            raise ValueError
        text = passages[source - 1]
        if (
            not 0 <= start < end <= len(text)
            or value["quote"] != text[start:end]
            or not value["quote"].strip()
        ):
            raise ValueError
        if (
            type(value["score"]) not in (int, float)
            or not math.isfinite(value["score"])
            or not 0 <= value["score"] <= 1
        ):
            raise ValueError
        if type(value["margin"]) not in (int, float) or not math.isfinite(value["margin"]):
            raise ValueError
        return value
    except ValueError, TypeError, KeyError, IndexError:
        return {"score": None, "reason": "invalid_worker_output"}


# No resolver symlinks del intérprete: Python necesita encontrar pyvenv.cfg.
class Worker:
    def __init__(self, python: Path, folder: Path) -> None:
        self.process = subprocess.Popen(
            [
                str(python.absolute()),
                str(ROOT / "deploy/extractive_worker.py"),
                str(folder.resolve()),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=os.environ
            | {
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "TOKENIZERS_PARALLELISM": "false",
            },
        )
        try:
            if self.process.stdout is None or json.loads(self.process.stdout.readline()) != {
                "ready": True
            }:
                raise RuntimeError("Worker no disponible.")
        except ValueError, RuntimeError:
            self.close()
            raise

    def read(self, query: str, hits: list[dict[str, Any]]) -> dict[str, Any]:
        if (
            self.process.stdin is None
            or self.process.stdout is None
            or self.process.poll() is not None
        ):
            raise RuntimeError("Worker terminó antes de completar el ensayo.")
        passages = [hit["text"] for hit in hits]
        self.process.stdin.write(
            json.dumps({"query": query, "passages": passages}, ensure_ascii=False) + "\n"
        )
        self.process.stdin.flush()
        return verified(self.process.stdout.readline(), passages)

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        if self.process.stdout:
            self.process.stdout.close()


def corpus(name: str, part: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries = json.loads((ROOT / "tests" / "extractive" / f"{name}.json").read_text("utf-8"))
    documents, cases = [], []
    for i, entry in enumerate(entries):
        if entry["split"] != part:
            continue
        external_id = f"{name}-{i:02d}"
        text = "\n\n".join(entry["facts"])
        documents.append(
            {"external_id": external_id, "text": text, "title": entry["title"], "format": "text"}
        )
        for j, (query, fact, answer) in enumerate(
            zip(entry["positive"], entry["facts"], entry["answers"], strict=True)
        ):
            start = text.index(fact)
            cases.append(
                {
                    "id": f"{external_id}-p{j}",
                    "split": part,
                    "query": query,
                    "answerable": True,
                    "answer": answer,
                    "relevant": [external_id],
                    "passages": [
                        {
                            "external_id": external_id,
                            "text": fact,
                            "char_start": start,
                            "char_end": start + len(fact),
                        }
                    ],
                }
            )
        for j, query in enumerate(entry["negative"]):
            cases.append(
                {
                    "id": f"{external_id}-n{j}",
                    "split": part,
                    "query": query,
                    "answerable": False,
                    "relevant": [],
                    "passages": [],
                }
            )
    return documents, cases


def evaluate(api: Platform, model: Worker, name: str, embedding: str) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for part in ("ajuste", "prueba"):
        documents, cases = corpus(name, part)
        base = api(
            "POST",
            "/knowledge-bases",
            {"name": f"{name}-{part}", "embedding_id": embedding, "retrieval": RETRIEVAL},
        )["id"]
        api.load(base, documents)
        if api("GET", f"/knowledge-bases/{base}")["chunks"] < len(documents):
            raise RuntimeError(f"No se indexó todo el corte {name}/{part}.")
        for item in cases:
            start = time.monotonic()
            result = api("POST", "/search", {"query": item["query"], "knowledge_base_ids": [base]})
            hits = result["results"]
            retrieval_ms = (time.monotonic() - start) * 1000
            evidence: dict[str, Any]
            if result["warnings"]:
                evidence = {"score": None, "reason": "incomplete_search"}
                judge_ms = 0.0
                tokens = None
            elif not hits:
                evidence = {"score": None, "reason": "no_passages"}
                judge_ms = 0.0
                tokens = None
            else:
                judge_start = time.monotonic()
                evidence = model.read(item["query"], hits)
                judge_ms = (time.monotonic() - judge_start) * 1000
                tokens = {"input": evidence.get("input_tokens"), "output": 0}
            relevant = set(item["relevant"])
            ranked = by_document(
                ((hit["document_id"], hit["external_id"]) for hit in hits), relevant
            )
            # Comprobar la cita contra el tramo anotado, no solo pertenencia al fragmento.
            # Se registra por separado; no se proporciona al modelo ni afecta el umbral.
            correct_quote = False
            if evidence["score"] is not None and item["answerable"]:
                hit = hits[evidence["source"] - 1]
                correct_quote = any(
                    hit["external_id"] == passage["external_id"]
                    and passage["text"] in hit["text"]
                    and evidence["quote"] in passage["text"]
                    and evidence["quote"].strip().casefold() == item["answer"].strip().casefold()
                    for passage in item["passages"]
                )
            rows.append(
                {
                    "id": item["id"],
                    "split": part,
                    "answerable": item["answerable"],
                    "found": ranked,
                    "evidence": evidence,
                    "baseline": result["evidence"],
                    "correct_quote": correct_quote,
                    "retrieval_ms": round(retrieval_ms, 3),
                    "judge_ms": round(judge_ms, 3),
                    "milliseconds": round(retrieval_ms + judge_ms, 3),
                    "tokens": tokens,
                    **score(relevant, ranked, 10),
                    **passage_score(item["passages"], hits, 10),
                }
            )
    if not any(row["evidence"]["score"] is not None for row in rows):
        raise RuntimeError("No hubo ninguna inferencia válida.")
    measured = calibration(rows)
    baseline = calibration([row | {"evidence": row["baseline"]} for row in rows])
    positive = [r for r in rows if r["split"] == "prueba" and r["answerable"]]
    quoted = sum(r["correct_quote"] for r in positive)
    threshold = measured.get("threshold")
    accepted_quotes = sum(
        r["correct_quote"]
        and r["evidence"]["score"] is not None
        and threshold is not None
        and r["evidence"]["score"] >= threshold
        for r in positive
    )
    # Los unknown no se cuentan como rechazos falsos ni detecciones correctas; se publican
    # junto al porcentaje de citas anotadas, que evita confundir una cita existente con verdad.
    summaries = {
        part: summarize([r for r in rows if r["split"] == part]) for part in ("ajuste", "prueba")
    }
    for part in ("ajuste", "prueba"):
        selected = [r for r in rows if r["split"] == part]
        for field in ("retrieval_ms", "judge_ms"):
            timing = summarize([{"milliseconds": r[field]} for r in selected])
            summaries[part].update({f"{field}_{k}": v for k, v in timing.items()})
    return {
        "results": rows,
        "summaries": summaries,
        "calibration": measured,
        "baseline": baseline,
        "test_positive_quote_hits": quoted,
        "test_accepted_exact_quotes": accepted_quotes,
        "test_positive": len(positive),
    }


def main(folder: Path, name: str, python: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for file in ("model.onnx", "tokenizer.json"):
        path = folder / EMBEDDING / file
        path.parent.mkdir(exist_ok=True)
        shutil.copyfile(obtain(folder, file), path)
    model_folder = folder / "qa"
    prepare(model_folder)
    start = time.monotonic()
    worker = Worker(python, model_folder)
    try:
        with platform_on(f"kronrag_extractive_{uuid.uuid4().hex[:8]}", folder) as api:
            embedding = api.connect(EMBEDDING, "embedding", "builtin")
            result = evaluate(api, worker, name, embedding)
    finally:
        worker.close()
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "set": name,
        "corpus_sha256": hashlib.sha256(
            (ROOT / "tests/extractive" / f"{name}.json").read_bytes()
        ).hexdigest(),
        "architecture": platform.machine(),
        "cpu_threads": 4,
        "embedding": EMBEDDING,
        "embedding_sha256": FILES["model.onnx"][1],
        "tokenizer_sha256": FILES["tokenizer.json"][1],
        "reader": MODEL,
        "revision": REVISION,
        "model_files_sha256": MODEL_FILES,
        "reader_dependencies": subprocess.check_output(
            [str(python.absolute()), "-m", "pip", "freeze"], text=True
        ).splitlines(),
        "retrieval": RETRIEVAL,
        "elapsed_seconds": round(time.monotonic() - start, 2),
        "provider_cost_usd": 0,
        **result,
    }
    (folder / "extractive.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8"
    )
    print(
        "R7_EXTRACTIVA",
        json.dumps(
            {k: v for k, v in report.items() if k not in ("results", "calibration", "baseline")}
            | {
                "calibration": {k: v for k, v in result["calibration"].items() if k != "curve"},
                "baseline": {k: v for k, v in result["baseline"].items() if k != "curve"},
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--set", choices=SETS, required=True)
    parser.add_argument("--worker-python", type=Path, required=True)
    args = parser.parse_args()
    main(args.folder, args.set, args.worker_python)
