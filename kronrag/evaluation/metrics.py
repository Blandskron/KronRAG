"""Métricas de recuperación con relevancia binaria. Puras."""

import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

NAMES = ("recall", "precision", "mrr", "ndcg")


def recall_at(relevant: set[str], ranked: list[str], k: int) -> float:
    return len(relevant & set(ranked[:k])) / len(relevant)


def precision_at(relevant: set[str], ranked: list[str], k: int) -> float:
    return len(relevant & set(ranked[:k])) / k


def reciprocal_rank(relevant: set[str], ranked: list[str], k: int) -> float:
    for rank, item in enumerate(ranked[:k], 1):
        if item in relevant:
            return 1 / rank
    return 0.0


def ndcg_at(relevant: set[str], ranked: list[str], k: int) -> float:
    gain = sum(1 / math.log2(n + 1) for n, item in enumerate(ranked[:k], 1) if item in relevant)
    ideal = sum(1 / math.log2(n + 1) for n in range(1, min(len(relevant), k) + 1))
    return gain / ideal


def by_document(found: Iterable[tuple[str, str | None]], relevant: set[str]) -> list[str]:
    """Documentos por orden y sin repetir: varios fragmentos del mismo cuentan una vez.

    Cada uno es ``(id, external_id)``; se nombra como lo nombre el conjunto.
    """
    names = (own if own in relevant or external is None else external for own, external in found)
    return list(dict.fromkeys(names))


def score(relevant: set[str], ranked: list[str], k: int) -> dict[str, float]:
    return {
        "recall": recall_at(relevant, ranked, k),
        "precision": precision_at(relevant, ranked, k),
        "mrr": reciprocal_rank(relevant, ranked, k),
        "ndcg": ndcg_at(relevant, ranked, k),
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, float]:
    """Medias de cada métrica, y mediana y p95 de la latencia."""
    summary: dict[str, float] = {
        name: round(statistics.fmean(result[name] for result in results), 4) for name in NAMES
    }
    times = sorted(result["milliseconds"] for result in results)
    summary["p50_milliseconds"] = times[(len(times) - 1) // 2]
    summary["p95_milliseconds"] = times[math.ceil(len(times) * 0.95) - 1]
    return summary


@dataclass(frozen=True, slots=True)
class Difference:
    baseline: float
    candidate: float
    change: float
    # Intervalo del 95 % de la diferencia media por pregunta.
    low: float
    high: float


def difference(baseline: list[float], candidate: list[float]) -> Difference:
    """Compara pregunta a pregunta: es más sensible que comparar dos medias."""
    changes = [after - before for before, after in zip(baseline, candidate, strict=True)]
    mean = statistics.fmean(changes)
    # Aproximación normal: vale con unas decenas de preguntas, no con cinco.
    error = statistics.stdev(changes) / math.sqrt(len(changes)) if len(changes) > 1 else 0.0
    return Difference(
        baseline=round(statistics.fmean(baseline), 4),
        candidate=round(statistics.fmean(candidate), 4),
        change=round(mean, 4),
        low=round(mean - 1.96 * error, 4),
        high=round(mean + 1.96 * error, 4),
    )
