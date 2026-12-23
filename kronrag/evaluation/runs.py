"""Ejecuta un conjunto contra una base y compara dos ejecuciones pregunta a pregunta."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core.db import transaction
from kronrag.core.errors import Conflict, Invalid, NotFound, ProviderError
from kronrag.core.models import (
    Document,
    EvaluationRun,
    EvaluationSetVersion,
    KnowledgeBase,
    KnowledgeIndex,
    now,
)
from kronrag.evaluation import metrics, sets
from kronrag.ingestion import bases, jobs
from kronrag.ingestion.jobs import Claimed
from kronrag.ingestion.pipeline import Changed
from kronrag.retrieval import service
from kronrag.retrieval.config import RetrievalConfig

# Cada cuántas preguntas se anota el avance.
_STEP = 20
# Con menos, una diferencia puede ser casualidad aunque el intervalo no toque el cero.
ENOUGH = 30


def get(session: Session, actor: Actor, run_id: uuid.UUID) -> EvaluationRun:
    run = session.scalar(
        select(EvaluationRun).where(
            EvaluationRun.id == run_id, EvaluationRun.organization_id == actor.organization_id
        )
    )
    if run is None or not actor.sees(run.knowledge_base_id):
        raise NotFound("No existe esa ejecución.")
    return run


def _snapshot(index: KnowledgeIndex) -> dict[str, Any]:
    """Con qué se midió. El índice puede haberse borrado cuando se compare."""
    return {
        "id": str(index.id),
        "number": index.number,
        "language": index.language,
        "chunking": index.chunking,
        "model": index.model,
        "dimensions": index.dimensions,
        "approximate": index.approximate,
    }


def _measured(index: KnowledgeIndex, values: dict[str, Any], k: int) -> RetrievalConfig:
    """Lo que de verdad se va a medir con esa configuración."""
    config = RetrievalConfig.model_validate(values)
    if index.embedding_id is None and config.mode == "hybrid":
        config.mode = "lexical"
    # Se cuenta por documento, y varios fragmentos pueden ser del mismo.
    config.top_k = min(k * 3, 50)
    return config


def start(
    session: Session,
    actor: Actor,
    set_id: uuid.UUID,
    *,
    number: int | None,
    label: str,
    k: int,
    overrides: dict[str, Any],
) -> EvaluationRun:
    found = sets.get(session, actor, set_id)
    version = sets.version(session, found, number)
    base = bases.get(session, actor, found.knowledge_base_id)
    index = bases.active_index(session, base.id)
    config = _measured(index, {**base.retrieval, **overrides}, k)
    if index.embedding_id is None and config.mode == "semantic":
        raise Conflict("La base no tiene modelo de embeddings.", code="no_embeddings")
    published = config == _measured(index, base.retrieval, k)
    run = EvaluationRun(
        organization_id=actor.organization_id,
        knowledge_base_id=base.id,
        set_id=found.id,
        version_id=version.id,
        label=label,
        k=k,
        retrieval=config.model_dump(),
        retrieval_version=base.retrieval_version if published else None,
        index=_snapshot(index),
        total=version.size,
    )
    session.add(run)
    session.flush()
    jobs.enqueue(session, actor.organization_id, "evaluate", {"run_id": str(run.id)}, base.id)
    audit.record(session, actor, "evaluation_run.start", run.id, cases=version.size)
    return run


def remove(session: Session, actor: Actor, run_id: uuid.UUID) -> None:
    """Si está en marcha, el worker lo nota y se detiene."""
    run = get(session, actor, run_id)
    audit.record(session, actor, "evaluation_run.delete", run.id)
    session.delete(run)


def _unknown(session: Session, base_id: uuid.UUID, cases: list[sets.Case]) -> list[str]:
    """Documentos esperados que no están en la base: suele ser un identificador mal escrito."""
    wanted = {name for case in cases for name in case["relevant"]}
    rows = session.execute(
        select(Document.id, Document.external_id).where(Document.knowledge_base_id == base_id)
    )
    known = {str(value) for row in rows for value in row if value is not None}
    return sorted(wanted - known)


def _advance(claimed: Claimed, run_id: uuid.UUID, done: int) -> bool:
    with transaction() as session:
        jobs.hold(session, claimed)
        run = session.get(EvaluationRun, run_id)
        if run is None:
            jobs.succeed(session, claimed)
            return False
        run.status, run.done = "running", done
        return True


def execute(claimed: Claimed) -> None:
    run_id = uuid.UUID(claimed.payload["run_id"])
    if not _advance(claimed, run_id, 0):
        return
    with transaction() as session:
        run = session.get_one(EvaluationRun, run_id)
        cases = session.get_one(EvaluationSetVersion, run.version_id).cases
        base_id, k, retrieval = run.knowledge_base_id, run.k, run.retrieval
        index = _snapshot(bases.active_index(session, base_id))
        unknown = _unknown(session, base_id, cases)
    actor = Actor(claimed.organization_id, "evaluation", frozenset({"search"}))
    results, usage = [], dict[str, int]()
    for number, case in enumerate(cases, 1):
        query = service.Query(
            text=case["query"],
            knowledge_base_ids=[base_id],
            principals=case["principals"],
            filters=case["filters"],
            overrides=retrieval,
        )
        outcome = service.search(actor, query)
        if outcome.warnings:
            # Medir media configuración daría un número que no es de ninguna.
            raise ProviderError(outcome.warnings[0], retryable=True)
        for name, value in outcome.usage.items():
            usage[name] = usage.get(name, 0) + value
        pairs = [(str(p.document_id), p.external_id) for p in outcome.passages]
        relevant = set(case["relevant"])
        ranked = metrics.by_document(pairs, relevant)
        scores = metrics.score(relevant, ranked, k)
        results.append(
            {**scores, "found": ranked[:k], "milliseconds": outcome.milliseconds},
        )
        if number % _STEP == 0 and not _advance(claimed, run_id, number):
            return
    with transaction() as session:
        base = session.get(KnowledgeBase, base_id, with_for_update=True)
        if base is not None and str(bases.active_index(session, base_id).id) != index["id"]:
            # Unas preguntas verían un índice y otras, el siguiente.
            raise Changed
        jobs.succeed(session, claimed)
        finished = session.get(EvaluationRun, run_id)
        if finished is None:
            return
        finished.status, finished.finished_at, finished.done = "succeeded", now(), len(cases)
        finished.index, finished.unknown, finished.usage = index, unknown, usage
        finished.results, finished.metrics = results, metrics.summarize(results)


def failed(session: Session, claimed: Claimed, _code: str, detail: str) -> None:
    run = session.get(EvaluationRun, uuid.UUID(claimed.payload["run_id"]))
    if run is not None:
        run.status, run.error, run.finished_at = "failed", detail, now()


@dataclass(slots=True)
class Comparison:
    baseline: EvaluationRun
    candidate: EvaluationRun
    metrics: dict[str, metrics.Difference]
    # Posición en el conjunto de las preguntas que cambian de nDCG.
    improved: list[int]
    worsened: list[int]
    enough: bool


def compare(
    session: Session, actor: Actor, candidate_id: uuid.UUID, baseline_id: uuid.UUID
) -> Comparison:
    baseline, candidate = get(session, actor, baseline_id), get(session, actor, candidate_id)
    if baseline.status != "succeeded" or candidate.status != "succeeded":
        raise Conflict("Las dos ejecuciones tienen que haber terminado.", code="run_not_finished")
    if (baseline.version_id, baseline.k) != (candidate.version_id, candidate.k):
        raise Invalid("Solo se comparan ejecuciones de la misma versión del conjunto y la misma k.")
    pairs = list(zip(baseline.results, candidate.results, strict=True))
    changes = [round(after["ndcg"] - before["ndcg"], 9) for before, after in pairs]
    return Comparison(
        baseline=baseline,
        candidate=candidate,
        metrics={
            name: metrics.difference(
                [before[name] for before, _ in pairs], [after[name] for _, after in pairs]
            )
            for name in metrics.NAMES
        },
        improved=[number for number, change in enumerate(changes) if change > 0],
        worsened=[number for number, change in enumerate(changes) if change < 0],
        enough=len(pairs) >= ENOUGH,
    )
