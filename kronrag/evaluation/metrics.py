"""Métricas de recuperación, con relevancia binaria, y su resumen. Puras."""

import math
import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

NAMES = ("recall", "precision", "mrr", "ndcg")
PASSAGE = ("passage_recall", "passage_ndcg")
# De la respuesta. Todas menos la última las da el juez.
JUDGED = ("fidelity", "citations", "relevance", "coverage")
ANSWER = (*JUDGED, "abstention")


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


def score(relevant: set[str], ranked: list[str], k: int) -> dict[str, float | None]:
    if not relevant:
        # Pregunta sin respuesta en la base: no hay nada que encontrar.
        return dict.fromkeys(NAMES)
    return {
        "recall": recall_at(relevant, ranked, k),
        "precision": precision_at(relevant, ranked, k),
        "mrr": reciprocal_rank(relevant, ranked, k),
        "ndcg": ndcg_at(relevant, ranked, k),
    }


def passage_score(
    labels: list[dict[str, Any]], found: list[dict[str, Any]], k: int
) -> dict[str, float | None]:
    """Relevancia binaria por pasaje anotado; cada resultado y etiqueta cuentan una vez.

    Una coincidencia contiene todo el intervalo y el mismo texto literal. Un fragmento
    distinto del mismo documento, o una versión con texto distinto, no vale.
    """
    if not labels:
        return dict.fromkeys(PASSAGE)
    matches: list[list[int]] = []
    retrieved = set()
    for hit in found[:k]:
        key = (hit["document_id"], hit["char_start"], hit["char_end"], hit["text"])
        if key in retrieved:
            matches.append([])
            continue
        retrieved.add(key)
        candidates = []
        for i, gold in enumerate(labels):
            if gold["external_id"] not in (hit["document_id"], hit["external_id"]):
                continue
            left, right = (
                gold["char_start"] - hit["char_start"],
                gold["char_end"] - hit["char_start"],
            )
            if (
                0 <= left < right <= len(hit["text"])
                and gold["char_end"] <= hit["char_end"]
                and hit["text"][left:right] == gold["text"]
            ):
                candidates.append(i)
        matches.append(candidates)
    # Emparejamiento incremental: una etiqueta no da puntos dos veces; una coincidencia
    # ambigua anterior puede reasignarse sin perder su rango si llega otra más específica.
    assigned: dict[int, int] = {}

    def add(rank: int, seen: set[int]) -> bool:
        for label in matches[rank]:
            if label in seen:
                continue
            seen.add(label)
            if label not in assigned or add(assigned[label], seen):
                assigned[label] = rank
                return True
        return False

    gain = sum(1 / math.log2(rank + 2) for rank in range(len(matches)) if add(rank, set()))
    ideal = sum(1 / math.log2(rank + 2) for rank in range(min(k, len(labels))))
    return {
        "passage_recall": len(assigned) / len(labels),
        "passage_ndcg": gain / ideal,
    }


def summarize(results: list[dict[str, Any]]) -> dict[str, float]:
    """Medias de cada métrica sobre las preguntas donde aplica, y mediana y p95 de la latencia."""
    summary: dict[str, float] = {}
    for name in (*NAMES, *PASSAGE, *ANSWER):
        if values := [r[name] for r in results if r.get(name) is not None]:
            summary[name] = round(statistics.fmean(values), 4)
    for field, prefix in (("milliseconds", ""), ("answer_milliseconds", "answer_")):
        if times := sorted(r[field] for r in results if r.get(field) is not None):
            summary[f"{prefix}p50_milliseconds"] = times[(len(times) - 1) // 2]
            summary[f"{prefix}p95_milliseconds"] = times[math.ceil(len(times) * 0.95) - 1]
    return summary


@dataclass(frozen=True, slots=True)
class Difference:
    baseline: float
    candidate: float
    change: float
    # Intervalo del 95 % de la diferencia media por pregunta.
    low: float
    high: float
    # En cuántas preguntas aplica a las dos.
    questions: int


def difference(baseline: list[float | None], candidate: list[float | None]) -> Difference | None:
    """Compara pregunta a pregunta: es más sensible que comparar dos medias."""
    pairs = [
        (before, after)
        for before, after in zip(baseline, candidate, strict=True)
        if before is not None and after is not None
    ]
    if not pairs:
        return None
    changes = [after - before for before, after in pairs]
    mean = statistics.fmean(changes)
    # Aproximación normal: vale con unas decenas de preguntas, no con cinco.
    error = statistics.stdev(changes) / math.sqrt(len(changes)) if len(changes) > 1 else 0.0
    return Difference(
        baseline=round(statistics.fmean(before for before, _ in pairs), 4),
        candidate=round(statistics.fmean(after for _, after in pairs), 4),
        change=round(mean, 4),
        low=round(mean - 1.96 * error, 4),
        high=round(mean + 1.96 * error, 4),
        questions=len(pairs),
    )
