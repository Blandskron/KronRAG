"""Ejecuta un conjunto contra una base y compara dos ejecuciones pregunta a pregunta."""

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from kronrag import generation
from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.catalog import connections
from kronrag.core.db import transaction
from kronrag.core.errors import Conflict, Invalid, NotFound, ProviderError
from kronrag.core.models import (
    Connection,
    Document,
    EvaluationRun,
    EvaluationSetVersion,
    Job,
    KnowledgeBase,
    KnowledgeIndex,
    now,
)
from kronrag.evaluation import metrics, sets
from kronrag.evaluation.judge import Judge, controls, scores
from kronrag.ingestion import bases, jobs
from kronrag.ingestion.jobs import Claimed
from kronrag.ingestion.pipeline import Changed
from kronrag.retrieval import context, service
from kronrag.retrieval.config import RetrievalConfig
from kronrag.retrieval.context import Source
from kronrag.retrieval.service import Outcome

# Cada cuántas preguntas se anota el avance.
_STEP = 20
# Con respuestas, cada pregunta son dos llamadas a un modelo.
_ANSWER_STEP = 5
# Preguntas con las que se comprueba al juez.
_CONTROLS = 10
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


def _snapshot(session: Session, base: KnowledgeBase, index: KnowledgeIndex) -> dict[str, Any]:
    """Con qué se midió. El índice puede haberse borrado cuando se compare."""
    reranker = session.get(Connection, base.rerank_id) if base.rerank_id else None
    return {
        "id": str(index.id),
        "number": index.number,
        "language": index.language,
        "chunking": index.chunking,
        "model": index.model,
        "dimensions": index.dimensions,
        "approximate": index.approximate,
        "reranker": reranker.model if reranker else None,
    }


def _measured(
    base: KnowledgeBase, index: KnowledgeIndex, values: dict[str, Any], k: int
) -> RetrievalConfig:
    """Lo que de verdad se va a medir con esa configuración."""
    config = RetrievalConfig.model_validate(values)
    if index.embedding_id is None and config.mode == "hybrid":
        config.mode = "lexical"
    if base.rerank_id is None:
        config.rerank = 0
    # Se cuenta por documento, y varios fragmentos pueden ser del mismo.
    config.top_k = min(k * 3, 50)
    return config


def _answers(
    session: Session, actor: Actor, base: KnowledgeBase, judge_id: uuid.UUID
) -> dict[str, Any]:
    """Con qué se responderá y con qué se juzgará. El juez también tiene sesgo: se anota."""
    if base.chat_id is None:
        raise Conflict("La base no tiene modelo de respuestas.", code="no_chat_model")
    judge = connections.get(session, actor, judge_id, "chat")
    model = session.get_one(Connection, base.chat_id)
    return {
        "model": model.model,
        "instructions": base.instructions,
        "judge_id": str(judge.id),
        "judge": judge.model,
        # Un modelo tiende a dar por buena su propia forma de responder.
        "same_model": judge.model == model.model,
        "top_k": RetrievalConfig.model_validate(base.retrieval).top_k,
    }


def start(
    session: Session,
    actor: Actor,
    set_id: uuid.UUID,
    *,
    number: int | None,
    label: str,
    k: int,
    overrides: dict[str, Any],
    judge_id: uuid.UUID | None = None,
) -> EvaluationRun:
    found = sets.get(session, actor, set_id)
    version = sets.version(session, found, number)
    base = bases.get(session, actor, found.knowledge_base_id)
    index = bases.active_index(session, base.id)
    config = _measured(base, index, {**base.retrieval, **overrides}, k)
    if index.embedding_id is None and config.mode == "semantic":
        raise Conflict("La base no tiene modelo de embeddings.", code="no_embeddings")
    if base.rerank_id is None and overrides.get("rerank"):
        raise Conflict("La base no tiene modelo para reordenar.", code="no_rerank_model")
    published = config == _measured(base, index, base.retrieval, k)
    answers = _answers(session, actor, base, judge_id) if judge_id else None
    if answers:
        # El modelo recibe los mismos pasajes que en una consulta normal.
        config.top_k = max(config.top_k, answers["top_k"])
    run = EvaluationRun(
        organization_id=actor.organization_id,
        knowledge_base_id=base.id,
        set_id=found.id,
        version_id=version.id,
        label=label,
        k=k,
        retrieval=config.model_dump(),
        retrieval_version=base.retrieval_version if published else None,
        index=_snapshot(session, base, index),
        answers=answers,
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


@dataclass(slots=True)
class _Progress:
    """Lo medido hasta ahora. Se guarda cada pocas preguntas para no pagarlas dos veces."""

    results: list[dict[str, Any]]
    usage: dict[str, int]

    def spend(self, usage: dict[str, int]) -> None:
        for name, value in usage.items():
            self.usage[name] = self.usage.get(name, 0) + value


def _advance(
    claimed: Claimed, run_id: uuid.UUID, index: dict[str, Any], progress: _Progress
) -> bool:
    with transaction() as session:
        jobs.hold(session, claimed)
        run = session.get(EvaluationRun, run_id)
        if run is None:
            jobs.succeed(session, claimed)
            return False
        run.status, run.done, run.index = "running", len(progress.results), index
        run.results, run.usage = list(progress.results), dict(progress.usage)
        return True


def _answer(
    using: generation.Writer,
    judge: Judge,
    case: sets.Case,
    outcome: Outcome,
    top_k: int,
    progress: _Progress,
) -> dict[str, Any]:
    kept = replace(outcome, passages=outcome.passages[:top_k], usage={})
    events = generation.write(
        using, case["query"], kept, max_context_tokens=3000, max_output_tokens=1000
    )
    result: generation.Result = next(event.data for event in events if event.kind == "done")
    progress.spend(result.usage)
    facts, answerable = case.get("facts", []), case.get("answerable", True)
    silent = result.status == "no_evidence"
    row: dict[str, Any] = {
        **dict.fromkeys(metrics.JUDGED),
        "abstention": float(silent is not answerable),
        "status": result.status,
        "answer": result.text,
        "answer_milliseconds": result.milliseconds,
        "sentences": [],
        "judged": True,
    }
    if silent:
        # Callar no es infiel, pero deja sin decir lo que se esperaba.
        row["coverage"] = 0.0 if facts and answerable else None
        return row
    verdict = judge.verdict(case["query"], result.text, result.sources, facts)
    if verdict is None:
        return {**row, "judged": False}
    return {
        **row,
        **scores(verdict, len(facts)),
        "sentences": [asdict(sentence) for sentence in verdict.sentences],
    }


def _samples(
    actor: Actor, query: Callable[[sets.Case], service.Query], cases: list[sets.Case], top_k: int
) -> list[tuple[str, list[Source]]]:
    samples = []
    for case in cases[:_CONTROLS]:
        passages = service.search(actor, query(case)).passages[:top_k]
        sources, _ = context.build(passages, max_tokens=3000)
        samples.append((case["query"], sources))
    return samples


def execute(claimed: Claimed) -> None:
    run_id = uuid.UUID(claimed.payload["run_id"])
    actor = Actor(claimed.organization_id, "evaluation", frozenset({"search"}))
    with transaction() as session:
        run = session.get(EvaluationRun, run_id)
        if run is None:
            jobs.succeed(session, claimed)
            return
        cases = session.get_one(EvaluationSetVersion, run.version_id).cases
        base_id, k, retrieval, answers = run.knowledge_base_id, run.k, run.retrieval, run.answers
        base = session.get_one(KnowledgeBase, base_id)
        index = _snapshot(session, base, bases.active_index(session, base_id))
        unknown = _unknown(session, base_id, cases)
        # Tras un fallo se sigue donde quedó, si el índice es el mismo.
        same = run.index["id"] == index["id"]
        progress = _Progress(list(run.results), dict(run.usage)) if same else _Progress([], {})
        judge = None
        if answers:
            connection = connections.get(session, actor, uuid.UUID(answers["judge_id"]), "chat")
            judge = Judge(connections.target(connection))
    if not _advance(claimed, run_id, index, progress):
        return

    def query(case: sets.Case) -> service.Query:
        return service.Query(
            text=case["query"],
            knowledge_base_ids=[base_id],
            principals=case["principals"],
            filters=case["filters"],
            overrides=retrieval,
            simulated=True,
        )

    using = None
    if answers and judge:
        using = generation.writer(actor, query(cases[0]))
        if (using.target.model, judge.model) != (answers["model"], answers["judge"]):
            raise Conflict("El modelo de respuestas o el juez cambió durante la medición.")
        using = replace(using, instructions=answers["instructions"])
    step = _ANSWER_STEP if judge else _STEP
    for number, case in enumerate(cases[len(progress.results) :], len(progress.results) + 1):
        outcome = service.search(actor, query(case))
        if outcome.warnings:
            # Medir media configuración daría un número que no es de ninguna.
            raise ProviderError(outcome.warnings[0], retryable=True)
        progress.spend(outcome.usage)
        pairs = [(str(p.document_id), p.external_id) for p in outcome.passages]
        relevant = set(case["relevant"])
        ranked = metrics.by_document(pairs, relevant)
        row = {
            **metrics.score(relevant, ranked, k),
            "found": ranked[:k],
            "milliseconds": outcome.milliseconds,
        }
        if case.get("passages"):
            row |= metrics.passage_score(
                case["passages"],
                [
                    {
                        "document_id": str(p.document_id),
                        "external_id": p.external_id,
                        "char_start": p.char_start,
                        "char_end": p.char_end,
                        "text": p.text,
                    }
                    for p in outcome.passages[:k]
                ],
                k,
            )
        if judge and using and answers:
            row |= _answer(using, judge, case, outcome, answers["top_k"], progress)
            progress.spend(judge.usage)
            judge.usage = {}
        progress.results.append(row)
        if number % step == 0 and not _advance(claimed, run_id, index, progress):
            return
    if judge and answers:
        if not any(row["judged"] for row in progress.results):
            raise ProviderError("El juez no devolvió ningún veredicto con la forma pedida.")
        checked = controls(judge, _samples(actor, query, cases, answers["top_k"]))
        progress.spend(judge.usage)
        unjudged = sum(1 for row in progress.results if not row["judged"])
        answers = {**answers, "controls": checked, "unjudged": unjudged}
    with transaction() as session:
        locked = session.get(KnowledgeBase, base_id, with_for_update=True)
        if locked is not None and str(bases.active_index(session, base_id).id) != index["id"]:
            # Unas preguntas verían un índice y otras, el siguiente.
            raise Changed
        jobs.succeed(session, claimed)
        finished = session.get(EvaluationRun, run_id)
        if finished is None:
            return
        finished.status, finished.finished_at, finished.done = "succeeded", now(), len(cases)
        finished.index, finished.unknown, finished.usage = index, unknown, progress.usage
        finished.answers = answers
        finished.results = progress.results
        finished.metrics = metrics.summarize(progress.results)


def failed(session: Session, claimed: Claimed | Job, _code: str, detail: str) -> None:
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
    warnings: list[str]


def compare(
    session: Session, actor: Actor, candidate_id: uuid.UUID, baseline_id: uuid.UUID
) -> Comparison:
    baseline, candidate = get(session, actor, baseline_id), get(session, actor, candidate_id)
    if baseline.status != "succeeded" or candidate.status != "succeeded":
        raise Conflict("Las dos ejecuciones tienen que haber terminado.", code="run_not_finished")
    if (baseline.version_id, baseline.k) != (candidate.version_id, candidate.k):
        raise Invalid("Solo se comparan ejecuciones de la misma versión del conjunto y la misma k.")
    pairs = list(zip(baseline.results, candidate.results, strict=True))
    names, warnings = [*metrics.NAMES, *metrics.PASSAGE], []
    if baseline.answers and candidate.answers:
        names.append("abstention")
        if baseline.answers["judge"] == candidate.answers["judge"]:
            names[-1:-1] = metrics.JUDGED
        else:
            warnings.append("Las juzgaron modelos distintos: sus notas no se comparan.")
    compared = {
        name: metrics.difference(
            [before.get(name) for before, _ in pairs], [after.get(name) for _, after in pairs]
        )
        for name in names
    }
    # Una pregunta sin respuesta en la base no tiene nDCG.
    changes = [
        0 if before["ndcg"] is None else round(after["ndcg"] - before["ndcg"], 9)
        for before, after in pairs
    ]
    return Comparison(
        baseline=baseline,
        candidate=candidate,
        metrics={name: found for name, found in compared.items() if found},
        improved=[number for number, change in enumerate(changes) if change > 0],
        worsened=[number for number, change in enumerate(changes) if change < 0],
        enough=len(pairs) >= ENOUGH,
        warnings=warnings,
    )
