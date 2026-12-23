"""Mide la recuperación de una instancia por su API, como la vería una aplicación.

El conjunto es JSON por líneas: ``{"query": "…", "relevant": ["id-externo", …]}``, con el
``external_id`` o el identificador de los documentos que contienen la respuesta.
"""

import json
import os
import statistics
from pathlib import Path
from typing import Any

import httpx

from kronrag.evaluation import metrics


def load(path: Path) -> list[dict[str, Any]]:
    cases = []
    for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = json.loads(line)
            valid = isinstance(case["query"], str) and bool(case["relevant"])
        except (ValueError, KeyError, TypeError) as error:
            raise SystemExit(f"Línea {number}: no es un caso válido.") from error
        if not valid:
            raise SystemExit(f"Línea {number}: faltan «query» o «relevant».")
        cases.append(case)
    if not cases:
        raise SystemExit("El conjunto está vacío.")
    return cases


def _ranked(results: list[dict[str, Any]], relevant: set[str]) -> list[str]:
    """Documentos por orden, sin repetir: varios fragmentos del mismo cuentan una vez."""
    names = (
        result["document_id"] if result["document_id"] in relevant else result["external_id"]
        for result in results
    )
    return list(dict.fromkeys(name or "" for name in names))


def _client(base_url: str, key: str) -> httpx.Client:
    headers = {"Authorization": f"Bearer {key}"}
    return httpx.Client(base_url=base_url, headers=headers, timeout=60)


def run(
    *, dataset: Path, base_url: str, knowledge_base: str, modes: list[str], k: int
) -> dict[str, Any]:
    key = os.environ.get("KRONRAG_API_KEY")
    if not key:
        raise SystemExit("Pon una clave con alcance «search» en KRONRAG_API_KEY.")
    cases = load(dataset)
    report: dict[str, Any] = {"cases": len(cases), "k": k, "modes": {}}
    with _client(base_url, key) as http:
        for mode in modes:
            scores: dict[str, list[float]] = {
                name: [] for name in ("recall", "precision", "mrr", "ndcg", "milliseconds")
            }
            missed = []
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
                ranked = _ranked(found["results"], relevant)
                scores["recall"].append(metrics.recall_at(relevant, ranked, k))
                scores["precision"].append(metrics.precision_at(relevant, ranked, k))
                scores["mrr"].append(metrics.reciprocal_rank(relevant, ranked, k))
                scores["ndcg"].append(metrics.ndcg_at(relevant, ranked, k))
                scores["milliseconds"].append(found["milliseconds"])
                if scores["recall"][-1] < 1:
                    missed.append(case["query"])
            summary: dict[str, Any] = {
                name: round(statistics.fmean(values), 4)
                for name, values in scores.items()
                if name != "milliseconds"
            }
            ordered = sorted(scores["milliseconds"])
            summary["p50_milliseconds"] = ordered[len(ordered) // 2]
            summary["p95_milliseconds"] = ordered[min(int(len(ordered) * 0.95), len(ordered) - 1)]
            summary["missed"] = missed[:20]
            report["modes"][mode] = summary
    return report
