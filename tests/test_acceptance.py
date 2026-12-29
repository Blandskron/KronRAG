"""Conjuntos de aceptación (T6-18); la medición usa el modelo real dentro de la imagen."""

import json
import os
import platform
import time
from pathlib import Path

import httpx
import pytest
from test_image import IMAGE, address, key, run
from test_image import stack as stack

from kronrag.evaluation.calibration import calibration
from kronrag.evaluation.metrics import by_document, passage_score, score, summarize

ROOT = Path(__file__).parent / "acceptance"
SETS = ("empresa", "comercial", "cursos")


def load(name):
    documents = json.loads((ROOT / f"{name}-documentos.json").read_text("utf-8"))
    cases = [
        json.loads(line)
        for line in (ROOT / f"{name}-preguntas.jsonl").read_text("utf-8").splitlines()
    ]
    return documents, cases


@pytest.mark.parametrize("name", SETS)
def test_acceptance_corpus(name):
    documents, cases = load(name)
    texts = {doc["external_id"]: doc["text"] for doc in documents}
    assert len(texts) == len(documents) >= 20
    assert (
        len({case["id"] for case in cases}) == len({case["query"] for case in cases}) == len(cases)
    )
    assert len(cases) >= 100
    splits = {split: [c for c in cases if c["split"] == split] for split in ("ajuste", "prueba")}
    assert sum(map(len, splits.values())) == len(cases)
    referenced = {}
    for split, group in splits.items():
        assert len(group) >= 40
        assert sum(not case["answerable"] for case in group) * 5 == len(group)
        referenced[split] = {doc for case in group for doc in case["relevant"]}
        for case in group:
            assert bool(case["relevant"]) == bool(case["passages"]) == case["answerable"]
            assert bool(case["facts"]) == case["answerable"]
            for passage in case["passages"]:
                start, end = passage["char_start"], passage["char_end"]
                assert 0 <= start < end
                assert texts[passage["external_id"]][start:end] == passage["text"]
                assert passage["text"] in case["facts"]
            assert {p["external_id"] for p in case["passages"]} == set(case["relevant"])
    assert referenced["ajuste"].isdisjoint(referenced["prueba"])
    assert referenced["ajuste"] | referenced["prueba"] == set(texts)


def request(client, method, path, **kwargs):
    response = client.request(method, f"/api/v1{path}", **kwargs)
    response.raise_for_status()
    return response.json()


def measure(client, name, connection):
    documents, cases = load(name)
    base = request(
        client, "POST", "/knowledge-bases", json={"name": name, "embedding_id": connection}
    )["id"]
    path = f"/knowledge-bases/{base}/documents"
    for document in documents:
        request(client, "POST", f"{path}/text", json=document)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        page = request(client, "GET", path, params={"limit": 200})
        assert all(item["status"] != "failed" for item in page["items"])
        if page["total"] == len(documents) and all(
            item["status"] == "ready" for item in page["items"]
        ):
            break
        time.sleep(0.5)
    else:
        pytest.fail(f"No se completó la carga del conjunto {name}.")
    rows = []
    for case in cases:
        body = {
            "query": case["query"],
            "knowledge_base_ids": [base],
            "retrieval": {"mode": "hybrid", "top_k": 10},
        }
        started = time.monotonic()
        response = request(client, "POST", "/search", json=body)
        assert not response["warnings"]
        results = response["results"]
        milliseconds = round((time.monotonic() - started) * 1000, 3)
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
                "evidence": response["evidence"],
                "milliseconds": milliseconds,
                **score(relevant, ranked, 10),
                **passage_score(case["passages"], results, 10),
            }
        )
    summaries = {}
    for split in ("ajuste", "prueba"):
        selection = [row for row in rows if row["split"] == split]
        summaries[split] = {
            "cases": len(selection),
            "answerable": sum(row["answerable"] for row in selection),
            **summarize(selection),
        }
    return {
        "documents": len(documents),
        "summaries": summaries,
        "results": rows,
        "calibration": calibration(rows),
    }


@pytest.mark.image
@pytest.mark.skipif(not IMAGE, reason="Falta KRONRAG_TEST_IMAGE")
def test_acceptance_baseline(stack, tmp_path):
    """Mide, no ajusta: publica ambos cortes aunque no alcancen el umbral R6."""
    compose = stack("aceptacion-local")
    compose.up()
    with httpx.Client(base_url=address(compose), timeout=60) as client:
        client.headers["Authorization"] = f"Bearer {key(compose, client)}"
        model = {
            "name": "Incluido",
            "kind": "embedding",
            "base_url": "builtin",
            "model": "multilingual-e5-small",
            "boundary": "local",
        }
        connection = request(client, "POST", "/connections", json=model)["id"]
        tested = request(client, "POST", f"/connections/{connection}/test")
        assert tested["dimensions"] == 384
        results = {name: measure(client, name, connection) for name in SETS}
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "image_id": json.loads(run("docker", "image", "inspect", IMAGE))[0]["Id"],
        "architecture": platform.machine(),
        "model": model["model"],
        "mode": "hybrid",
        "k": 10,
        "sets": results,
    }
    output = Path(os.environ.get("KRONRAG_ACCEPTANCE_REPORT", tmp_path / "baseline.json"))
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")
    print("BASELINE_ACEPTACION", json.dumps({name: r["summaries"] for name, r in results.items()}))
    print(
        "CALIBRACION_EVIDENCIA",
        json.dumps(
            {
                name: {key: value for key, value in result["calibration"].items() if key != "curve"}
                for name, result in results.items()
            }
        ),
    )
