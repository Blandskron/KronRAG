"""Mide la recuperación de una instancia por su API, como la vería una aplicación.

El conjunto es JSON por líneas: ``{"query": "…", "relevant": ["id-externo", …]}``, con el
``external_id`` o el identificador de los documentos que contienen la respuesta.
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import httpx
from pydantic import TypeAdapter

from kronrag.evaluation import metrics
from kronrag.evaluation.labels import Labels, validate_labels


def load(path: Path) -> list[dict[str, Any]]:
    cases = []
    for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
            if case.get("answerable") is False:
                # Sirve para medir respuestas; aquí no hay nada que encontrar.
                continue
            valid = isinstance(case["query"], str) and bool(case["relevant"])
            if "passages" in case:
                labels = TypeAdapter(Labels).validate_python(case["passages"])
                validate_labels(labels, case["relevant"])
        except (ValueError, KeyError, TypeError) as error:
            raise SystemExit(f"Línea {number}: no es un caso válido.") from error
        if not valid:
            raise SystemExit(f"Línea {number}: faltan «query» o «relevant».")
        cases.append(case)
    if not cases:
        raise SystemExit("El conjunto está vacío.")
    return cases


def _client(base_url: str, key: str) -> httpx.Client:
    headers = {"Authorization": f"Bearer {key}"}
    return httpx.Client(base_url=base_url, headers=headers, timeout=60)


def _digest(cases: list[dict[str, Any]]) -> str:
    """Identifica las preguntas: dos informes de conjuntos distintos no se comparan."""
    text = json.dumps(cases, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def run(
    *, dataset: Path, base_url: str, knowledge_base: str, modes: list[str], k: int
) -> dict[str, Any]:
    key = os.environ.get("KRONRAG_API_KEY")
    if not key:
        raise SystemExit("Pon una clave con alcance «search» en KRONRAG_API_KEY.")
    cases = load(dataset)
    report: dict[str, Any] = {"cases": len(cases), "digest": _digest(cases), "k": k, "modes": {}}
    with _client(base_url, key) as http:
        for mode in modes:
            results, missed = [], []
            for case in cases:
                body = {
                    "query": case["query"],
                    "knowledge_base_ids": [knowledge_base],
                    "filters": case.get("filters", {}),
                    "principals": case.get("principals", []),
                    # Varios fragmentos pueden ser del mismo documento.
                    "retrieval": {"mode": mode, "top_k": min(k * 3, 50)},
                }
                response = http.post("/api/v1/search", json=body)
                if response.status_code != 200:
                    raise SystemExit(f"HTTP {response.status_code}: {response.text[:300]}")
                found = response.json()
                if found["warnings"]:
                    raise SystemExit(f"Medición no válida: {found['warnings'][0]}")
                relevant = set(case["relevant"])
                pairs = [(item["document_id"], item["external_id"]) for item in found["results"]]
                scores = metrics.score(relevant, metrics.by_document(pairs, relevant), k)
                if case.get("passages"):
                    scores |= metrics.passage_score(case["passages"], found["results"], k)
                results.append({**scores, "milliseconds": found["milliseconds"]})
                if scores["recall"] != 1:
                    missed.append(case["query"])
            report["modes"][mode] = {**metrics.summarize(results), "missed": missed[:20]}
    return report


def regressions(
    report: dict[str, Any],
    *,
    minimum: dict[str, float],
    baseline: dict[str, Any] | None,
    max_drop: float,
) -> list[str]:
    """Qué métricas no llegan al mínimo o bajan más de lo permitido."""
    problems = []
    if baseline is not None:
        if any(baseline.get(name) != report[name] for name in ("digest", "k")):
            raise SystemExit("El informe de referencia es de otras preguntas o de otra k.")
        if absent := report["modes"].keys() - baseline["modes"].keys():
            raise SystemExit(f"La referencia no mide: {', '.join(sorted(absent))}.")
    for mode, measured in report["modes"].items():
        for name, least in minimum.items():
            if name not in measured:
                problems.append(f"{mode}: falta medir {name}")
            elif measured[name] < least:
                problems.append(f"{mode}: {name} {measured[name]:.3f}, por debajo de {least}")
        if baseline is not None:
            for name in ("recall", "ndcg", *metrics.PASSAGE):
                if name not in baseline["modes"][mode]:
                    continue
                if name not in measured:
                    problems.append(f"{mode}: falta medir {name} que estaba en la referencia")
                    continue
                before = baseline["modes"][mode][name]
                if before - measured[name] > max_drop + 1e-9:
                    problems.append(f"{mode}: {name} baja de {before:.3f} a {measured[name]:.3f}")
    return problems
