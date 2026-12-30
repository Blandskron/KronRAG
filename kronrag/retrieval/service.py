"""Búsqueda. Resuelve permisos, reúne señales, fusiona y carga los fragmentos."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

from opentelemetry.trace import Span
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from kronrag.access import identity
from kronrag.access.actor import Actor
from kronrag.access.identity import Source
from kronrag.catalog import connections
from kronrag.core import metrics, tracing
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import Conflict, Invalid, NotFound, ProviderError, Unauthorized
from kronrag.core.models import Connection, KnowledgeBase, KnowledgeIndex, QueryRecord
from kronrag.providers import Target
from kronrag.providers.embeddings import embeddings
from kronrag.providers.openai_compatible import OpenAICompatible
from kronrag.retrieval import evidence as evidence_policy
from kronrag.retrieval import filters, lexical_packed
from kronrag.retrieval.config import RetrievalConfig
from kronrag.retrieval.fusion import fuse
from kronrag.stores import Hit, IndexRef, Visibility
from kronrag.stores.pgvector import STORE
from kronrag.stores.visibility import condition

MAX_BASES = 5


@dataclass(slots=True)
class Query:
    text: str
    knowledge_base_ids: list[uuid.UUID]
    principals: list[str] = field(default_factory=list)
    filters: dict[str, Any] = field(default_factory=dict)
    document_ids: list[uuid.UUID] = field(default_factory=list)
    external_ids: list[str] = field(default_factory=list)
    # Lo que la petición cambia respecto a la configuración de la base.
    overrides: dict[str, Any] = field(default_factory=dict)
    # Quién comprobó los principales. Nulo: los afirma quien llama.
    identity_id: uuid.UUID | None = None
    # Quien administra mide «como si» fuera otra persona. No lo decide una petición.
    simulated: bool = False


@dataclass(slots=True)
class Passage:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    version_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    source_uri: str | None
    external_id: str | None
    attributes: dict[str, Any]
    text: str
    context: str
    headings: list[str]
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    ordinal: int
    score: float
    signals: dict[str, dict[str, float]]


@dataclass(frozen=True, slots=True)
class Configuration:
    """Con qué configuración publicada se buscó en una base."""

    knowledge_base_id: uuid.UUID
    version: int
    # La petición cambió algo de ella, solo para esta consulta.
    modified: bool


@dataclass(slots=True)
class Outcome:
    passages: list[Passage]
    mode: str
    warnings: list[str]
    milliseconds: int
    configurations: list[Configuration]
    top_k: int
    usage: dict[str, int] = field(default_factory=dict)
    evidence: evidence_policy.Evidence = field(default_factory=evidence_policy.Evidence)


@dataclass(slots=True)
class _Base:
    id: uuid.UUID
    index: IndexRef
    language: str
    config: RetrievalConfig
    used: Configuration
    target: Target | None
    connection_id: uuid.UUID | None
    # Con qué se reordena, si se pidió y la base tiene modelo.
    reranker: Target | None
    reranker_id: uuid.UUID | None


def bases_for(session: Session, actor: Actor, ids: list[uuid.UUID]) -> list[KnowledgeBase]:
    """Las bases pedidas, si el actor las ve todas. En el orden pedido y sin repetir."""
    wanted = list(dict.fromkeys(ids))
    if not 0 < len(wanted) <= MAX_BASES:
        raise Invalid(f"Indica entre 1 y {MAX_BASES} bases de conocimiento.")
    for base_id in wanted:
        actor.require_base(base_id)
    found = {
        base.id: base
        for base in session.scalars(
            select(KnowledgeBase).where(
                KnowledgeBase.organization_id == actor.organization_id,
                KnowledgeBase.id.in_(wanted),
            )
        )
    }
    if len(found) != len(wanted):
        raise NotFound("No existe esa base de conocimiento.")
    return [found[base_id] for base_id in wanted]


def identity_for(session: Session, actor: Actor, ids: list[uuid.UUID]) -> Source | None:
    """El KronIAM que debe decir quién pregunta en esas bases, si alguna lo exige."""
    bases = bases_for(session, actor, ids)
    required = {base.identity_id for base in bases if base.identity_id is not None}
    if len(required) > 1:
        raise Invalid("Esas bases exigen tokens de sitios distintos.", code="identity_mismatch")
    return identity.source(session, actor, required.pop()) if required else None


def _prepare(session: Session, actor: Actor, query: Query) -> list[_Base]:
    prepared = []
    for base in bases_for(session, actor, query.knowledge_base_ids):
        # Aquí y no solo en la API: ningún camino nuevo puede olvidarlo.
        if base.identity_id not in (None, query.identity_id) and not query.simulated:
            raise Unauthorized(
                f"La base «{base.name}» exige el token de la persona.", code="user_token_required"
            )
        index = session.scalar(
            select(KnowledgeIndex).where(
                KnowledgeIndex.knowledge_base_id == base.id, KnowledgeIndex.status == "active"
            )
        )
        if index is None:
            raise Conflict(f"La base «{base.name}» no tiene un índice activo.", code="no_index")
        target = None
        if index.embedding_id is not None:
            connection = session.get_one(Connection, index.embedding_id)
            target = connections.target(connection, index.options)
        reference = IndexRef(index.id, index.dimensions or 0, index.approximate)
        published = RetrievalConfig.model_validate(base.retrieval)
        config = RetrievalConfig.model_validate({**base.retrieval, **query.overrides})
        used = Configuration(base.id, base.retrieval_version, config != published)
        reranker = None
        if config.rerank and base.rerank_id is not None:
            reranker = connections.target(session.get_one(Connection, base.rerank_id))
        elif query.overrides.get("rerank"):
            raise Conflict("La base no tiene modelo para reordenar.", code="no_rerank_model")
        prepared.append(
            _Base(
                id=base.id,
                index=reference,
                language=index.language,
                config=config,
                used=used,
                target=target,
                connection_id=index.embedding_id,
                reranker=reranker,
                reranker_id=base.rerank_id if reranker else None,
            )
        )
    return prepared


def _embed(
    bases: list[_Base], query: str, warnings: list[str], usage: dict[str, int]
) -> dict[uuid.UUID, list[float]]:
    """Vector de la consulta por conexión. Con búsqueda híbrida, un fallo se avisa y se sigue."""
    vectors: dict[uuid.UUID, list[float]] = {}
    for base in bases:
        if base.config.mode == "lexical" or base.connection_id in vectors:
            continue
        if base.target is None or base.connection_id is None:
            if base.config.mode == "semantic":
                raise Conflict("La base no tiene modelo de embeddings.", code="no_embeddings")
            continue
        model = embeddings(base.target)
        try:
            vector = model.embed([base.target.query_prefix + query])[0]
            if len(vector) != base.index.dimensions:
                raise ProviderError("El modelo cambió de dimensión: hay que reindexar.")
        except ProviderError as error:
            if base.config.mode == "semantic":
                raise
            warnings.append(f"Sin búsqueda semántica: {error.detail}")
            continue
        vectors[base.connection_id] = vector
        tokens = model.usage.input_tokens or 0
        usage["embedding_tokens"] = usage.get("embedding_tokens", 0) + tokens
    return vectors


def _load(
    session: Session, visibility: Visibility, chunk_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Any]:
    # Se vuelve a aplicar el permiso: pudo cambiar desde la búsqueda.
    visible, values = condition(visibility)
    rows = session.execute(
        text(
            "SELECT c.id, c.document_id, c.version_id, d.knowledge_base_id, d.title, "  # noqa: S608
            "d.source_uri, d.external_id, d.attributes, c.text, c.context, c.headings, "
            "c.char_start, c.char_end, c.page_start, c.page_end, c.ordinal "
            "FROM chunk c JOIN document d ON d.id = c.document_id "
            f"WHERE c.id = ANY(CAST(:ids AS uuid[])) AND {visible}"
        ),
        {**values, "ids": chunk_ids},
    )
    return {row.id: row for row in rows}


def _rerank(
    bases: list[_Base],
    question: str,
    order: list[uuid.UUID],
    rows: dict[uuid.UUID, Any],
    warnings: list[str],
    usage: dict[str, int],
) -> dict[uuid.UUID, float]:
    """Nota de los primeros según el modelo. Vacío si no se pide o falla: se avisa y se sigue."""
    first = bases[0]
    if all(base.reranker is None for base in bases):
        return {}
    if first.reranker is None or len({base.reranker_id for base in bases}) > 1:
        # Además, el texto de una base no debe ir al modelo que eligió otra.
        warnings.append("Sin reordenar: las bases no usan el mismo modelo.")
        return {}
    chosen = [chunk_id for chunk_id in order if chunk_id in rows][: first.config.rerank]
    if not chosen:
        return {}
    texts = [
        "\n".join(part for part in (row.title, row.context, row.text) if part)
        for row in (rows[chunk_id] for chunk_id in chosen)
    ]
    model = OpenAICompatible(first.reranker)
    try:
        scores = model.rerank(question, texts, timeout=settings().rerank_timeout)
    except ProviderError as error:
        warnings.append(f"Sin reordenar: {error.detail}")
        return {}
    usage["rerank_tokens"] = usage.get("rerank_tokens", 0) + (model.usage.input_tokens or 0)
    return dict(zip(chosen, scores, strict=True))


@contextmanager
def _stage(name: str) -> Iterator[Span]:
    """Una etapa, medida igual en la métrica y en la traza."""
    with metrics.SEARCH.labels(name).time(), tracing.span(name) as span:
        yield span


def search(actor: Actor, query: Query) -> Outcome:
    attributes = {"gen_ai.operation.name": "retrieval"}
    with tracing.span("retrieval", attributes) as span:
        outcome = _search(actor, query)
        if span.is_recording():
            _describe(span, actor, outcome)
        return outcome


def _describe(span: Span, actor: Actor, outcome: Outcome) -> None:
    """Qué se buscó y qué salió, sin decir qué se preguntó."""
    used = outcome.configurations
    span.set_attributes(
        {
            "gen_ai.retrieval.top_k": outcome.top_k,
            "gen_ai.retrieval.documents": [
                {"id": str(passage.chunk_id), "score": passage.score}
                for passage in outcome.passages
            ],
            "kronrag.organization.id": str(actor.organization_id),
            "kronrag.knowledge_base.ids": [str(item.knowledge_base_id) for item in used],
            "kronrag.configuration.versions": [item.version for item in used],
            "kronrag.configuration.modified": any(item.modified for item in used),
            "kronrag.retrieval.mode": outcome.mode,
            "kronrag.retrieval.results": len(outcome.passages),
            "kronrag.retrieval.warnings": len(outcome.warnings),
        }
    )


def _evidence(
    bases: list[_Base], passages: list[Passage], warnings: list[str]
) -> evidence_policy.Evidence:
    signals = [p.signals for p in passages]
    if len(bases) != 1:
        return evidence_policy.decide(signals=signals, warnings=warnings)
    base = bases[0]
    policy = base.config.evidence
    signal: evidence_policy.Signal = (
        policy.signal if policy else "rerank" if base.reranker else "semantic"
    )
    target, connection_id = (
        (base.reranker, base.reranker_id)
        if signal == "rerank"
        else (base.target, base.connection_id)
    )
    if (
        target is None
        or connection_id is None
        or (signal == "semantic" and base.config.mode == "lexical")
    ):
        return evidence_policy.decide(signals=signals, warnings=warnings)
    fingerprint = evidence_policy.profile(
        str(base.index.id), str(connection_id), target, base.config
    )
    return evidence_policy.decide(
        signals=signals, warnings=warnings, signal=signal, fingerprint=fingerprint, policy=policy
    )


def _search(actor: Actor, query: Query) -> Outcome:
    started = time.perf_counter()
    question = query.text.strip()
    if not question:
        raise Invalid("La consulta está vacía.")
    visibility = Visibility(
        actor.organization_id,
        tuple(query.principals),
        filters.parse(query.filters),
        tuple(query.document_ids),
        tuple(query.external_ids),
    )
    with transaction() as session:
        bases = _prepare(session, actor, query)
    warnings: list[str] = []
    usage: dict[str, int] = {}
    # Fuera de toda transacción: el proveedor puede tardar.
    with _stage("embedding"):
        vectors = _embed(bases, question, warnings, usage)

    rankings: list[tuple[float, list[Hit]]] = []
    signals: dict[uuid.UUID, dict[str, dict[str, float]]] = {}
    with transaction() as session:
        # Una sola instantánea para estadísticas, bloques y mapeo a UUID.
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        for base in bases:
            config = base.config
            found: list[tuple[str, float, list[Hit]]] = []
            if base.connection_id in vectors and config.mode != "lexical":
                with _stage("semantic"):
                    hits = STORE.search(
                        session,
                        base.index,
                        vectors[base.connection_id],
                        limit=config.candidates,
                        visibility=visibility,
                    )
                if config.min_similarity is not None:
                    hits = [hit for hit in hits if hit.score >= config.min_similarity]
                found.append(("semantic", config.semantic_weight, hits))
            if config.mode != "semantic":
                with _stage("lexical"):
                    hits = lexical_packed.search(
                        session,
                        base.index.id,
                        base.language,
                        question,
                        limit=config.candidates,
                        visibility=visibility,
                    )
                found.append(("lexical", config.lexical_weight, hits))
            for name, weight, hits in found:
                rankings.append((weight, hits))
                for rank, hit in enumerate(hits, 1):
                    signals.setdefault(hit.chunk_id, {})[name] = {
                        "rank": rank,
                        "score": round(hit.score, 6),
                    }
        config = bases[0].config
        reranking = any(base.reranker for base in bases)
        depth = max(config.top_k, config.rerank) if reranking else config.top_k
        fused = fuse(rankings, k=config.rrf_k)[:depth]
    # No usar la instantánea anterior para entregar texto: pudo cambiar el permiso.
    with transaction() as session:
        rows = _load(session, visibility, [chunk_id for chunk_id, _ in fused])
    if reranking:
        order = [chunk_id for chunk_id, _ in fused]
        # Solo recibe lo que quien pregunta puede ver, y sin ninguna transacción abierta.
        with _stage("rerank"):
            scores = _rerank(bases, question, order, rows, warnings, usage)
        for rank, (chunk_id, score) in enumerate(fused, 1):
            signals[chunk_id]["fusion"] = {"rank": rank, "score": round(score, 6)}
        # Estable: a igual nota manda la fusión, y lo no enviado queda detrás en su orden.
        best = sorted(scores, key=lambda chunk_id: -scores[chunk_id])
        for rank, chunk_id in enumerate(best, 1):
            signals[chunk_id]["rerank"] = {"rank": rank, "score": round(scores[chunk_id], 6)}
        by_id = dict(fused)
        fused = [(chunk_id, by_id[chunk_id]) for chunk_id in best]
        fused += [(chunk_id, by_id[chunk_id]) for chunk_id in order if chunk_id not in scores]
        fused = fused[: config.top_k]
        with transaction() as session:
            # El modelo tarda: el permiso pudo cambiar mientras tanto.
            rows = _load(session, visibility, [chunk_id for chunk_id, _ in fused])
    passages = [
        Passage(
            chunk_id=chunk_id,
            score=round(score, 6),
            signals=signals[chunk_id],
            **{key: value for key, value in rows[chunk_id]._mapping.items() if key != "id"},
        )
        for chunk_id, score in fused
        if chunk_id in rows
    ]
    seconds = time.perf_counter() - started
    metrics.SEARCH.labels("total").observe(seconds)
    metrics.RESULTS.observe(len(passages))
    elapsed = int(seconds * 1000)
    used = [base.used for base in bases]
    return Outcome(
        passages,
        config.mode,
        warnings,
        elapsed,
        used,
        config.top_k,
        usage,
        _evidence(bases, passages, warnings),
    )


def note(
    actor: Actor, kind: str, query: Query, outcome: Outcome, status: str, milliseconds: int
) -> None:
    """Anota la consulta sin su texto."""
    with transaction() as session:
        session.add(
            QueryRecord(
                organization_id=actor.organization_id,
                kind=kind,
                knowledge_base_ids=query.knowledge_base_ids,
                mode=outcome.mode,
                configurations=[
                    {**asdict(used), "knowledge_base_id": str(used.knowledge_base_id)}
                    for used in outcome.configurations
                ],
                results=len(outcome.passages),
                status=status,
                milliseconds=milliseconds,
                usage=outcome.usage,
            )
        )
