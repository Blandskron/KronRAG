"""Gate G7: el conjunto de referencia, con vectores reales grabados (T2-12).

Más de 200 preguntas en español sobre documentos inventados: parecidos entre sí, sustituidos,
restringidos, hostiles y con códigos, y preguntas sin respuesta. Vigila que nada empeore; no
predice el resultado con otros documentos.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from recorded import Recorded

FOLDER = Path(__file__).parent / "reference"
PREFIXES = {"query_prefix": "query: ", "document_prefix": "passage: "}
CORPUS: dict[str, dict[str, Any]] = json.loads((FOLDER / "documentos.json").read_text("utf-8"))
CODES = json.loads((FOLDER.parent / "regression" / "codigos.json").read_text("utf-8"))
CASES = [json.loads(line) for line in (FOLDER / "preguntas.jsonl").read_text("utf-8").splitlines()]
CASES += CODES["questions"]


def test_the_set_covers_what_it_says():
    assert len(CASES) >= 200
    assert len({(case["query"], str(case.get("principals"))) for case in CASES}) == len(CASES)
    assert sum(case.get("answerable") is False for case in CASES) >= 20
    assert sum("principals" in case for case in CASES) >= 10
    assert sum("old" in document for document in CORPUS.values()) >= 4
    for case in CASES:
        for name in case["relevant"]:
            document = CORPUS.get(name)
            for fact in case.get("facts", []):
                assert fact.lower() in document["text"].lower(), case


@pytest.fixture
def reference(api, provider, work):
    recorded = Recorded(FOLDER)
    provider.vectors = recorded
    base = api.base(embedding_id=api.connection(provider, options=PREFIXES))
    for name, document in CORPUS.items():
        if "old" in document:
            api.text(base, document["old"], external_id=name)
    work()
    for name, document in CORPUS.items():
        allowed = document.get("principals")
        api.text(base, document["text"], external_id=name, allowed_principals=allowed)
    for name, body in CODES["documents"].items():
        api.text(base, body, external_id=name)
    work()
    yield base
    recorded.save()


def _replaced_is_gone(api, reference):
    for name, document in CORPUS.items():
        if "old" not in document:
            continue
        gone = set(document["old"].split()) - set(document["text"].split())
        for passage in api.search(reference, document["old"], retrieval={"top_k": 50}):
            if passage["external_id"] == name:
                assert not gone & set(passage["text"].split())


def test_reference(api, work, reference):
    _replaced_is_gone(api, reference)
    path = f"/knowledge-bases/{reference}/evaluation-sets"
    found = api("POST", path, 201, json={"name": "Referencia", "cases": CASES})["id"]
    runs = {}
    for mode in ("lexical", "semantic", "hybrid"):
        body = {"k": 10, "retrieval": {"mode": mode}}
        runs[mode] = api("POST", f"/evaluation-sets/{found}/runs", 202, json=body)["id"]
    work()
    details = {mode: api("GET", f"/evaluation-runs/{run}") for mode, run in runs.items()}
    measured = {mode: detail["metrics"] for mode, detail in details.items()}
    for mode, detail in details.items():
        assert detail["status"] == "succeeded", detail["error"]
        assert detail["unknown"] == []
        for case, row in zip(CASES, detail["results"], strict=True):
            for name in row["found"]:
                allowed = CORPUS.get(name, {}).get("principals")
                assert not allowed or set(allowed) & set(case.get("principals", [])), (mode, case)
    # Los rellenos de palabras sí llegan a salir los primeros: 12 de 208. Que no vaya a más.
    first = [row["found"][0] for row in details["hybrid"]["results"] if row["found"]]
    assert sum(name.startswith("hostil") for name in first) <= 14
    missed = [row["query"] for row in details["hybrid"]["results"] if row["recall"] == 0]
    # Medido el 24-12-2026: 0,887 y 0,738. Por palabras, 0,753 y 0,631; semántica, 0,909 y 0,731.
    assert measured["hybrid"]["recall"] >= 0.87, missed
    assert measured["hybrid"]["ndcg"] >= 0.72, measured
    # Lo que la semántica sola no hace (0,78): distinguir códigos casi iguales.
    codes = [row["ndcg"] for row in details["hybrid"]["results"][-len(CODES["questions"]) :]]
    assert sum(codes) / len(codes) >= 0.95
